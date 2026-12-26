"""Pure-Python implementation of the MekaMon v2.3.0 Hermes wire protocol.

Has zero external dependencies so framing, encoders, and decoders can be used
and unit-tested without Bluetooth hardware.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from typing import Any

from .enums import (
    AddonLocation,
    AnimationCommand,
    AnimationTransform,
    GameState,
    HardwareType,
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
    ProvenanceType,
    RobotStatistic,
    TransformationMode,
)

# Nordic UART Service UUIDs (verified from BluetoothManager in libil2cpp.so)
NUS_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX_CHAR_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # Host -> Robot (write w/o response)
NUS_TX_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # Robot -> Host (notify)

DEVICE_NAME_PREFIX = "MEKA_"

# Battery voltage thresholds from RefreshBatteryMeter
BATTERY_VOLTAGE_MIN_MV = 8500
BATTERY_VOLTAGE_MAX_MV = 12000


class ProtocolError(ValueError):
    """Raised when a Hermes frame fails COBS decoding, checksum, or validation."""


# ---------------------------------------------------------------------------
# COBS & framing (mirrors ConsistentOverheadByteStuffing + HermesPacket)
# ---------------------------------------------------------------------------

def cobs_encode(data: bytes | bytearray) -> bytes:
    """Consistent Overhead Byte Stuffing encoder (max block size 254).

    Matches Hermes.ConsistentOverheadByteStuffing.Encode in libil2cpp.so.
    """
    if not data:
        return b"\x01"
    out = bytearray()
    idx = 0
    length = len(data)
    code_pos = 0
    code = 1
    out.append(0)  # placeholder for first code byte
    while idx < length:
        byte = data[idx]
        idx += 1
        if byte == 0:
            out[code_pos] = code
            code_pos = len(out)
            out.append(0)
            code = 1
        else:
            out.append(byte)
            code += 1
            if code == 0xFF:
                out[code_pos] = code
                code_pos = len(out)
                if idx < length:
                    out.append(0)
                code = 1
    if code_pos < len(out):
        out[code_pos] = code
    return bytes(out)


def cobs_decode(data: bytes | bytearray) -> bytes:
    """Consistent Overhead Byte Stuffing decoder."""
    if not data:
        return b""
    out = bytearray()
    idx = 0
    length = len(data)
    while idx < length:
        code = data[idx]
        if code == 0:
            raise ProtocolError("Unexpected 0x00 byte inside COBS stream")
        idx += 1
        end = idx + code - 1
        if end > length:
            raise ProtocolError("COBS block extends past end of frame")
        out.extend(data[idx:end])
        idx = end
        if code < 0xFF and idx < length:
            out.append(0)
    return bytes(out)


def calculate_checksum(stuffed: bytes | bytearray) -> int:
    """Hermes checksum over COBS-encoded bytes: (sum % 255) + 1 (range 1..255)."""
    return (sum(stuffed) % 255) + 1


def encode_frame(packet_type: PacketType | int, payload: bytes = b"") -> bytes:
    """Encode a PacketType and payload bytes into a complete BLE wire frame."""
    unstuffed = bytes([int(packet_type) & 0xFF]) + payload
    stuffed = cobs_encode(unstuffed)
    checksum = calculate_checksum(stuffed)
    return stuffed + bytes([checksum, 0x00])


def decode_frame(frame: bytes | bytearray) -> tuple[int, bytes]:
    """Validate and decode a single 0x00-terminated wire frame.

    Returns ``(packet_type, unstuffed_payload)`` (excluding the opcode byte).
    """
    if len(frame) < 4:
        raise ProtocolError(f"Frame too short ({len(frame)} bytes)")
    if frame[-1] != 0x00:
        raise ProtocolError("Frame missing trailing 0x00 terminator")
    stuffed = bytes(frame[:-2])
    expected_ck = calculate_checksum(stuffed)
    actual_ck = frame[-2]
    if actual_ck != expected_ck:
        raise ProtocolError(
            f"Checksum mismatch: expected 0x{expected_ck:02X}, got 0x{actual_ck:02X}"
        )
    unstuffed = cobs_decode(stuffed)
    if not unstuffed:
        raise ProtocolError("Decoded payload is empty")
    return unstuffed[0], unstuffed[1:]


class FrameParser:
    """Streaming 0x00-delimited frame reassembler (mirrors BluetoothReceiveCircularBuffer)."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, chunk: bytes | bytearray) -> list[tuple[int, bytes]]:
        """Append incoming BLE bytes and return all complete valid decoded frames."""
        self._buf.extend(chunk)
        frames: list[tuple[int, bytes]] = []
        while True:
            # Skip leading 0x00 bytes
            while self._buf and self._buf[0] == 0x00:
                del self._buf[0]
            if not self._buf:
                break
            try:
                term_idx = self._buf.index(0x00)
            except ValueError:
                break  # Incomplete frame; wait for more bytes
            raw_frame = bytes(self._buf[: term_idx + 1])
            del self._buf[: term_idx + 1]
            try:
                frames.append(decode_frame(raw_frame))
            except ProtocolError:
                # Match app behavior: drop malformed frame and continue scanning
                continue
        return frames


# ---------------------------------------------------------------------------
# Helpers for clamping and TransformRequest scaling
# ---------------------------------------------------------------------------

def _clamp_int(val: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


def _clamp_byte(val: int) -> int:
    return _clamp_int(val, 0, 255)


def _to_s8(val: float, lo: float = -128.0, hi: float = 127.0) -> int:
    clamped = max(lo, min(hi, float(val)))
    return int(clamped) & 0xFF


def _scale_input_diamond(x: float, y: float, scale: float) -> tuple[float, float]:
    """Map joystick (x, y) into the diamond |x|+|y|<=scale used by TransformRequest."""
    x = max(-1.0, min(1.0, float(x)))
    y = max(-1.0, min(1.0, float(y)))
    mag = math.hypot(x, y)
    if mag > 1.0:
        x /= mag
        y /= mag
    l1 = abs(x) + abs(y)
    if l1 > 1.0:
        x /= l1
        y /= l1
    return x * scale, y * scale


# ---------------------------------------------------------------------------
# Request Builders (Host -> Robot)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class JointAngles:
    """Joint angles for a single leg.

    Wire order inside Hermes packets is (knee, thigh, hip).
    """

    hip: int
    knee: int
    thigh: int

    def to_wire_bytes(self) -> bytes:
        return bytes([_clamp_byte(self.knee), _clamp_byte(self.thigh), _clamp_byte(self.hip)])

    @classmethod
    def from_wire_bytes(cls, data: bytes) -> "JointAngles":
        return cls(knee=data[0], thigh=data[1], hip=data[2])


@dataclass(frozen=True)
class ControlPoint:
    x: int
    y: int
    z: int

    def to_wire_bytes(self) -> bytes:
        return bytes([_clamp_byte(self.x), _clamp_byte(self.y), _clamp_byte(self.z)])


def build_connection_established() -> bytes:
    return encode_frame(PacketType.CONNECTION_ESTABLISHED)


def build_game_state(state: GameState | int, force_defaults: bool = False) -> bytes:
    return encode_frame(PacketType.GAME_STATE, bytes([int(state) & 0xFF, 1 if force_defaults else 0]))


def build_kill_streams() -> bytes:
    return encode_frame(PacketType.KILL_STREAMS)


def build_setup_battery(interval_ms: int) -> bytes:
    return encode_frame(PacketType.SETUP_BATTERY, struct.pack(">H", _clamp_int(interval_ms, 0, 0xFFFF)))


def build_setup_compass(interval_ms: int) -> bytes:
    return encode_frame(PacketType.SETUP_COMPASS, struct.pack(">H", _clamp_int(interval_ms, 0, 0xFFFF)))


def build_setup_heartbeat(interval_ms: int) -> bytes:
    return encode_frame(PacketType.SETUP_HEARTBEAT, struct.pack(">H", _clamp_int(interval_ms, 0, 0xFFFF)))


def build_setup_joint_angles(interval_ms: int) -> bytes:
    return encode_frame(PacketType.SETUP_JOINT_ANGLES, struct.pack(">H", _clamp_int(interval_ms, 0, 0xFFFF)))


def build_setup_is_on_floor(interval_ms: int) -> bytes:
    return encode_frame(PacketType.SETUP_IS_ON_FLOOR, struct.pack(">H", _clamp_int(interval_ms, 0, 0xFFFF)))


def build_setup_odometry(interval_ms: int) -> bytes:
    return encode_frame(PacketType.SETUP_ODOMETRY, struct.pack(">H", _clamp_int(interval_ms, 0, 0xFFFF)))


def build_setup_infrared(
    beacon_id: InfraredBeaconId | int,
    tx_pattern: InfraredTransmitPattern | int,
    interval_ms: int,
) -> bytes:
    # NOTE: interval_ms is little-endian uint16 in SetupInfraredRequest.
    return encode_frame(
        PacketType.SETUP_INFRARED,
        bytes([int(beacon_id) & 0xFF, int(tx_pattern) & 0xFF])
        + struct.pack("<H", _clamp_int(interval_ms, 0, 0xFFFF)),
    )


def build_head_colour_set(r: int, g: int, b: int) -> bytes:
    return encode_frame(
        PacketType.HEAD_COLOUR_SET,
        bytes([_clamp_byte(r), _clamp_byte(g), _clamp_byte(b)]),
    )


def build_head_colour_get() -> bytes:
    return encode_frame(PacketType.HEAD_COLOUR_GET)


def build_head_mode_set(mode: HeadMode | int) -> bytes:
    return encode_frame(PacketType.HEAD_MODE_SET, bytes([int(mode) & 0xFF]))


def build_head_flashing_set(
    primary: tuple[int, int, int],
    secondary: tuple[int, int, int],
    ratio: int = 128,
    duration: int = 10,
) -> bytes:
    return encode_frame(
        PacketType.HEAD_FLASHING_SET,
        bytes([
            _clamp_byte(primary[0]),
            _clamp_byte(primary[1]),
            _clamp_byte(primary[2]),
            _clamp_byte(secondary[0]),
            _clamp_byte(secondary[1]),
            _clamp_byte(secondary[2]),
            _clamp_byte(ratio),
            _clamp_byte(duration),
        ]),
    )


def build_transform(
    mode: TransformationMode | int,
    axis_a: float,
    axis_b: float,
    axis_c: float,
) -> bytes:
    """Raw TransformRequest packet (0x06) with signed int8 axes."""
    return encode_frame(
        PacketType.TRANSFORM,
        bytes([int(mode) & 0xFF, _to_s8(axis_a), _to_s8(axis_b), _to_s8(axis_c)]),
    )


def build_walk(forward: float, strafe: float = 0.0, turn: float = 0.0) -> bytes:
    """Build a Walking TransformRequest (mode=3).

    Args:
        forward: Normalized forward/backward speed in ``[-1.0, 1.0]``.
        strafe: Normalized left/right strafe speed in ``[-1.0, 1.0]``.
        turn: Normalized yaw/turn rate in ``[-1.0, 1.0]``.
    """
    sx, sy = _scale_input_diamond(strafe, forward, 80.0)
    yaw = max(-1.0, min(1.0, float(turn))) * 24.0
    return build_transform(TransformationMode.WALKING, sy, sx, yaw)


def build_body_rotation(pitch: float, roll: float, yaw: float) -> bytes:
    """Build a Rotation TransformRequest (mode=0), inputs in ``[-1.0, 1.0]`` (scale 70)."""
    return build_transform(
        TransformationMode.ROTATION,
        max(-1.0, min(1.0, pitch)) * 70.0,
        max(-1.0, min(1.0, roll)) * 70.0,
        max(-1.0, min(1.0, yaw)) * 70.0,
    )


def build_body_translation(x: float, y: float, z: float) -> bytes:
    """Build a Translation TransformRequest (mode=1), inputs in ``[-1.0, 1.0]`` (scale 45)."""
    return build_transform(
        TransformationMode.TRANSLATION,
        max(-1.0, min(1.0, x)) * 45.0,
        max(-1.0, min(1.0, y)) * 45.0,
        max(-1.0, min(1.0, z)) * 45.0,
    )


def build_center_point(x: float, y: float, z: float) -> bytes:
    """Build a CenterPoint TransformRequest (mode=2), inputs in ``[-1.0, 1.0]`` (scale 45)."""
    return build_transform(
        TransformationMode.CENTER_POINT,
        max(-1.0, min(1.0, x)) * 45.0,
        max(-1.0, min(1.0, y)) * 45.0,
        max(-1.0, min(1.0, z)) * 45.0,
    )


def build_dead_reckoning(
    forward_distance: float,
    horizontal_distance: float = 0.0,
    rotation_degrees: float = 0.0,
) -> bytes:
    """Build a DeadReckoning TransformRequest (mode=4), clamped to ``[-127, 127]``."""
    return build_transform(
        TransformationMode.DEAD_RECKONING,
        max(-127.0, min(127.0, forward_distance)),
        max(-127.0, min(127.0, horizontal_distance)),
        max(-127.0, min(127.0, rotation_degrees)),
    )


def build_dead_reckoning_stop() -> bytes:
    return build_transform(TransformationMode.DEAD_RECKONING, 0, 0, 0)


def build_take_steps(step_cycle_count: int = 1) -> bytes:
    return encode_frame(PacketType.TAKE_STEPS, bytes([_clamp_byte(step_cycle_count)]))


def build_trigger_linear_motion(
    cycles: int = 1,
    direction: InitialDirection | int = InitialDirection.FORWARD,
    motion_range: MotionRange | int = MotionRange.FULL,
    speed: int = 100,
) -> bytes:
    # Matches TriggerLinearMotionRequest.Encode: cycles == 0 is forced to 1
    c = 1 if cycles == 0 else _clamp_byte(cycles)
    return encode_frame(
        PacketType.TRIGGER_LINEAR_MOTION,
        bytes([c, int(direction) & 0xFF, int(motion_range) & 0xFF, _clamp_byte(speed)]),
    )


def build_kinematic_stance(stance: KinematicStance | int) -> bytes:
    return encode_frame(PacketType.KINEMATIC_STANCE, bytes([int(stance) & 0xFF]))


def build_kinematic_stance_extended(stance: KinematicStanceExtended | int) -> bytes:
    return encode_frame(PacketType.KINEMATIC_STANCE_EXTENDED, bytes([int(stance) & 0xFF]))


def build_twitch(direction: int, severity: int) -> bytes:
    return encode_frame(PacketType.TWITCH, bytes([_clamp_byte(direction), _clamp_byte(severity)]))


def build_directional_reaction(
    dir_x: float,
    dir_y: float,
    dir_z: float,
    rotation: float = 0.0,
    decay_rate: int = 32,
    decay_threshold: int = 10,
) -> bytes:
    def _enc_axis(v: float) -> int:
        return int(max(-80.0, min(80.0, float(v))) + 80.0) & 0xFF

    return encode_frame(
        PacketType.DIRECTIONAL_REACTION,
        bytes([
            _enc_axis(dir_x),
            _enc_axis(dir_y),
            _enc_axis(dir_z),
            _enc_axis(rotation),
            _clamp_int(decay_rate, 0, 128),
            _clamp_int(decay_threshold, 1, 100),
        ]),
    )


def build_play_animation(
    animation_id: int,
    blend_in: int = 10,
    blend_out: int = 10,
    layering_percent: int = 100,
    transform: AnimationTransform | int = AnimationTransform.NO_TRANSFORM,
) -> bytes:
    return encode_frame(
        PacketType.PLAY_ANIMATION,
        bytes([
            _clamp_byte(animation_id),
            _clamp_byte(blend_in),
            _clamp_byte(blend_out),
            _clamp_byte(layering_percent),
            int(transform) & 0xFF,
        ]),
    )


def build_play_animation_hold(
    animation_id: int,
    blend_in: int = 10,
    blend_out: int = 10,
    modify: int = 100,
    transform: AnimationTransform | int = AnimationTransform.NO_TRANSFORM,
    pause_frame: int = 0,
    pause_timeout: int = 0,
) -> bytes:
    return encode_frame(
        PacketType.PLAY_ANIMATION_HOLD,
        bytes([
            _clamp_byte(animation_id),
            _clamp_byte(blend_in),
            _clamp_byte(blend_out),
            _clamp_byte(modify),
            int(transform) & 0xFF,
        ])
        + struct.pack(">H", _clamp_int(pause_frame, 0, 0xFFFF))
        + bytes([_clamp_byte(pause_timeout)]),
    )


def build_play_animation_loop(
    animation_id: int,
    blend_in: int = 10,
    blend_out: int = 10,
    modify: int = 100,
    transform: AnimationTransform | int = AnimationTransform.NO_TRANSFORM,
    loop_a_frame: int = 0,
    loop_b_frame: int = 0,
) -> bytes:
    return encode_frame(
        PacketType.PLAY_ANIMATION_LOOP,
        bytes([
            _clamp_byte(animation_id),
            _clamp_byte(blend_in),
            _clamp_byte(blend_out),
            _clamp_byte(modify),
            int(transform) & 0xFF,
        ])
        + struct.pack(">HH", _clamp_int(loop_a_frame, 0, 0xFFFF), _clamp_int(loop_b_frame, 0, 0xFFFF)),
    )


def build_animation_controls(command: AnimationCommand | int) -> bytes:
    return encode_frame(PacketType.ANIMATION_CONTROLS, bytes([int(command) & 0xFF]))


def build_set_leg_compliance(fl: int, fr: int, bl: int, br: int) -> bytes:
    return encode_frame(
        PacketType.SET_LEG_COMPLIANCE,
        bytes([_clamp_byte(fl), _clamp_byte(fr), _clamp_byte(bl), _clamp_byte(br)]),
    )


def build_set_leg_joint_angles(
    fl: JointAngles,
    fr: JointAngles,
    bl: JointAngles,
    br: JointAngles,
) -> bytes:
    return encode_frame(
        PacketType.SET_LEG_JOINT_ANGLES,
        fl.to_wire_bytes() + fr.to_wire_bytes() + bl.to_wire_bytes() + br.to_wire_bytes(),
    )


def build_set_leg_control_points(
    fl: ControlPoint,
    fr: ControlPoint,
    bl: ControlPoint,
    br: ControlPoint,
) -> bytes:
    return encode_frame(
        PacketType.SET_LEG_CONTROL_POINT,
        fl.to_wire_bytes() + fr.to_wire_bytes() + bl.to_wire_bytes() + br.to_wire_bytes(),
    )


def build_set_leg_damage(fl: int, fr: int, bl: int, br: int) -> bytes:
    return encode_frame(
        PacketType.SET_LEG_DAMAGE,
        bytes([_clamp_byte(fl), _clamp_byte(fr), _clamp_byte(bl), _clamp_byte(br)]),
    )


def build_imu_reset() -> bytes:
    return encode_frame(PacketType.IMU_RESET)


def build_clear_odometry() -> bytes:
    return encode_frame(PacketType.CLEAR_ODOMETRY)


def build_ir_mode_set(mode: IRMode | int) -> bytes:
    return encode_frame(PacketType.INFRARED_MODE_SET, bytes([int(mode) & 0xFF]))


def build_ir_intensity_set(tx_power: int) -> bytes:
    return encode_frame(PacketType.INFRARED_INTENSITY_SET, bytes([_clamp_byte(tx_power)]))


def build_ir_intensity_get() -> bytes:
    return encode_frame(PacketType.INFRARED_INTENSITY_GET)


def build_ir_message_config(
    message: int,
    tx_pattern: InfraredTransmitPattern | int,
    interval_ms: int,
    num_messages: int,
    return_to_listen: bool = True,
) -> bytes:
    # NOTE: interval_ms is little-endian uint16 in InfraredMessageConfig.
    return encode_frame(
        PacketType.INFRARED_MESSAGE_CONFIG,
        bytes([_clamp_byte(message), int(tx_pattern) & 0xFF])
        + struct.pack("<H", _clamp_int(interval_ms, 0, 0xFFFF))
        + bytes([_clamp_byte(num_messages), 1 if return_to_listen else 0]),
    )


def build_ir_message_burst(
    message: int,
    tx_pattern: InfraredTransmitPattern | int,
    return_to_listen: bool = True,
) -> bytes:
    return encode_frame(
        PacketType.INFRARED_SEND_MESSAGE_BURST,
        bytes([_clamp_byte(message), int(tx_pattern) & 0xFF, 1 if return_to_listen else 0]),
    )


def build_robot_firmware_version() -> bytes:
    return encode_frame(PacketType.ROBOT_FIRMWARE_VERSION)


def build_bluetooth_version() -> bytes:
    return encode_frame(PacketType.BLUETOOTH_VERSION)


def build_robot_serial_number() -> bytes:
    return encode_frame(PacketType.ROBOT_SERIAL_NUMBER)


def build_leg_version(leg: LegLocation | int) -> bytes:
    return encode_frame(PacketType.LEG_VERSION, bytes([int(leg) & 0xFF]))


def build_leg_serial_number(leg: LegLocation | int) -> bytes:
    return encode_frame(PacketType.LEG_SERIAL_NUMBER, bytes([int(leg) & 0xFF]))


def build_addon_get(location: AddonLocation | int) -> bytes:
    return encode_frame(PacketType.ADDON_GET, bytes([int(location) & 0xFF]))


def build_addon_serial_number(location: AddonLocation | int) -> bytes:
    return encode_frame(PacketType.ADDON_SERIAL_NUMBER, bytes([int(location) & 0xFF]))


def build_robot_statistic_get(stat: RobotStatistic | int) -> bytes:
    return encode_frame(PacketType.ROBOT_STATISTIC_GET, bytes([int(stat) & 0xFF]))


def build_leg_statistics_trigger_get_all() -> bytes:
    return encode_frame(PacketType.LEG_STATISTICS_TRIGGER_GET_ALL)


def build_leg_statistic_get(leg: LegLocation | int, stat: LegStatistic | int) -> bytes:
    return encode_frame(PacketType.LEG_STATISTIC_GET, bytes([int(leg) & 0xFF, int(stat) & 0xFF]))


def build_gait_get_all() -> bytes:
    return encode_frame(PacketType.GAIT_GET_ALL)


# ---------------------------------------------------------------------------
# Response & Stream Dataclasses (Robot -> Host)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BatteryStatus:
    voltage_mv: int
    current_ma: int

    @property
    def voltage_v(self) -> float:
        return self.voltage_mv / 1000.0

    @property
    def percent(self) -> float:
        pct = (self.voltage_mv - BATTERY_VOLTAGE_MIN_MV) / (
            BATTERY_VOLTAGE_MAX_MV - BATTERY_VOLTAGE_MIN_MV
        )
        return max(0.0, min(100.0, pct * 100.0))


@dataclass(frozen=True)
class CompassReading:
    degrees: int


@dataclass(frozen=True)
class OdometryReading:
    forward_mm: int
    left_right_mm: int
    heading_change_deg: int
    is_walking: bool


@dataclass(frozen=True)
class JointAnglesReading:
    front_left: JointAngles
    front_right: JointAngles
    back_left: JointAngles
    back_right: JointAngles


@dataclass(frozen=True)
class HeadColour:
    r: int
    g: int
    b: int


@dataclass(frozen=True)
class FirmwareVersion:
    major: int
    minor: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}"


@dataclass(frozen=True)
class PartIdentifier:
    part_type: int
    variant: int
    serial: int


@dataclass(frozen=True)
class LegVersionInfo:
    location: LegLocation
    is_present: bool
    firmware: FirmwareVersion
    bootloader: FirmwareVersion


@dataclass(frozen=True)
class LegSerialInfo:
    location: LegLocation
    is_present: bool
    identifier: PartIdentifier


@dataclass(frozen=True)
class AddonInfo:
    location: AddonLocation
    hardware_type: HardwareType
    variant: int
    provenance: ProvenanceType
    serial: int


@dataclass(frozen=True)
class RobotStatisticValue:
    stat_type: RobotStatistic
    value: int
    serial: int


@dataclass(frozen=True)
class LegStatisticValue:
    location: LegLocation
    is_present: bool
    stat_type: LegStatistic
    value: int
    serial: int


@dataclass(frozen=True)
class InfraredPacket:
    mode: int
    front: tuple[int, int]
    right: tuple[int, int]
    back: tuple[int, int]
    left: tuple[int, int]


@dataclass(frozen=True)
class DecodedResponse:
    packet_type: int
    payload: bytes
    parsed: Any = None


def parse_response(packet_type: int, payload: bytes) -> DecodedResponse:
    """Decode an unstuffed response payload into a typed dataclass when known."""
    parsed: Any = None
    try:
        if packet_type == PacketType.STREAM_BATTERY and len(payload) == 4:
            voltage_mv, current_ma = struct.unpack(">HH", payload)
            parsed = BatteryStatus(voltage_mv=voltage_mv, current_ma=current_ma)
        elif packet_type == PacketType.STREAM_COMPASS and len(payload) == 1:
            parsed = CompassReading(degrees=payload[0] * 2)
        elif packet_type == PacketType.STREAM_IS_ON_FLOOR and len(payload) == 1:
            parsed = payload[0] == 1
        elif packet_type == PacketType.STREAM_ODOMETRY and len(payload) == 7:
            fwd, lr, hdg, walking = struct.unpack(">hhhB", payload)
            parsed = OdometryReading(
                forward_mm=fwd,
                left_right_mm=lr,
                heading_change_deg=hdg,
                is_walking=walking != 0,
            )
        elif packet_type == PacketType.STREAM_JOINT_ANGLES and len(payload) == 12:
            parsed = JointAnglesReading(
                front_left=JointAngles.from_wire_bytes(payload[0:3]),
                front_right=JointAngles.from_wire_bytes(payload[3:6]),
                back_left=JointAngles.from_wire_bytes(payload[6:9]),
                back_right=JointAngles.from_wire_bytes(payload[9:12]),
            )
        elif packet_type == PacketType.HEAD_COLOUR_GET_DATA_ACK and len(payload) == 3:
            parsed = HeadColour(r=payload[0], g=payload[1], b=payload[2])
        elif packet_type == PacketType.ROBOT_FIRMWARE_VERSION_DATA_ACK and len(payload) == 2:
            parsed = FirmwareVersion(major=payload[0], minor=payload[1])
        elif packet_type == PacketType.BLUETOOTH_VERSION_DATA_ACK and len(payload) == 1:
            parsed = payload[0]
        elif packet_type == PacketType.ROBOT_SERIAL_NUMBER_DATA_ACK and len(payload) == 7:
            ptype, variant, serial = struct.unpack(">HBI", payload)
            parsed = PartIdentifier(part_type=ptype, variant=variant, serial=serial)
        elif packet_type == PacketType.LEG_VERSION_DATA_ACK and len(payload) == 6:
            loc, present, fmaj, fmin, bmaj, bmin = struct.unpack(">BBBBBB", payload)
            parsed = LegVersionInfo(
                location=LegLocation(loc),
                is_present=present != 0,
                firmware=FirmwareVersion(fmaj, fmin),
                bootloader=FirmwareVersion(bmaj, bmin),
            )
        elif packet_type == PacketType.LEG_SERIAL_NUMBER_DATA_ACK and len(payload) == 9:
            loc, present, ptype, variant, serial = struct.unpack(">BBHBI", payload)
            parsed = LegSerialInfo(
                location=LegLocation(loc),
                is_present=present != 0,
                identifier=PartIdentifier(part_type=ptype, variant=variant, serial=serial),
            )
        elif packet_type == PacketType.ADDON_GET_DATA_ACK and len(payload) == 8:
            loc, hw, variant, prov, serial = struct.unpack(">BBBBI", payload)
            parsed = AddonInfo(
                location=AddonLocation(loc),
                hardware_type=HardwareType(hw),
                variant=variant,
                provenance=ProvenanceType(prov),
                serial=serial,
            )
        elif packet_type == PacketType.ROBOT_STATISTIC_GET_DATA_ACK and len(payload) == 9:
            stat_t, val, serial = struct.unpack(">BII", payload)
            parsed = RobotStatisticValue(
                stat_type=RobotStatistic(stat_t),
                value=val,
                serial=serial,
            )
        elif packet_type == PacketType.LEG_STATISTIC_GET_DATA_ACK and len(payload) == 11:
            loc, present, stat_t, val, serial = struct.unpack(">BBBII", payload)
            parsed = LegStatisticValue(
                location=LegLocation(loc),
                is_present=present != 0,
                stat_type=LegStatistic(stat_t),
                value=val,
                serial=serial,
            )
        elif packet_type == PacketType.INFRARED_INTENSITY_GET_REPLY and len(payload) == 1:
            parsed = payload[0]
        elif packet_type == PacketType.INFRARED_PACKET_RECEIVED and len(payload) == 9:
            parsed = InfraredPacket(
                mode=payload[0],
                front=(payload[1], payload[2]),
                right=(payload[3], payload[4]),
                back=(payload[5], payload[6]),
                left=(payload[7], payload[8]),
            )
    except (ValueError, struct.error):
        parsed = None
    return DecodedResponse(packet_type=packet_type, payload=payload, parsed=parsed)
