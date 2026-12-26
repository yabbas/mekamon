"""Async BLE client for MekaMon robots (powered by bleak)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from .enums import (
    AddonLocation,
    AnimationCommand,
    AnimationTransform,
    GameState,
    HeadMode,
    InfraredBeaconId,
    InfraredTransmitPattern,
    InitialDirection,
    IRMode,
    KinematicStance,
    KinematicStanceExtended,
    LegLocation,
    LegStatistic,
    MotionRange,
    PacketType,
    RobotStatistic,
    TransformationMode,
)
from . import protocol as proto

try:
    from bleak import BleakClient, BleakScanner
    from bleak.backends.device import BLEDevice
except ImportError:  # pragma: no cover - optional for offline protocol use
    BleakClient = None  # type: ignore[assignment]
    BleakScanner = None  # type: ignore[assignment]
    BLEDevice = None  # type: ignore[assignment]


ResponseCallback = Callable[[proto.DecodedResponse], None]


@dataclass(frozen=True)
class DiscoveredMekaMon:
    name: str
    address: str
    rssi: int | None = None


def _require_bleak() -> None:
    if BleakClient is None or BleakScanner is None:
        raise RuntimeError(
            "bleak is required for Bluetooth communication. "
            "Install it with: pip install bleak"
        )


async def discover_mekamons(timeout: float = 5.0, include_all_nus: bool = False) -> list[DiscoveredMekaMon]:
    """Scan for nearby MekaMon robots advertising ``MEKA_``."""
    _require_bleak()
    results = await BleakScanner.discover(timeout=timeout, return_adv=True)
    found: list[DiscoveredMekaMon] = []
    for device, adv in results.values():
        name = device.name or adv.local_name or ""
        service_uuids = {u.lower() for u in (adv.service_uuids or [])}
        is_meka = name.startswith(proto.DEVICE_NAME_PREFIX)
        has_nus = proto.NUS_SERVICE_UUID in service_uuids
        if is_meka or (include_all_nus and has_nus):
            found.append(DiscoveredMekaMon(name=name or "(unnamed)", address=device.address, rssi=adv.rssi))
    found.sort(key=lambda d: (d.rssi is None, -(d.rssi or -999)))
    return found


class MekaMonClient:
    """High-level async interface to a MekaMon robot over BLE (Nordic UART Service)."""

    def __init__(self, address: str) -> None:
        self.address = address
        self._client: BleakClient | None = None
        self._parser = proto.FrameParser()
        self._listeners: list[ResponseCallback] = []
        self._waiters: dict[int, list[asyncio.Future[proto.DecodedResponse]]] = {}
        self._heartbeat_task: asyncio.Task[None] | None = None

        # Latest cached telemetry
        self.battery: proto.BatteryStatus | None = None
        self.compass: proto.CompassReading | None = None
        self.odometry: proto.OdometryReading | None = None
        self.is_on_floor: bool | None = None
        self.joint_angles: proto.JointAnglesReading | None = None

    @property
    def is_connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    def add_listener(self, callback: ResponseCallback) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: ResponseCallback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    async def connect(self, handshake: bool = True, start_telemetry: bool = False) -> None:
        _require_bleak()
        self._client = BleakClient(self.address)
        await self._client.connect()
        await self._client.start_notify(proto.NUS_TX_CHAR_UUID, self._on_notify)
        if handshake:
            await self.handshake()
        if start_telemetry:
            await self.start_heartbeat_stream(1000)
            await self.start_battery_stream(2000)

    async def disconnect(self) -> None:
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None
        if self._client and self._client.is_connected:
            try:
                await self.kill_streams()
            except Exception:
                pass
            try:
                await self._client.stop_notify(proto.NUS_TX_CHAR_UUID)
            except Exception:
                pass
            await self._client.disconnect()
        self._client = None

    async def __aenter__(self) -> "MekaMonClient":
        await self.connect()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.disconnect()

    def _on_notify(self, _sender: object, data: bytearray) -> None:
        for pkt_type, payload in self._parser.feed(data):
            resp = proto.parse_response(pkt_type, payload)
            if pkt_type == PacketType.STREAM_BATTERY and isinstance(resp.parsed, proto.BatteryStatus):
                self.battery = resp.parsed
            elif pkt_type == PacketType.STREAM_COMPASS and isinstance(resp.parsed, proto.CompassReading):
                self.compass = resp.parsed
            elif pkt_type == PacketType.STREAM_ODOMETRY and isinstance(resp.parsed, proto.OdometryReading):
                self.odometry = resp.parsed
            elif pkt_type == PacketType.STREAM_IS_ON_FLOOR and isinstance(resp.parsed, bool):
                self.is_on_floor = resp.parsed
            elif pkt_type == PacketType.STREAM_JOINT_ANGLES and isinstance(resp.parsed, proto.JointAnglesReading):
                self.joint_angles = resp.parsed

            waiters = self._waiters.pop(pkt_type, [])
            for fut in waiters:
                if not fut.done():
                    fut.set_result(resp)

            for cb in list(self._listeners):
                cb(resp)

    async def send_frame(self, frame: bytes) -> None:
        if not self._client or not self._client.is_connected:
            raise RuntimeError("Not connected to a MekaMon robot")
        await self._client.write_gatt_char(proto.NUS_RX_CHAR_UUID, frame, response=False)

    async def request(
        self,
        frame: bytes,
        expected_type: PacketType | int,
        timeout: float = 2.0,
    ) -> proto.DecodedResponse:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[proto.DecodedResponse] = loop.create_future()
        key = int(expected_type)
        self._waiters.setdefault(key, []).append(fut)
        try:
            await self.send_frame(frame)
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            waiters = self._waiters.get(key, [])
            if fut in waiters:
                waiters.remove(fut)

    # ------------------------------------------------------------------
    # High-level commands
    # ------------------------------------------------------------------

    async def handshake(self, timeout: float = 2.0) -> proto.DecodedResponse:
        return await self.request(
            proto.build_connection_established(),
            PacketType.CONNECTION_ESTABLISHED_ACK,
            timeout=timeout,
        )

    async def set_game_state(
        self,
        state: GameState | int,
        force_defaults: bool = False,
        wait: bool = True,
    ) -> proto.DecodedResponse | None:
        frame = proto.build_game_state(state, force_defaults=force_defaults)
        if wait:
            return await self.request(frame, PacketType.GAME_STATE_ACK)
        await self.send_frame(frame)
        return None

    async def set_head_colour(self, r: int, g: int, b: int, wait: bool = False) -> proto.DecodedResponse | None:
        frame = proto.build_head_colour_set(r, g, b)
        if wait:
            return await self.request(frame, PacketType.HEAD_COLOUR_SET_ACK)
        await self.send_frame(frame)
        return None

    async def get_head_colour(self, timeout: float = 2.0) -> proto.HeadColour:
        resp = await self.request(proto.build_head_colour_get(), PacketType.HEAD_COLOUR_GET_DATA_ACK, timeout)
        return resp.parsed

    async def set_head_mode(self, mode: HeadMode | int) -> None:
        await self.send_frame(proto.build_head_mode_set(mode))

    async def set_head_flashing(
        self,
        primary: tuple[int, int, int],
        secondary: tuple[int, int, int],
        ratio: int = 128,
        duration: int = 10,
    ) -> None:
        await self.send_frame(proto.build_head_flashing_set(primary, secondary, ratio, duration))

    async def walk(self, forward: float, strafe: float = 0.0, turn: float = 0.0) -> None:
        await self.send_frame(proto.build_walk(forward, strafe, turn))

    async def rotate_body(self, pitch: float, roll: float, yaw: float) -> None:
        await self.send_frame(proto.build_body_rotation(pitch, roll, yaw))

    async def translate_body(self, x: float, y: float, z: float) -> None:
        await self.send_frame(proto.build_body_translation(x, y, z))

    async def set_center_point(self, x: float, y: float, z: float) -> None:
        await self.send_frame(proto.build_center_point(x, y, z))

    async def dead_reckoning(
        self,
        forward_distance: float,
        horizontal_distance: float = 0.0,
        rotation_degrees: float = 0.0,
    ) -> None:
        await self.send_frame(proto.build_dead_reckoning(forward_distance, horizontal_distance, rotation_degrees))

    async def stop(self) -> None:
        await self.send_frame(proto.build_walk(0.0, 0.0, 0.0))

    async def stop_dead_reckoning(self) -> None:
        await self.send_frame(proto.build_dead_reckoning_stop())

    async def take_steps(self, count: int = 1) -> None:
        await self.send_frame(proto.build_take_steps(count))

    async def linear_motion(
        self,
        cycles: int = 1,
        direction: InitialDirection = InitialDirection.FORWARD,
        motion_range: MotionRange = MotionRange.FULL,
        speed: int = 100,
    ) -> None:
        await self.send_frame(proto.build_trigger_linear_motion(cycles, direction, motion_range, speed))

    async def set_stance(self, stance: KinematicStance | int) -> None:
        await self.send_frame(proto.build_kinematic_stance(stance))

    async def set_stance_extended(self, stance: KinematicStanceExtended | int) -> None:
        await self.send_frame(proto.build_kinematic_stance_extended(stance))

    async def play_animation(
        self,
        animation_id: int,
        blend_in: int = 10,
        blend_out: int = 10,
        layering_percent: int = 100,
        transform: AnimationTransform = AnimationTransform.NO_TRANSFORM,
    ) -> None:
        await self.send_frame(
            proto.build_play_animation(animation_id, blend_in, blend_out, layering_percent, transform)
        )

    async def play_animation_hold(
        self,
        animation_id: int,
        blend_in: int = 10,
        blend_out: int = 10,
        modify: int = 100,
        transform: AnimationTransform = AnimationTransform.NO_TRANSFORM,
        pause_frame: int = 0,
        pause_timeout: int = 0,
    ) -> None:
        await self.send_frame(
            proto.build_play_animation_hold(
                animation_id, blend_in, blend_out, modify, transform, pause_frame, pause_timeout
            )
        )

    async def play_animation_loop(
        self,
        animation_id: int,
        blend_in: int = 10,
        blend_out: int = 10,
        modify: int = 100,
        transform: AnimationTransform = AnimationTransform.NO_TRANSFORM,
        loop_a_frame: int = 0,
        loop_b_frame: int = 0,
    ) -> None:
        await self.send_frame(
            proto.build_play_animation_loop(
                animation_id, blend_in, blend_out, modify, transform, loop_a_frame, loop_b_frame
            )
        )

    async def animation_control(self, command: AnimationCommand | int) -> None:
        await self.send_frame(proto.build_animation_controls(command))

    async def twitch(self, direction: int, severity: int) -> None:
        await self.send_frame(proto.build_twitch(direction, severity))

    async def directional_reaction(
        self,
        dir_x: float,
        dir_y: float,
        dir_z: float,
        rotation: float = 0.0,
        decay_rate: int = 32,
        decay_threshold: int = 10,
    ) -> None:
        await self.send_frame(
            proto.build_directional_reaction(dir_x, dir_y, dir_z, rotation, decay_rate, decay_threshold)
        )

    async def set_leg_compliance(self, fl: int, fr: int, bl: int, br: int) -> None:
        await self.send_frame(proto.build_set_leg_compliance(fl, fr, bl, br))

    async def set_leg_joint_angles(
        self,
        fl: proto.JointAngles,
        fr: proto.JointAngles,
        bl: proto.JointAngles,
        br: proto.JointAngles,
    ) -> None:
        await self.send_frame(proto.build_set_leg_joint_angles(fl, fr, bl, br))

    async def set_leg_control_points(
        self,
        fl: proto.ControlPoint,
        fr: proto.ControlPoint,
        bl: proto.ControlPoint,
        br: proto.ControlPoint,
    ) -> None:
        await self.send_frame(proto.build_set_leg_control_points(fl, fr, bl, br))

    async def set_leg_damage(self, fl: int, fr: int, bl: int, br: int) -> None:
        await self.send_frame(proto.build_set_leg_damage(fl, fr, bl, br))

    # ------------------------------------------------------------------
    # Telemetry streams & sensors
    # ------------------------------------------------------------------

    async def kill_streams(self) -> None:
        await self.send_frame(proto.build_kill_streams())

    async def start_battery_stream(self, interval_ms: int = 2000) -> None:
        await self.send_frame(proto.build_setup_battery(interval_ms))

    async def start_compass_stream(self, interval_ms: int = 250) -> None:
        await self.send_frame(proto.build_setup_compass(interval_ms))

    async def start_heartbeat_stream(self, interval_ms: int = 1000) -> None:
        await self.send_frame(proto.build_setup_heartbeat(interval_ms))

    async def start_joint_angles_stream(self, interval_ms: int = 100) -> None:
        await self.send_frame(proto.build_setup_joint_angles(interval_ms))

    async def start_is_on_floor_stream(self, interval_ms: int = 500) -> None:
        await self.send_frame(proto.build_setup_is_on_floor(interval_ms))

    async def start_odometry_stream(self, interval_ms: int = 200) -> None:
        await self.send_frame(proto.build_setup_odometry(interval_ms))

    async def reset_imu(self) -> None:
        await self.send_frame(proto.build_imu_reset())

    async def clear_odometry(self) -> None:
        await self.send_frame(proto.build_clear_odometry())

    async def set_ir_mode(self, mode: IRMode | int) -> None:
        await self.send_frame(proto.build_ir_mode_set(mode))

    async def setup_ir_beacon(
        self,
        beacon_id: InfraredBeaconId | int,
        tx_pattern: InfraredTransmitPattern | int = InfraredTransmitPattern.ALL,
        interval_ms: int = 200,
    ) -> None:
        await self.send_frame(proto.build_setup_infrared(beacon_id, tx_pattern, interval_ms))

    # ------------------------------------------------------------------
    # Device info / diagnostics
    # ------------------------------------------------------------------

    async def get_firmware_version(self, timeout: float = 2.0) -> proto.FirmwareVersion:
        resp = await self.request(
            proto.build_robot_firmware_version(),
            PacketType.ROBOT_FIRMWARE_VERSION_DATA_ACK,
            timeout,
        )
        return resp.parsed

    async def get_bluetooth_version(self, timeout: float = 2.0) -> int:
        resp = await self.request(
            proto.build_bluetooth_version(),
            PacketType.BLUETOOTH_VERSION_DATA_ACK,
            timeout,
        )
        return resp.parsed

    async def get_serial_number(self, timeout: float = 2.0) -> proto.PartIdentifier:
        resp = await self.request(
            proto.build_robot_serial_number(),
            PacketType.ROBOT_SERIAL_NUMBER_DATA_ACK,
            timeout,
        )
        return resp.parsed

    async def get_leg_version(self, leg: LegLocation, timeout: float = 2.0) -> proto.LegVersionInfo:
        resp = await self.request(
            proto.build_leg_version(leg),
            PacketType.LEG_VERSION_DATA_ACK,
            timeout,
        )
        return resp.parsed

    async def get_addon(self, location: AddonLocation, timeout: float = 2.0) -> proto.AddonInfo:
        resp = await self.request(
            proto.build_addon_get(location),
            PacketType.ADDON_GET_DATA_ACK,
            timeout,
        )
        return resp.parsed

    async def get_robot_statistic(self, stat: RobotStatistic, timeout: float = 2.0) -> proto.RobotStatisticValue:
        resp = await self.request(
            proto.build_robot_statistic_get(stat),
            PacketType.ROBOT_STATISTIC_GET_DATA_ACK,
            timeout,
        )
        return resp.parsed

    async def get_leg_statistic(
        self,
        leg: LegLocation,
        stat: LegStatistic,
        timeout: float = 2.0,
    ) -> proto.LegStatisticValue:
        resp = await self.request(
            proto.build_leg_statistic_get(leg, stat),
            PacketType.LEG_STATISTIC_GET_DATA_ACK,
            timeout,
        )
        return resp.parsed

    async def send_transform(
        self,
        mode: TransformationMode | int,
        axis_a: float,
        axis_b: float,
        axis_c: float,
    ) -> None:
        await self.send_frame(proto.build_transform(mode, axis_a, axis_b, axis_c))
