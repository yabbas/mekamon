"""MekaMon wire protocol: framing, command builders and reply decoding. No I/O here.

Taken from the decompiled MekaMon 2.3.0 app; PROTOCOL.md describes every message.

    frame = COBS(payload) + checksum + 0x00
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum, IntFlag

NAME_PREFIX = "MEKA_"
NUS_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"   # host -> robot
NUS_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # robot -> host

# The firmware-update group. Never sent: a stray one could brick a robot that can
# no longer be repaired. 31 (Twitch) sits inside the range but is harmless.
# Firmware 2.18 adds more, which the app never uses: 240 requests the bootloader and
# restarts with no checks, 248 writes update data, and 255 starts the two-byte IDs,
# which include a second set of update commands (0xFF13-0xFF1F).
FIRMWARE_IDS = frozenset(range(18, 31)) | {32, 33, 240, 248, 254, 255}

# The largest values the app itself sends when walking.
APP_WALK_MAX = 80
APP_TURN_MAX = 24


# --- names ---------------------------------------------------------------

class Cmd(IntEnum):
    ADDON_GET = 1
    ANIMATION = 2  # the 1.x apps' animation command; firmware 1.10 uses it
    SETUP_COMPASS = 3
    GAIT_SET = 4
    SETUP_INFRARED = 5
    TRANSFORM = 6
    GAME_STATE = 7
    KINEMATIC_STANCE = 8
    SETUP_BATTERY = 10
    FIRMWARE_VERSION = 11
    GAIT_SET_ALL = 13
    GAIT_GET_ALL = 14
    CONNECTION_ESTABLISHED = 16
    SETUP_HEARTBEAT = 17
    TWITCH = 31
    ROBOT_SERIAL = 34
    LEG_SERIAL = 35
    ADDON_SERIAL = 36
    LEG_VERSION = 37
    INFRARED_INTENSITY_SET = 39
    INFRARED_INTENSITY_GET = 40
    ROBOT_STATISTIC_GET = 43
    LEG_STATISTICS_REFRESH = 44
    LEG_STATISTIC_GET = 45
    HEAD_COLOUR_SET = 46
    HEAD_COLOUR_GET = 47
    IMU_START_STATIC = 48
    IMU_STOP_STATIC = 49
    IMU_START_COMPASS = 50
    IMU_STOP_COMPASS = 51
    IMU_SETUP_COMPASS = 52
    IMU_IS_CALIBRATED = 53
    IMU_SET_INCLINATION = 54
    IMU_SET_DECLINATION = 55
    IMU_SETUP_STATIC = 56
    BLUETOOTH_VERSION = 57
    SET_LEG_JOINT_ANGLES = 58
    SET_LEG_CONTROL_POINT = 59
    SETUP_JOINT_ANGLES = 60
    SET_LEG_COMPLIANCE = 61
    IMU_RESET = 208
    SETUP_IS_ON_FLOOR = 218
    PLAY_ANIMATION = 220
    PLAY_ANIMATION_HOLD = 221
    PLAY_ANIMATION_LOOP = 222
    TAKE_STEPS = 224
    CLEAR_ODOMETRY = 225
    SETUP_ODOMETRY = 227
    ANIMATION_CONTROLS = 229
    HEAD_MODE_SET = 230
    KINEMATIC_STANCE_EXTENDED = 232
    HEAD_FLASHING_SET = 234
    SET_LEG_DAMAGE = 236
    DIRECTIONAL_REACTION = 237
    TRIGGER_LINEAR_MOTION = 238
    KILL_STREAMS = 247
    INFRARED_MODE_SET = 250
    INFRARED_MESSAGE_CONFIG = 251
    INFRARED_SEND_BURST = 252


CHECKSUM_ERROR = 128
COMMAND_ERROR = 129

RESPONSE_NAMES = {
    6: "TransformAck",
    128: "ChecksumError", 129: "CommandError", 130: "GaitSetAck", 131: "AnimationAck",
    132: "KinematicStanceAck", 133: "GameStateAck", 134: "StreamBattery",
    135: "AddonGetData", 136: "StreamInfrared", 137: "SetupInfraredAck",
    138: "RobotFirmwareVersionData", 140: "StreamCompass", 141: "SetupCompassAck",
    142: "SetupBatteryAck", 143: "GaitSetAllAck", 144: "GaitGetAllData",
    145: "ConnectionEstablishedAck", 146: "SetupHeartbeatAck", 147: "StreamHeartbeat",
    149: "FirmwareStatusData", 150: "FirmwareOpenAck", 151: "FirmwareCloseAck",
    152: "FirmwareSectorOpenAck", 153: "FirmwareSectorCloseAck",
    154: "FirmwareSectorCheckData", 155: "FirmwareAbandonAck", 158: "FirmwareValidAck",
    159: "FirmwareSectorVerifyAck", 160: "FirmwareSectorRejectAck",
    161: "FirmwareForceBootloadAck", 162: "FirmwareSoftResetAck",
    163: "RobotSerialNumberData", 164: "LegSerialNumberData",
    165: "AddonSerialNumberData", 166: "LegVersionData",
    168: "InfraredIntensitySetAck", 169: "InfraredIntensityData",
    173: "RobotStatisticData", 174: "LegStatisticsTriggerGetAllAck",
    175: "LegStatisticData", 176: "HeadColourSetAck", 177: "HeadColourGetData",
    178: "ImuStartStaticAck", 179: "ImuStopStaticAck", 180: "ImuStartCompassAck",
    181: "ImuSetupCompassAck", 182: "ImuStreamCompass", 183: "ImuStopCompassAck",
    184: "ImuIsCalibratedData", 185: "ImuSetInclinationAck",
    186: "ImuSetDeclinationAck", 187: "EnterSleepAck", 188: "ExitSleepAck",
    189: "ImuSetupStaticAck", 190: "ImuStreamStatic", 191: "BluetoothVersionData",
    192: "SetLegJointAnglesAck", 193: "SetLegControlPointAck",
    194: "SetupJointAnglesAck", 195: "StreamJointAngles", 196: "SetLegComplianceAck",
    198: "InfraredPacketReceived", 199: "EventEducational", 208: "ImuResetAck",
    218: "SetupIsOnFloorAck", 219: "StreamIsOnFloor", 220: "PlayAnimationAck",
    221: "PlayAnimationHoldAck", 222: "PlayAnimationLoopAck", 224: "TakeStepsAck",
    225: "ClearOdometryAck", 227: "SetupOdometryAck", 228: "StreamOdometry",
    229: "AnimationControlsAck", 230: "HeadModeSetAck",
    232: "KinematicStanceExtendedAck", 234: "HeadFlashingSetAck",
    236: "SetLegDamageAck", 237: "DirectionalReactionAck",
    238: "TriggerLinearMotionAck", 247: "KillStreamsAck", 250: "InfraredModeSetAck",
    251: "InfraredMessageConfigAck", 252: "InfraredSendBurstAck",
}

# Command ID -> ID of the reply the app waits for. Twitch (31) has none.
EXPECTED_REPLY = {
    1: 135, 2: 131, 3: 141, 4: 130, 5: 137, 6: 6, 7: 133, 8: 132, 10: 142, 11: 138, 13: 143,
    14: 144, 16: 145, 17: 146, 34: 163, 35: 164, 36: 165, 37: 166, 39: 168, 40: 169,
    43: 173, 44: 174, 45: 175, 46: 176, 47: 177, 48: 178, 49: 179, 50: 180, 51: 183,
    52: 181, 53: 184, 54: 185, 55: 186, 56: 189, 57: 191, 58: 192, 59: 193, 60: 194,
    61: 196,
    **{i: i for i in (208, 218, 220, 221, 222, 224, 225, 227, 229, 230, 232, 234, 236,
                      237, 238, 247, 250, 251, 252)},
}


class Layout(IntEnum):
    """Byte layout of the motion command."""
    MODE = 0    # [6, mode, forward, strafe, turn]: what app 2.3.0 sends
    LEGACY = 1  # [6, strafe, forward, turn]: firmware up to 2.15


# The newest firmware known to use the legacy layout. 1.10 was tested on a real robot;
# 2.13, 2.14 and 2.15 were read from their code, as was the mode layout in 2.17 and 2.18.
# 2.16 was never found, so treating it as mode is a guess.
LAST_LEGACY_FIRMWARE = (2, 15)


def layout_for(version: "Version") -> Layout:
    if (version.major, version.minor) <= LAST_LEGACY_FIRMWARE:
        return Layout.LEGACY
    return Layout.MODE


def has_v2_commands(version: "Version") -> bool:
    """Whether the firmware knows the newer animation and head light commands.

    Separate from the layout: 2.13-2.15 have these but still use the legacy layout.
    """
    return version.major >= 2


class TransformMode(IntEnum):
    ROTATION = 0
    TRANSLATION = 1
    CENTRE_POINT = 2
    WALKING = 3
    DEAD_RECKONING = 4


class GameState(IntEnum):
    IDLE = 0
    PLAY = 1
    SLEEP = 2
    PASSIVE = 3
    GAME_CREATE = 5


class Stance(IntEnum):
    GYRATE = 0
    MIMIC = 1
    LINEAR = 2
    KINEMATIC = 3        # normal walking
    LEG_CONTROL_POINT = 4
    LEG_JOINT_ANGLES = 5
    CREATE = 6


class GaitParam(IntEnum):
    STANCE_ANGLE = 0
    STANCE_DISTANCE = 1
    WALKING_SPEED = 2
    STEP_DURATION = 3
    STEP_SHIFT = 4
    STEP_HEIGHT = 5
    GAIT_TYPE = 6
    BODY_HEIGHT = 7
    CRANK_RANDOMNESS = 8
    STANCE_RANDOMNESS = 9


class GaitType(IntEnum):
    TROT = 2
    CRAWL = 4


class Leg(IntEnum):
    FRONT_LEFT = 0
    FRONT_RIGHT = 1
    BACK_LEFT = 2
    BACK_RIGHT = 3


class Addon(IntEnum):
    FRONT_LEFT = 0
    FRONT_RIGHT = 1
    BACK_LEFT = 2
    BACK_RIGHT = 3
    LEFT_SHOULDER = 4
    RIGHT_SHOULDER = 5
    BACK = 6


class HeadMode(IntEnum):
    SLEEP = 0
    NORMAL = 1
    CUSTOM = 2
    RAINBOW = 3
    ERROR = 4
    SNOOZE = 5
    FLASHING = 6


class AnimationControl(IntEnum):
    PLAY = 0
    PAUSE = 1
    END = 7


class AnimationTransform(IntEnum):
    NONE = 0
    MIRROR_LEFT_RIGHT = 1
    MIRROR_FRONT_BACK = 2
    ROTATE_90_CCW = 3
    ROTATE_180_CCW = 4
    ROTATE_270_CCW = 5


class InfraredMode(IntEnum):
    OFF = 0
    BEACON = 1
    MESSAGE = 2
    MESSAGE_LISTEN_ONLY = 3


class InfraredSide(IntFlag):
    FRONT = 1
    RIGHT = 2
    BACK = 4
    LEFT = 8
    ALL = 15


class RobotStatistic(IntEnum):
    POWER_ON_SECONDS = 0
    BLUETOOTH_PACKETS = 1
    BLUETOOTH_BYTES = 2
    BLUETOOTH_BAD_PACKETS = 3
    SERIAL_CHARACTERS = 4
    GAME_ANIMATIONS = 5
    IDLE_ANIMATIONS = 6
    INFRARED_PACKETS = 7
    POWER_UP_CYCLES = 8
    WATCHDOGS = 9
    BLUETOOTH_CONNECTIONS = 10
    BLUETOOTH_DISCONNECTIONS = 11
    LEG_RECOVERIES = 12


class LegStatistic(IntEnum):
    KNEE_DISTANCE = 0
    THIGH_DISTANCE = 1
    POWER_ON_SECONDS = 2
    FAULTS = 3
    POWER_UP_CYCLES = 4
    WATCHDOGS = 5
    LAST_FAULT = 6
    HIP_DISTANCE = 7
    BROWNOUTS = 8


class Stream(IntEnum):
    """Periodic readings. Each value is the command that sets the period."""
    BATTERY = 10
    COMPASS = 3
    HEARTBEAT = 17
    ON_FLOOR = 218
    JOINT_ANGLES = 60
    ODOMETRY = 227


STREAM_REPLY = {
    Stream.BATTERY: 134, Stream.COMPASS: 140, Stream.HEARTBEAT: 147,
    Stream.ON_FLOOR: 219, Stream.JOINT_ANGLES: 195, Stream.ODOMETRY: 228,
}


# --- framing -------------------------------------------------------------

def cobs_encode(data: bytes) -> bytes:
    out = bytearray([0])
    code_at, code = 0, 1
    for i, byte in enumerate(data):
        if byte:
            out.append(byte)
            code += 1
        if byte == 0 or (code == 0xFF and i + 1 < len(data)):
            out[code_at] = code
            code_at, code = len(out), 1
            out.append(0)
    out[code_at] = code
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        code = data[i]
        if code == 0 or i + code > len(data):
            raise ValueError("malformed COBS data")
        out += data[i + 1:i + code]
        i += code
        if code < 0xFF and i < len(data):
            out.append(0)
    return bytes(out)


def checksum(encoded: bytes, modulus: int = 255) -> int:
    """Sum of the COBS-encoded bytes modulo 255, plus one; never zero.

    modulus 256 gives (sum + 1) % 256, as used by the 2018-19 projects. The app
    uses 255. The two are identical whenever the sum is below 255.
    """
    if modulus == 255:
        return sum(encoded) % 255 + 1
    if modulus == 256:
        return (sum(encoded) + 1) % 256
    raise ValueError("checksum modulus must be 255 or 256")


def encode_frame(payload: bytes, modulus: int = 255) -> bytes:
    if not payload:
        raise ValueError("empty payload")
    if payload[0] in FIRMWARE_IDS:
        raise ValueError(f"command {payload[0]} is a firmware-update command; refusing")
    body = cobs_encode(payload)
    return body + bytes([checksum(body, modulus), 0])


@dataclass(frozen=True)
class Message:
    payload: bytes
    checksum_ok: bool

    @property
    def id(self) -> int:
        return self.payload[0]

    @property
    def name(self) -> str:
        return RESPONSE_NAMES.get(self.id, f"Unknown_{self.id}")

    @property
    def data(self):
        """The decoded contents, or None for a bare acknowledgement."""
        return decode(self.payload)

    def __str__(self) -> str:
        flag = "" if self.checksum_ok else "  [BAD CHECKSUM]"
        detail = self.payload[1:].hex(" ") if self.data is None else str(self.data)
        return f"{self.name}({self.id}) {detail}{flag}"


class FrameReader:
    """Reassembles messages from notifications, which may split or join frames."""

    MAX_BUFFER = 4096

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[Message]:
        self._buffer += data
        *frames, rest = bytes(self._buffer).split(b"\0")
        self._buffer = bytearray(rest[-self.MAX_BUFFER:])
        messages = []
        for frame in frames:
            if len(frame) < 2:
                continue
            body, received = frame[:-1], frame[-1]
            try:
                payload = cobs_decode(body)
            except ValueError:
                continue
            if payload:
                ok = received in (checksum(body, 255), checksum(body, 256))
                messages.append(Message(payload, ok))
        return messages


# --- value types ---------------------------------------------------------

@dataclass(frozen=True)
class Joints:
    """One leg's raw joint values. Unsigned; standing is hip 150, knee 180, thigh 125."""
    hip: int
    knee: int
    thigh: int


# The extremes found in the 121 motions shipped with the app. Not the mechanical
# limits, which are unknown.
JOINT_LIMITS = {"hip": (100, 200), "knee": (101, 200), "thigh": (50, 150)}


_GAIT_SCALE = {  # parameter: (multiplier, offset); low limit is the offset
    GaitParam.STANCE_ANGLE: (90, 0), GaitParam.STANCE_DISTANCE: (200, 0),
    GaitParam.WALKING_SPEED: (150, 0), GaitParam.STEP_DURATION: (75, 15),
    GaitParam.STEP_SHIFT: (75, 15), GaitParam.STEP_HEIGHT: (120, 0),
    GaitParam.BODY_HEIGHT: (120, 0), GaitParam.CRANK_RANDOMNESS: (100, 0),
    GaitParam.STANCE_RANDOMNESS: (100, 0),
}


def gait_byte(param: GaitParam, value: float) -> int:
    """Convert the app's 0..1 slider value to the byte it sends."""
    if param == GaitParam.GAIT_TYPE:
        return int(GaitType(value))
    scale, offset = _GAIT_SCALE[param]
    if not 0 <= value <= 1:
        raise ValueError(f"{param.name.lower()} must be 0..1, got {value}")
    return int(value * scale + offset + 1e-6)  # the app truncates


def gait_range(param: GaitParam) -> tuple[int, int]:
    """The lowest and highest byte the app sends for a setting."""
    scale, offset = _GAIT_SCALE[param]
    return offset, offset + scale


def gait_value(param: GaitParam, byte: int) -> float | int:
    """The inverse of gait_byte."""
    if param == GaitParam.GAIT_TYPE:
        return byte
    scale, offset = _GAIT_SCALE[param]
    return max(0.0, min(1.0, (byte - offset) / scale))


@dataclass(frozen=True)
class Gait:
    """A whole walking style, in the app's 0..1 units. Fields are in wire order."""
    stance_angle: float = 0.5
    stance_distance: float = 0.55
    walking_speed: float = 0.5
    step_duration: float = 0.54
    step_shift: float = 0.74
    step_height: float = 0.75
    gait_type: int = GaitType.TROT
    body_height: float = 0.3
    crank_randomness: float = 0.0
    stance_randomness: float = 0.0

    def to_bytes(self) -> bytes:
        return bytes(gait_byte(p, getattr(self, p.name.lower())) for p in GaitParam)

    @classmethod
    def from_bytes(cls, data: bytes) -> "Gait":
        # Firmware 1.10 sends 8 values, without the two randomness ones.
        return cls(*(gait_value(p, b) for p, b in zip(GaitParam, data)))


# --- decoded replies -----------------------------------------------------

@dataclass(frozen=True)
class CommandError:
    command: int


@dataclass(frozen=True)
class Version:
    major: int
    minor: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}"


@dataclass(frozen=True)
class Battery:
    millivolts: int
    current: int  # unit not stated by the app

    @property
    def level(self) -> float:
        """0..1, computed the way the app's meter does (8.5 V to 12 V)."""
        return max(0.0, min(1.0, (self.millivolts - 8500) / 3500))


@dataclass(frozen=True)
class Compass:
    degrees: int


@dataclass(frozen=True)
class OnFloor:
    on_floor: bool


@dataclass(frozen=True)
class Odometry:
    forward_mm: int
    sideways_mm: int
    heading_degrees: int
    walking: bool


@dataclass(frozen=True)
class JointAngles:
    front_left: Joints
    front_right: Joints
    back_left: Joints
    back_right: Joints

    @property
    def pose(self) -> tuple[Joints, Joints, Joints, Joints]:
        return self.front_left, self.front_right, self.back_left, self.back_right


@dataclass(frozen=True)
class LegsAccepted:
    """Reply to a joint-angle command: True if every angle for that leg was in range.

    The robot sends 0 for that. Otherwise it limits the angle, still moves, and sends
    1 knee + 2 thigh + 4 hip (2.18 code). For control points (193) this is a guess.
    """
    front_left: bool
    front_right: bool
    back_left: bool
    back_right: bool


@dataclass(frozen=True)
class Part:
    """A serial number. location is None for the robot body."""
    location: int | None
    present: bool
    type: int
    variant: int
    serial: int


@dataclass(frozen=True)
class AddonInfo:
    location: int
    hardware: int
    variant: int
    provenance: int
    serial: int


@dataclass(frozen=True)
class LegVersions:
    leg: int
    present: bool
    firmware: Version
    bootloader: Version


@dataclass(frozen=True)
class Statistic:
    location: int | None
    present: bool
    type: int
    value: int
    serial: int


@dataclass(frozen=True)
class Colour:
    red: int
    green: int
    blue: int


@dataclass(frozen=True)
class CalibrationProgress:
    x: int
    y: int
    z: int


@dataclass(frozen=True)
class Flag:
    value: bool


@dataclass(frozen=True)
class Number:
    value: int


@dataclass(frozen=True)
class InfraredPacket:
    """One (first, second) pair per receiver: front, right, back, left.

    In BEACON mode a pair is (transmitter ID, transmitting side); in MESSAGE mode
    it is (data byte, 1 if something was received).
    """
    mode: int
    front: tuple[int, int]
    right: tuple[int, int]
    back: tuple[int, int]
    left: tuple[int, int]


@dataclass(frozen=True)
class Event:
    """EventEducational: something happened to the robot."""
    kind: str
    value: int


EVENT_KINDS = {5: "tap", 7: "right way up", 8: "upside down", 10: "joint pushed",
               19: "power button pressed", 20: "power button sequence", 21: "on floor"}


def _u16(d: bytes, i: int) -> int:
    return int.from_bytes(d[i:i + 2], "big")


def _u32(d: bytes, i: int) -> int:
    return int.from_bytes(d[i:i + 4], "big")


def _legs_angles(d: bytes) -> JointAngles:
    return JointAngles(*(Joints(knee=d[i], thigh=d[i + 1], hip=d[i + 2])
                         for i in (1, 4, 7, 10)))


# reply ID: (payload length, decoder)
_DECODERS = {
    129: (2, lambda d: CommandError(d[1])),
    134: (5, lambda d: Battery(_u16(d, 1), _u16(d, 3))),
    135: (9, lambda d: AddonInfo(d[1], d[2], d[3], d[4], _u32(d, 5))),
    138: (3, lambda d: Version(d[1], d[2])),
    140: (2, lambda d: Compass(d[1] * 2)),
    144: (9, lambda d: Gait.from_bytes(d[1:11])),
    163: (8, lambda d: Part(None, True, _u16(d, 1), d[3], _u32(d, 4))),
    164: (10, lambda d: Part(d[1], bool(d[2]), _u16(d, 3), d[5], _u32(d, 6))),
    165: (10, lambda d: Part(d[1], bool(d[2]), _u16(d, 3), d[5], _u32(d, 6))),
    166: (7, lambda d: LegVersions(d[1], bool(d[2]), Version(d[3], d[4]),
                                   Version(d[5], d[6]))),
    169: (2, lambda d: Number(d[1])),
    173: (10, lambda d: Statistic(None, True, d[1], _u32(d, 2), _u32(d, 6))),
    175: (12, lambda d: Statistic(d[1], bool(d[2]), d[3], _u32(d, 4), _u32(d, 8))),
    177: (4, lambda d: Colour(d[1], d[2], d[3])),
    182: (4, lambda d: CalibrationProgress(d[1], d[2], d[3])),
    184: (2, lambda d: Flag(bool(d[1]))),
    190: (2, lambda d: Flag(bool(d[1]))),
    191: (2, lambda d: Number(d[1])),
    192: (5, lambda d: LegsAccepted(*(b == 0 for b in d[1:5]))),
    193: (5, lambda d: LegsAccepted(*(b == 0 for b in d[1:5]))),
    195: (13, _legs_angles),
    198: (10, lambda d: InfraredPacket(d[1], *((d[i], d[i + 1]) for i in (2, 4, 6, 8)))),
    199: (3, lambda d: Event(EVENT_KINDS.get(d[1], f"unknown {d[1]}"), d[2])),
    219: (2, lambda d: OnFloor(d[1] == 1)),
    228: (8, lambda d: Odometry(*struct.unpack(">hhh", d[1:7]), bool(d[7]))),
}


def decode(payload: bytes):
    """Decode a reply. None if it carries no data, is unknown, or is too short."""
    entry = _DECODERS.get(payload[0])
    if entry is None or len(payload) < entry[0]:
        return None
    return entry[1](payload)


# --- command builders ----------------------------------------------------

def _signed(name: str, value: int) -> int:
    if not -127 <= value <= 127:
        raise ValueError(f"{name} must be -127..127, got {value}")
    return int(value) & 0xFF


def _byte(name: str, value: int, low: int = 0, high: int = 255) -> int:
    if not low <= value <= high:
        raise ValueError(f"{name} must be {low}..{high}, got {value}")
    return int(value)


def _word(name: str, value: int) -> bytes:
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"{name} must be 0..65535, got {value}")
    return int(value).to_bytes(2, "big")


def _unit(name: str, value: float, scale: float) -> int:
    if not -1 <= value <= 1:
        raise ValueError(f"{name} must be -1..1, got {value}")
    return _signed(name, int(value * scale))


def command(cmd: Cmd, *args: int) -> bytes:
    """A command whose arguments are already plain bytes."""
    return bytes([cmd, *(_byte("argument", a) for a in args)])


def connection_established() -> bytes:
    return command(Cmd.CONNECTION_ESTABLISHED)


def game_state(state: int = GameState.PLAY, force_defaults: bool = False) -> bytes:
    return command(Cmd.GAME_STATE, state, force_defaults)


def stance(value: Stance) -> bytes:
    return command(Cmd.KINEMATIC_STANCE, Stance(value))


# movement

def motion(forward: int, strafe: int, turn: int, layout: Layout = Layout.MODE) -> bytes:
    """Walk. Positive = forward, right, clockwise. The app stays within
    APP_WALK_MAX for forward and strafe, and APP_TURN_MAX for turn."""
    f, s, t = _signed("forward", forward), _signed("strafe", strafe), _signed("turn", turn)
    if layout == Layout.LEGACY:
        return bytes([Cmd.TRANSFORM, s, f, t])
    return bytes([Cmd.TRANSFORM, TransformMode.WALKING, f, s, t])


def dead_reckon(forward: float = 0, strafe: float = 0, degrees: float = 0) -> bytes:
    """Walk a set distance and/or turn a set angle. Zeros cancel it.

    Distances are in centimetres, -127..127; degrees go out halved.
    """
    return bytes([Cmd.TRANSFORM, TransformMode.DEAD_RECKONING, _signed("forward", forward),
                  _signed("strafe", strafe), _signed("degrees / 2", int(degrees * 0.5))])


def lean(pitch: float = 0, roll: float = 0, yaw: float = 0) -> bytes:
    """Rotate the body over planted feet; each axis -1..1."""
    return bytes([Cmd.TRANSFORM, TransformMode.ROTATION, _unit("pitch", pitch, 45),
                  _unit("roll", roll, 45), _unit("yaw", yaw, 45)])


def shift(x: float = 0, y: float = 0, z: float = 0) -> bytes:
    """Slide the body over planted feet; each axis -1..1."""
    return bytes([Cmd.TRANSFORM, TransformMode.TRANSLATION,
                  *(_unit(n, v, 70) for n, v in (("x", x), ("y", y), ("z", z)))])


def centre_point(x: float = 0, y: float = 0, z: float = 0) -> bytes:
    """Move the centre of rotation; each axis -1..1."""
    return bytes([Cmd.TRANSFORM, TransformMode.CENTRE_POINT,
                  *(_unit(n, v, 70) for n, v in (("x", x), ("y", y), ("z", z)))])


def gait_param(param: GaitParam, value: int, gait_id: int = 0) -> bytes:
    """Set one gait parameter from a raw byte; see gait_byte() to convert."""
    return command(Cmd.GAIT_SET, gait_id, GaitParam(param), value)


def gait_all(gait: Gait) -> bytes:
    return bytes([Cmd.GAIT_SET_ALL]) + gait.to_bytes()


def body_height(height: int) -> bytes:
    """0..120, the app's range; its default gait uses 36."""
    return gait_param(GaitParam.BODY_HEIGHT, _byte("height", height, 0, 120))


def take_steps(count: int) -> bytes:
    return command(Cmd.TAKE_STEPS, count)


def twitch(direction: int, severity: int) -> bytes:
    return command(Cmd.TWITCH, direction, severity)


def react(x: float = 0, y: float = 0, z: float = 0, rotation: float = 0,
          decay_rate: int = 64, decay_threshold: int = 10) -> bytes:
    """Recoil as if struck. Axes -1..1; rate 0..128; threshold 1..100."""
    return bytes([Cmd.DIRECTIONAL_REACTION, _unit("z", z, 80), _unit("x", x, 80),
                  _unit("y", y, 80), _unit("rotation", rotation, 80),
                  _byte("decay_rate", decay_rate, 0, 128),
                  _byte("decay_threshold", decay_threshold, 1, 100)])


# animations

def _blend(seconds: float) -> int:
    return _byte("blend units", int(max(seconds, 0.05) * 50 + 1e-6))


def legacy_animation(animation_id: int, blend_in: float = 0.2, blend_out: float = 0.2) -> bytes:
    """Play a built-in animation once, on firmware 1.10. Blends are in seconds."""
    return command(Cmd.ANIMATION, animation_id, _blend(blend_in), _blend(blend_out))


def play_animation(animation_id: int, blend_in: float = 0.25, blend_out: float = 0.25,
                   layering: float = 0.0, transform: int = 0) -> bytes:
    """Play a built-in animation once. Blends are in seconds, layering is 0..1."""
    return command(Cmd.PLAY_ANIMATION, animation_id, _blend(blend_in), _blend(blend_out),
                   _byte("layering percent", int(layering * 100 + 1e-6), 0, 100),
                   AnimationTransform(transform))


def hold_animation(animation_id: int, pause_frame: int, timeout: float,
                   blend_in: float = 0.25, blend_out: float = 0.25,
                   modify: bool = False, transform: int = 0) -> bytes:
    """Play up to pause_frame and hold there for up to timeout seconds (25.5 max)."""
    return (command(Cmd.PLAY_ANIMATION_HOLD, animation_id, _blend(blend_in),
                    _blend(blend_out), modify, AnimationTransform(transform))
            + _word("pause_frame", pause_frame)
            + bytes([_byte("timeout / 0.1", int(timeout * 10 + 1e-6))]))


def loop_animation(animation_id: int, first_frame: int, last_frame: int,
                   blend_in: float = 0.25, blend_out: float = 0.25,
                   modify: bool = False, transform: int = 0) -> bytes:
    """Repeat part of an animation until animation_control(END)."""
    return (command(Cmd.PLAY_ANIMATION_LOOP, animation_id, _blend(blend_in),
                    _blend(blend_out), modify, AnimationTransform(transform))
            + _word("first_frame", first_frame) + _word("last_frame", last_frame))


def animation_control(action: AnimationControl) -> bytes:
    return command(Cmd.ANIMATION_CONTROLS, AnimationControl(action))


# joints

def joint_angles(front_left: Joints, front_right: Joints, back_left: Joints,
                 back_right: Joints) -> bytes:
    """Needs Stance.LEG_JOINT_ANGLES. Angles outside JOINT_LIMITS are refused."""
    out = bytearray([Cmd.SET_LEG_JOINT_ANGLES])
    for leg in (front_left, front_right, back_left, back_right):
        for joint in ("knee", "thigh", "hip"):
            out.append(_byte(joint, getattr(leg, joint), *JOINT_LIMITS[joint]))
    return bytes(out)


def compliance(front_left: int, front_right: int, back_left: int, back_right: int) -> bytes:
    """0 is normal, 255 fully limp. A standing robot with limp legs will drop."""
    return command(Cmd.SET_LEG_COMPLIANCE, front_left, front_right, back_left, back_right)


# head

def head_colour(red: int, green: int, blue: int) -> bytes:
    return bytes([Cmd.HEAD_COLOUR_SET, _byte("red", red), _byte("green", green),
                  _byte("blue", blue)])


def head_mode(mode: HeadMode) -> bytes:
    return command(Cmd.HEAD_MODE_SET, HeadMode(mode))


def head_flash(first: tuple[int, int, int], second: tuple[int, int, int],
               ratio: float = 0.5, period: float = 0.5) -> bytes:
    """Alternate two colours. ratio is 0..1; period in seconds, 1.02 at most."""
    return command(Cmd.HEAD_FLASHING_SET, *first, *second, int(ratio * 255),
                   _byte("period / 0.004", int(period / 0.004 + 1e-6)))


# infrared

def infrared_mode(mode: InfraredMode) -> bytes:
    return command(Cmd.INFRARED_MODE_SET, InfraredMode(mode))


def infrared_beacon(beacon_id: int, sides: InfraredSide = InfraredSide.ALL,
                    interval: int = 100) -> bytes:
    """interval is little-endian here, unlike every stream period."""
    return (command(Cmd.SETUP_INFRARED, _byte("beacon_id", beacon_id, 0, 3), sides)
            + _word("interval", interval)[::-1])


def infrared_message(message: int, sides: InfraredSide = InfraredSide.ALL,
                     interval: int = 10, repeats: int = 10,
                     return_to_listen: bool = True) -> bytes:
    return (command(Cmd.INFRARED_MESSAGE_CONFIG, message, sides)
            + _word("interval", interval)[::-1]
            + bytes([_byte("repeats", repeats), return_to_listen]))


def infrared_burst(message: int, sides: InfraredSide = InfraredSide.ALL,
                   return_to_listen: bool = True) -> bytes:
    return command(Cmd.INFRARED_SEND_BURST, message, sides, return_to_listen)


# streams

def setup_stream(stream: Stream, milliseconds: int) -> bytes:
    """Set a stream's period. The app turns a stream off with 0."""
    return bytes([Stream(stream)]) + _word("milliseconds", milliseconds)


def kill_streams() -> bytes:
    return command(Cmd.KILL_STREAMS)
