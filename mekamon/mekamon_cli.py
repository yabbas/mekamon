#!/usr/bin/env python3
"""Command-line controller for MekaMon robots (Hermes v2.3.0 BLE protocol)."""

from __future__ import annotations

import argparse
import asyncio
import shlex
import sys
import time

from mekamon import (
    AddonLocation,
    AnimationCommand,
    DecodedResponse,
    GameState,
    HeadMode,
    KinematicStance,
    LegLocation,
    MekaMonClient,
    PacketType,
    discover_mekamons,
    encode_frame,
)


def _fmt_response(resp: DecodedResponse) -> str:
    try:
        name = PacketType(resp.packet_type).name
    except ValueError:
        name = f"0x{resp.packet_type:02X}"
    if resp.parsed is not None:
        return f"[{name}] {resp.parsed}"
    if resp.payload:
        return f"[{name}] {resp.payload.hex(' ')}"
    return f"[{name}]"


async def _resolve_address(address: str | None, timeout: float = 5.0) -> str:
    if address:
        return address
    print(f"Scanning for MekaMon robots ({timeout:.1f}s)...")
    devices = await discover_mekamons(timeout=timeout)
    if not devices:
        raise SystemExit(
            "No MEKA_ robot found. Power on your MekaMon and try specifying --address."
        )
    chosen = devices[0]
    print(f"Found {chosen.name} ({chosen.address}, RSSI={chosen.rssi})")
    return chosen.address


async def cmd_scan(args: argparse.Namespace) -> None:
    devices = await discover_mekamons(timeout=args.timeout, include_all_nus=args.all_nus)
    if not devices:
        print("No matching Bluetooth LE devices found.")
        return
    for d in devices:
        rssi = f"{d.rssi} dBm" if d.rssi is not None else "n/a"
        print(f"  {d.name:24s}  {d.address:20s}  RSSI: {rssi}")


async def _print_info(bot: MekaMonClient) -> None:
    for label, coro in [
        ("Firmware", bot.get_firmware_version()),
        ("Bluetooth", bot.get_bluetooth_version()),
        ("Serial", bot.get_serial_number()),
    ]:
        try:
            val = await coro
            print(f"  {label:12s}: {val}")
        except asyncio.TimeoutError:
            print(f"  {label:12s}: (timeout)")

    for leg in (LegLocation.FRONT_LEFT, LegLocation.FRONT_RIGHT, LegLocation.BACK_LEFT, LegLocation.BACK_RIGHT):
        try:
            lv = await bot.get_leg_version(leg, timeout=1.0)
            status = f"fw={lv.firmware}, bl={lv.bootloader}" if lv.is_present else "absent"
            print(f"  {leg.name:12s}: {status}")
        except asyncio.TimeoutError:
            print(f"  {leg.name:12s}: (timeout)")

    for loc in (AddonLocation.FRONT_LEFT, AddonLocation.FRONT_RIGHT, AddonLocation.BACK, AddonLocation.LEFT_SHOULDER, AddonLocation.RIGHT_SHOULDER):
        try:
            addon = await bot.get_addon(loc, timeout=0.6)
            if addon.hardware_type.value != 0:
                print(f"  Addon {loc.name}: {addon.hardware_type.name} (variant={addon.variant}, serial={addon.serial})")
        except asyncio.TimeoutError:
            pass

    if bot.battery is None:
        await bot.start_battery_stream(500)
        await asyncio.sleep(0.8)
    if bot.battery is not None:
        print(f"  {'Battery':12s}: {bot.battery.voltage_v:.2f} V ({bot.battery.percent:.0f}%), {bot.battery.current_ma} mA")


async def cmd_info(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    async with MekaMonClient(addr) as bot:
        print(f"Connected to {addr}")
        await _print_info(bot)


async def cmd_led(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    async with MekaMonClient(addr) as bot:
        if args.mode:
            mode = HeadMode[args.mode.upper()]
            await bot.set_head_mode(mode)
            print(f"Head mode set to {mode.name}")
        if args.rgb is not None:
            r, g, b = args.rgb
            await bot.set_head_mode(HeadMode.CUSTOM)
            await bot.set_head_colour(r, g, b)
            print(f"Head color set to RGB({r}, {g}, {b})")
        await asyncio.sleep(0.2)


async def cmd_state(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    st = GameState[args.state.upper()]
    async with MekaMonClient(addr) as bot:
        await bot.set_game_state(st, force_defaults=args.force_defaults)
        print(f"Game state set to {st.name}")


async def cmd_stance(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    stance = KinematicStance[args.stance.upper()]
    async with MekaMonClient(addr) as bot:
        await bot.set_game_state(GameState.PLAY, wait=False)
        await asyncio.sleep(0.1)
        await bot.set_stance(stance)
        print(f"Kinematic stance set to {stance.name}")


async def cmd_anim(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    async with MekaMonClient(addr) as bot:
        await bot.set_game_state(GameState.PLAY, wait=False)
        await asyncio.sleep(0.1)
        await bot.play_animation(args.id, blend_in=args.blend_in, blend_out=args.blend_out, layering_percent=args.layer)
        print(f"Playing animation {args.id}")
        await asyncio.sleep(0.2)


async def cmd_walk(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    async with MekaMonClient(addr) as bot:
        await bot.start_heartbeat_stream(1000)
        await bot.set_game_state(GameState.PLAY)
        end = time.monotonic() + args.duration
        print(f"Walking (fwd={args.forward}, strafe={args.strafe}, turn={args.turn}) for {args.duration:.1f}s...")
        try:
            while time.monotonic() < end:
                await bot.walk(args.forward, args.strafe, args.turn)
                await asyncio.sleep(0.1)
        finally:
            await bot.stop()
            print("Stopped.")


async def cmd_monitor(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    async with MekaMonClient(addr) as bot:
        bot.add_listener(lambda r: print(f"  {_fmt_response(r)}"))
        await bot.start_heartbeat_stream(1000)
        await bot.start_battery_stream(args.interval)
        await bot.start_compass_stream(args.interval)
        await bot.start_is_on_floor_stream(args.interval)
        await bot.start_odometry_stream(args.interval)
        if args.joints:
            await bot.start_joint_angles_stream(args.interval)
        print("Streaming telemetry (Ctrl+C to stop)...")
        try:
            while True:
                await asyncio.sleep(0.5)
        except KeyboardInterrupt:
            pass


async def cmd_raw(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    opcode = int(args.opcode, 0)
    payload = bytes.fromhex(args.payload) if args.payload else b""
    frame = encode_frame(opcode, payload)
    async with MekaMonClient(addr) as bot:
        bot.add_listener(lambda r: print(f"  RX: {_fmt_response(r)}"))
        print(f"  TX: {frame.hex(' ')}")
        await bot.send_frame(frame)
        await asyncio.sleep(args.wait)


async def cmd_drive(args: argparse.Namespace) -> None:
    addr = await _resolve_address(args.address, args.timeout)
    print(f"Connecting to {addr}...")
    async with MekaMonClient(addr) as bot:
        await bot.start_heartbeat_stream(1000)
        await bot.start_battery_stream(2000)
        await bot.set_game_state(GameState.PLAY)
        print(
            "\nMekaMon interactive console ready!\n"
            "Commands:\n"
            "  w [sec] / s [sec]     Walk forward / backward (default 0.6s)\n"
            "  a [sec] / d [sec]     Strafe left / right\n"
            "  q [sec] / e [sec]     Turn left / right\n"
            "  move FWD STR TURN SEC Custom walk vector (-1..1)\n"
            "  stop                  Stop walking\n"
            "  step [count]          Take step cycle(s)\n"
            "  led R G B             Set head RGB color (0..255)\n"
            "  mode NAME             Head mode (normal/rainbow/custom/flash/sleep/snooze/error)\n"
            "  stance NAME           Stance (gyrate/mimic/linear/kinematic/create)\n"
            "  state NAME            Game state (idle/play/sleep/passive)\n"
            "  anim ID               Play animation ID\n"
            "  pause / end           Pause / end current animation\n"
            "  bat                   Print cached battery reading\n"
            "  info                  Query robot versions & serial\n"
            "  raw OPCODE [HEX...]   Send raw Hermes packet\n"
            "  quit                  Stop streams and disconnect\n"
        )
        loop = asyncio.get_running_loop()
        while True:
            try:
                line = await loop.run_in_executor(None, lambda: input("mekamon> "))
            except (EOFError, KeyboardInterrupt):
                print()
                break
            parts = shlex.split(line.strip())
            if not parts:
                continue
            cmd = parts[0].lower()
            try:
                if cmd in ("quit", "exit"):
                    break
                elif cmd in ("w", "s", "a", "d", "q", "e"):
                    dur = float(parts[1]) if len(parts) > 1 else 0.6
                    vecs = {
                        "w": (args.speed, 0.0, 0.0),
                        "s": (-args.speed, 0.0, 0.0),
                        "a": (0.0, -args.speed, 0.0),
                        "d": (0.0, args.speed, 0.0),
                        "q": (0.0, 0.0, -args.speed),
                        "e": (0.0, 0.0, args.speed),
                    }
                    fwd, strafe, turn = vecs[cmd]
                    end = time.monotonic() + dur
                    while time.monotonic() < end:
                        await bot.walk(fwd, strafe, turn)
                        await asyncio.sleep(0.1)
                    await bot.stop()
                elif cmd == "move" and len(parts) == 5:
                    fwd, strafe, turn, dur = map(float, parts[1:5])
                    end = time.monotonic() + dur
                    while time.monotonic() < end:
                        await bot.walk(fwd, strafe, turn)
                        await asyncio.sleep(0.1)
                    await bot.stop()
                elif cmd == "stop":
                    await bot.stop()
                elif cmd == "step":
                    count = int(parts[1]) if len(parts) > 1 else 1
                    await bot.take_steps(count)
                elif cmd == "led" and len(parts) == 4:
                    r, g, b = map(int, parts[1:4])
                    await bot.set_head_mode(HeadMode.CUSTOM)
                    await bot.set_head_colour(r, g, b)
                elif cmd == "mode" and len(parts) == 2:
                    mname = parts[1].upper()
                    if mname == "FLASH":
                        mname = "FLASHING"
                    await bot.set_head_mode(HeadMode[mname])
                elif cmd == "stance" and len(parts) == 2:
                    await bot.set_stance(KinematicStance[parts[1].upper()])
                elif cmd == "state" and len(parts) == 2:
                    await bot.set_game_state(GameState[parts[1].upper()])
                elif cmd == "anim" and len(parts) == 2:
                    await bot.play_animation(int(parts[1]))
                elif cmd == "pause":
                    await bot.animation_control(AnimationCommand.PAUSE)
                elif cmd == "end":
                    await bot.animation_control(AnimationCommand.END)
                elif cmd == "bat":
                    if bot.battery:
                        print(f"  {bot.battery.voltage_v:.2f} V ({bot.battery.percent:.0f}%), {bot.battery.current_ma} mA")
                    else:
                        print("  (no battery reading received yet)")
                elif cmd == "info":
                    await _print_info(bot)
                elif cmd == "raw" and len(parts) >= 2:
                    opcode = int(parts[1], 0)
                    payload = bytes.fromhex("".join(parts[2:])) if len(parts) > 2 else b""
                    frame = encode_frame(opcode, payload)
                    print(f"  TX: {frame.hex(' ')}")
                    await bot.send_frame(frame)
                else:
                    print("Unknown or invalid command. Type 'quit' to exit.")
            except Exception as exc:
                print(f"Error: {exc}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Control a MekaMon robot over BLE (Hermes v2.3.0).")
    p.add_argument("-a", "--address", help="BLE address/UUID (auto-scans for MEKA_ if omitted)")
    p.add_argument("-t", "--timeout", type=float, default=5.0, help="BLE scan timeout in seconds")

    sub = p.add_subparsers(dest="command", required=True)

    s_scan = sub.add_parser("scan", help="Scan for nearby MekaMon robots")
    s_scan.add_argument("--all-nus", action="store_true", help="Also show non-MEKA Nordic UART devices")
    s_scan.set_defaults(func=cmd_scan)

    s_info = sub.add_parser("info", help="Print firmware, serial, legs, addons, and battery")
    s_info.set_defaults(func=cmd_info)

    s_led = sub.add_parser("led", help="Set head LED color or mode")
    s_led.add_argument("--rgb", nargs=3, type=int, metavar=("R", "G", "B"), help="RGB values (0-255)")
    s_led.add_argument("--mode", choices=[m.name.lower() for m in HeadMode], help="Head LED mode")
    s_led.set_defaults(func=cmd_led)

    s_state = sub.add_parser("state", help="Set robot game state")
    s_state.add_argument("state", choices=[s.name.lower() for s in GameState])
    s_state.add_argument("--force-defaults", action="store_true")
    s_state.set_defaults(func=cmd_state)

    s_stance = sub.add_parser("stance", help="Set robot kinematic stance")
    s_stance.add_argument("stance", choices=[s.name.lower() for s in KinematicStance])
    s_stance.set_defaults(func=cmd_stance)

    s_anim = sub.add_parser("anim", help="Play a built-in animation by ID")
    s_anim.add_argument("id", type=int)
    s_anim.add_argument("--blend-in", type=int, default=10)
    s_anim.add_argument("--blend-out", type=int, default=10)
    s_anim.add_argument("--layer", type=int, default=100)
    s_anim.set_defaults(func=cmd_anim)

    s_walk = sub.add_parser("walk", help="Walk for a fixed duration")
    s_walk.add_argument("--forward", type=float, default=0.5, help="Forward speed (-1..1)")
    s_walk.add_argument("--strafe", type=float, default=0.0, help="Strafe speed (-1..1)")
    s_walk.add_argument("--turn", type=float, default=0.0, help="Turn rate (-1..1)")
    s_walk.add_argument("--duration", type=float, default=1.0, help="Duration in seconds")
    s_walk.set_defaults(func=cmd_walk)

    s_mon = sub.add_parser("monitor", help="Stream live telemetry")
    s_mon.add_argument("--interval", type=int, default=500, help="Stream interval in ms")
    s_mon.add_argument("--joints", action="store_true", help="Include joint angle stream")
    s_mon.set_defaults(func=cmd_monitor)

    s_raw = sub.add_parser("raw", help="Send a raw Hermes opcode + hex payload")
    s_raw.add_argument("opcode", help="PacketType opcode (e.g. 0x10 or 46)")
    s_raw.add_argument("payload", nargs="?", default="", help="Hex payload bytes")
    s_raw.add_argument("--wait", type=float, default=1.0, help="Seconds to wait for responses")
    s_raw.set_defaults(func=cmd_raw)

    s_drive = sub.add_parser("drive", help="Interactive driving & command console")
    s_drive.add_argument("--speed", type=float, default=0.6, help="Default speed (0..1)")
    s_drive.set_defaults(func=cmd_drive)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        asyncio.run(args.func(args))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
