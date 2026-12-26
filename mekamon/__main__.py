"""Command line: python -m mekamon COMMAND ... (see --help)"""

from __future__ import annotations

import argparse
import asyncio
import sys

from . import protocol as p
from .data import ANIMATIONS, ROUGH_ANIMATIONS, animation_id, animation_seconds
from .motions import find_motion, load_motions
from .robot import CommandRejected, MekaMon, RobotError, scan
from .tricks import TRICKS, perform


async def choose_device(address: str | None):
    if address:
        return address
    print("Scanning for 8 seconds...")
    likely = [r for r in await scan() if r[3]]
    named = [r for r in likely if "meka" in r[1].lower()]
    picks = named or likely
    if len(picks) != 1:
        for device, name, rssi, _ in picks:
            print(f"  {device.address}  {rssi:4} dBm  {name or '(no name)'}")
        sys.exit("Several candidates; choose one with --address." if picks else
                 "No MekaMon found. Is it on, charged, and not connected to a phone?")
    print(f"Using {picks[0][1] or '(no name)'} {picks[0][0].address}")
    return picks[0][0]


def chosen_layout(args) -> p.Layout | None:
    return None if args.layout == "auto" else p.Layout[args.layout.upper()]


async def make_robot(args) -> MekaMon:
    if args.quiet:
        return MekaMon(await choose_device(args.address),
                       layout=chosen_layout(args), modulus=args.checksum)
    return MekaMon(
        await choose_device(args.address),
        layout=chosen_layout(args), modulus=args.checksum,
        on_message=lambda m: print(f"  <- {m}"),
        on_send=lambda payload, frame: print(f"  -> {list(payload)}  wire {frame.hex(' ')}"),
    )


async def cmd_scan(_args) -> None:
    for device, name, rssi, likely in await scan():
        print(f"{'*' if likely else ' '} {device.address}  {rssi:4} dBm  {name or '(no name)'}")
    print("* = possible MekaMon")


async def cmd_move(args) -> None:
    async with await make_robot(args) as robot:
        await robot.move(args.forward, args.strafe, args.turn, args.seconds)


async def cmd_raw(args) -> None:
    payload = bytes(args.bytes)
    p.encode_frame(payload)  # reject bad input before connecting
    async with await make_robot(args) as robot:
        await robot.send(payload)
        await asyncio.sleep(args.listen)


async def cmd_info(args) -> None:
    """Asks questions only, but connecting puts the robot in its Play state."""
    args.quiet = True
    async with await make_robot(args) as robot:
        for label, ask in (
            ("Robot firmware", robot.firmware_version),
            ("Bluetooth firmware", lambda: robot.query(p.Cmd.BLUETOOTH_VERSION)),
            ("Serial number", robot.serial_number),
            ("Battery", robot.battery),
            ("Gait", robot.get_gait),
            *((f"Leg {leg.name.lower().replace('_', ' ')}",
               lambda leg=leg: robot.query(p.Cmd.LEG_VERSION, leg)) for leg in p.Leg),
        ):
            try:
                value = await ask()
            except RobotError as error:
                value = f"({error})"
            if isinstance(value, p.Battery):
                value = f"{value.millivolts} mV, about {value.level:.0%}"
            print(f"{label}: {value}")


async def cmd_animations(_args) -> None:
    for number, (name, _) in ANIMATIONS.items():
        rough = "  [rough]" if number in ROUGH_ANIMATIONS else ""
        print(f"{number:3}  {name}  ({animation_seconds(number):g} s){rough}")


async def cmd_animate(args) -> None:
    number = animation_id(args.animation)
    if number in ROUGH_ANIMATIONS and not args.rough:
        sys.exit(f"{ANIMATIONS[number][0]} may make the robot fall, flip or jump. Put it on "
                 "something soft with clear space, then add --rough.")
    async with await make_robot(args) as robot:
        try:
            await robot.request(robot.animation_payload(number))
        except CommandRejected:
            sys.exit("The robot rejected the animation.")
        await asyncio.sleep((animation_seconds(number) or 5) + 0.5)


async def cmd_trick(args) -> None:
    args.quiet = True
    async with await make_robot(args) as robot:
        await perform(robot, args.trick)


async def cmd_motions(args) -> None:
    for motion in load_motions(args.file):
        print(f"{motion.seconds:5.1f} s  {motion.title}")


async def cmd_play(args) -> None:
    motion = find_motion(load_motions(args.file), args.title)
    args.quiet = True
    async with await make_robot(args) as robot:
        await robot.play_motion(motion)


async def cmd_watch(args) -> None:
    args.quiet = True
    async with await make_robot(args) as robot:
        async with robot.stream(p.Stream[args.stream.upper()], args.period) as readings:
            async for reading in readings:
                print(reading)


async def cmd_probe(args) -> None:
    """Byte 3 of the motion command is strafe in one layout and turn in the other."""
    print("Put the robot on the floor with a metre of clear space. "
          "It will move gently for 2 seconds.")
    async with await make_robot(args) as robot:
        usual, robot.layout = robot.layout, p.Layout.MODE
        try:
            await robot.move(strafe=40, seconds=2)
        finally:
            robot.layout = usual  # so that disconnecting sends the right stop
    print(f"\nThe firmware suggests --layout {usual.name.lower()}.")
    print("\nWhat did it do?\n"
          "  stepped sideways     -> use --layout mode\n"
          "  turned on the spot   -> use --layout legacy\n"
          "  nothing              -> look for ChecksumError or CommandError above; "
          "then try again with --checksum 256")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--address", help="Bluetooth address from 'scan' (default: find it)")
    common.add_argument("--layout", choices=["auto", "mode", "legacy"], default="auto",
                        help="motion command layout (default: chosen from the firmware)")
    common.add_argument("--checksum", type=int, choices=[255, 256], default=255)
    common.add_argument("--quiet", action="store_true", help="do not print every message")

    parser = argparse.ArgumentParser(prog="mekamon", description="Control a MekaMon robot.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("scan", help="list nearby Bluetooth devices").set_defaults(run=cmd_scan)
    sub.add_parser("drive", parents=[common], help="open the control window")
    probe = sub.add_parser("probe", parents=[common], help="find the right --layout")
    probe.set_defaults(run=cmd_probe)
    move = sub.add_parser("move", parents=[common], help="move for a fixed time")
    for axis in ("forward", "strafe", "turn"):
        limit = p.APP_TURN_MAX if axis == "turn" else p.APP_WALK_MAX
        move.add_argument(f"--{axis}", type=int, default=0, metavar="-127..127",
                          help=f"the app stays within {limit}")
    move.add_argument("--seconds", type=float, default=1.0)
    move.set_defaults(run=cmd_move)
    raw = sub.add_parser("raw", parents=[common], help="send one command, e.g. raw 46 255 0 0")
    raw.add_argument("bytes", type=int, nargs="+", metavar="BYTE")
    raw.add_argument("--listen", type=float, default=3.0, help="seconds to print replies")
    raw.set_defaults(run=cmd_raw)
    info = sub.add_parser("info", parents=[common], help="versions, serial, battery, gait")
    info.set_defaults(run=cmd_info)
    sub.add_parser("animations", help="list built-in animations").set_defaults(
        run=cmd_animations)
    animate = sub.add_parser("animate", parents=[common], help="play a built-in animation")
    animate.add_argument("animation", help="ID or name")
    animate.add_argument("--rough", action="store_true", help="allow falls, flips and jumps")
    animate.set_defaults(run=cmd_animate)
    trick = sub.add_parser("trick", parents=[common],
                           help="do a homemade move; works on firmware 1.10")
    trick.add_argument("trick", choices=list(TRICKS))
    trick.set_defaults(run=cmd_trick)
    motions = sub.add_parser("motions", help="list the motions in a mekamotion.json file")
    motions.add_argument("file")
    motions.set_defaults(run=cmd_motions)
    play = sub.add_parser("play", parents=[common], help="play a motion from such a file")
    play.add_argument("file")
    play.add_argument("title")
    play.set_defaults(run=cmd_play)
    watch = sub.add_parser("watch", parents=[common], help="print a sensor stream")
    watch.add_argument("stream", choices=[s.name.lower() for s in p.Stream])
    watch.add_argument("--period", type=float, default=0.5, help="seconds")
    watch.set_defaults(run=cmd_watch)
    return parser


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # motion titles hold characters some consoles lack
    args = build_parser().parse_args()
    if args.command == "drive":
        from .gui import run
        run(args.address, chosen_layout(args), args.checksum)
        return
    try:
        asyncio.run(args.run(args))
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        sys.exit(f"Error: {exc or type(exc).__name__}")


if __name__ == "__main__":
    main()
