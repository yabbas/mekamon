"""Unit tests for MekaMon Hermes v2.3.0 protocol encoding, decoding, and framing."""

import struct
import unittest

from mekamon import (
    AddonInfo,
    AddonLocation,
    AnimationCommand,
    AnimationTransform,
    BatteryStatus,
    CompassReading,
    ControlPoint,
    FirmwareVersion,
    FrameParser,
    GameState,
    HardwareType,
    HeadColour,
    HeadMode,
    InfraredBeaconId,
    InfraredPacket,
    InfraredTransmitPattern,
    InitialDirection,
    IRMode,
    JointAngles,
    JointAnglesReading,
    KinematicStance,
    LegLocation,
    LegSerialInfo,
    LegStatistic,
    LegStatisticValue,
    LegVersionInfo,
    MotionRange,
    OdometryReading,
    PacketType,
    PartIdentifier,
    ProtocolError,
    ProvenanceType,
    RobotStatistic,
    RobotStatisticValue,
    TransformationMode,
    calculate_checksum,
    cobs_decode,
    cobs_encode,
    decode_frame,
    encode_frame,
    parse_response,
)
from mekamon import protocol as proto


class TestCobsAndChecksum(unittest.TestCase):
    def test_cobs_vectors(self):
        cases = [
            (b"\x10", b"\x02\x10"),
            (b"\x00", b"\x01\x01"),
            (b"\x2E\xFF\x00\x80", b"\x03\x2E\xFF\x02\x80"),
            (b"\x07\x01\x00", b"\x03\x07\x01\x01"),
            (b"\x00\x00", b"\x01\x01\x01"),
            (bytes(range(1, 255)), b"\xFF" + bytes(range(1, 255))),
            (bytes(range(1, 255)) + b"\x01", b"\xFF" + bytes(range(1, 255)) + b"\x02\x01"),
        ]
        for raw, expected in cases:
            self.assertEqual(cobs_encode(raw), expected)
            self.assertEqual(cobs_decode(expected), raw)

    def test_cobs_long_with_zeros(self):
        raw = b"\x00" + bytes(range(1, 255)) + b"\x00\x05\x00" + bytes([1] * 300)
        enc = cobs_encode(raw)
        self.assertNotIn(0, enc)
        self.assertEqual(cobs_decode(enc), raw)

    def test_cobs_decode_errors(self):
        with self.assertRaises(ProtocolError):
            cobs_decode(b"\x00\x01")
        with self.assertRaises(ProtocolError):
            cobs_decode(b"\x05\x01\x02")

    def test_checksum_range_and_edges(self):
        self.assertEqual(calculate_checksum(b""), 1)
        self.assertEqual(calculate_checksum(b"\xFE"), 255)
        self.assertEqual(calculate_checksum(b"\xFF"), 1)
        self.assertEqual(calculate_checksum(b"\xFF\x01"), 2)
        for s in range(0, 1000):
            ck = calculate_checksum(bytes([255] * (s // 255) + [s % 255]))
            self.assertTrue(1 <= ck <= 255)


class TestFraming(unittest.TestCase):
    def test_known_wire_frames(self):
        self.assertEqual(proto.build_connection_established(), bytes.fromhex("02 10 13 00"))
        self.assertEqual(proto.build_kill_streams(), bytes.fromhex("02 F7 FA 00"))
        self.assertEqual(
            proto.build_head_colour_set(255, 0, 128),
            bytes.fromhex("03 2E FF 02 80 B4 00"),
        )
        self.assertEqual(
            proto.build_game_state(GameState.PLAY, False),
            bytes.fromhex("03 07 01 01 0D 00"),
        )

    def test_frame_parser_split_and_concat(self):
        f1 = proto.build_connection_established()
        f2 = proto.build_head_colour_set(10, 0, 200)
        corrupt = bytearray(proto.build_kill_streams())
        corrupt[-2] ^= 0x01  # bad checksum
        stream = b"\x00\x00" + f1 + bytes(corrupt) + b"\x00" + f2

        # Feed byte-by-byte to simulate arbitrary BLE chunking
        parser = FrameParser()
        got = []
        for i in range(len(stream)):
            got.extend(parser.feed(stream[i : i + 1]))

        self.assertEqual(
            got,
            [
                (PacketType.CONNECTION_ESTABLISHED, b""),
                (PacketType.HEAD_COLOUR_SET, bytes([10, 0, 200])),
            ],
        )


class TestRequestEncoders(unittest.TestCase):
    def test_setup_streams_endianness(self):
        pkt, payload = decode_frame(proto.build_setup_battery(1000))
        self.assertEqual(pkt, PacketType.SETUP_BATTERY)
        self.assertEqual(payload, struct.pack(">H", 1000))

        pkt, payload = decode_frame(proto.build_setup_heartbeat(500))
        self.assertEqual(pkt, PacketType.SETUP_HEARTBEAT)
        self.assertEqual(payload, struct.pack(">H", 500))

        pkt, payload = decode_frame(proto.build_setup_compass(250))
        self.assertEqual(pkt, PacketType.SETUP_COMPASS)
        self.assertEqual(payload, struct.pack(">H", 250))

        pkt, payload = decode_frame(proto.build_setup_odometry(300))
        self.assertEqual(pkt, PacketType.SETUP_ODOMETRY)
        self.assertEqual(payload, struct.pack(">H", 300))

        # SetupInfrared interval is LITTLE-ENDIAN uint16!
        pkt, payload = decode_frame(
            proto.build_setup_infrared(InfraredBeaconId.BEACON_2, InfraredTransmitPattern.FRONT | InfraredTransmitPattern.LEFT, 0x1234)
        )
        self.assertEqual(pkt, PacketType.SETUP_INFRARED)
        self.assertEqual(payload, bytes([2, 9, 0x34, 0x12]))

    def test_head_commands(self):
        pkt, payload = decode_frame(proto.build_head_mode_set(HeadMode.RAINBOW))
        self.assertEqual((pkt, payload), (PacketType.HEAD_MODE_SET, bytes([3])))

        pkt, payload = decode_frame(proto.build_head_flashing_set((255, 0, 0), (0, 0, 255), 120, 15))
        self.assertEqual(pkt, PacketType.HEAD_FLASHING_SET)
        self.assertEqual(payload, bytes([255, 0, 0, 0, 0, 255, 120, 15]))

    def test_transform_modes_and_axis_order(self):
        # Walking: axisA=forward (diamond 80), axisB=strafe (diamond 80), axisC=turn (24)
        pkt, payload = decode_frame(proto.build_walk(forward=1.0, strafe=0.0, turn=-0.5))
        self.assertEqual(pkt, PacketType.TRANSFORM)
        mode, a, b, c = struct.unpack("Bbbb", payload)
        self.assertEqual((mode, a, b, c), (TransformationMode.WALKING, 80, 0, -12))

        # Diagonal walk saturates onto L1 diamond: |a| + |b| == 80
        _, payload = decode_frame(proto.build_walk(forward=1.0, strafe=1.0, turn=0.0))
        mode, a, b, c = struct.unpack("Bbbb", payload)
        self.assertEqual((mode, a, b, c), (TransformationMode.WALKING, 40, 40, 0))

        # Rotation scales by 70
        _, payload = decode_frame(proto.build_body_rotation(1.0, -1.0, 0.5))
        self.assertEqual(struct.unpack("Bbbb", payload), (TransformationMode.ROTATION, 70, -70, 35))

        # DeadReckoning clamps to [-127, 127]
        _, payload = decode_frame(proto.build_dead_reckoning(200, -200, 90))
        self.assertEqual(struct.unpack("Bbbb", payload), (TransformationMode.DEAD_RECKONING, 127, -127, 90))

    def test_linear_motion_cycles_zero_becomes_one(self):
        pkt, payload = decode_frame(
            proto.build_trigger_linear_motion(0, InitialDirection.BACKWARD, MotionRange.HALF, 88)
        )
        self.assertEqual((pkt, payload), (PacketType.TRIGGER_LINEAR_MOTION, bytes([1, 1, 1, 88])))

    def test_directional_reaction_clamping(self):
        pkt, payload = decode_frame(proto.build_directional_reaction(-100, 0, 100, 40, 200, 0))
        self.assertEqual(pkt, PacketType.DIRECTIONAL_REACTION)
        self.assertEqual(payload, bytes([0, 80, 160, 120, 128, 1]))

    def test_animations(self):
        pkt, payload = decode_frame(
            proto.build_play_animation(5, 10, 20, 100, AnimationTransform.MIRROR_LEFT_RIGHT)
        )
        self.assertEqual((pkt, payload), (PacketType.PLAY_ANIMATION, bytes([5, 10, 20, 100, 1])))

        pkt, payload = decode_frame(
            proto.build_play_animation_hold(5, 10, 20, 100, 0, 0x0123, 50)
        )
        self.assertEqual((pkt, payload), (PacketType.PLAY_ANIMATION_HOLD, bytes([5, 10, 20, 100, 0, 0x01, 0x23, 50])))

        pkt, payload = decode_frame(
            proto.build_play_animation_loop(5, 10, 20, 100, 0, 0x0102, 0x0304)
        )
        self.assertEqual(
            (pkt, payload),
            (PacketType.PLAY_ANIMATION_LOOP, bytes([5, 10, 20, 100, 0, 0x01, 0x02, 0x03, 0x04])),
        )

        pkt, payload = decode_frame(proto.build_animation_controls(AnimationCommand.END))
        self.assertEqual((pkt, payload), (PacketType.ANIMATION_CONTROLS, bytes([7])))

    def test_joint_angles_wire_order_knee_thigh_hip(self):
        fl = JointAngles(hip=10, knee=20, thigh=30)
        fr = JointAngles(hip=40, knee=50, thigh=60)
        bl = JointAngles(hip=70, knee=80, thigh=90)
        br = JointAngles(hip=100, knee=110, thigh=120)
        pkt, payload = decode_frame(proto.build_set_leg_joint_angles(fl, fr, bl, br))
        self.assertEqual(pkt, PacketType.SET_LEG_JOINT_ANGLES)
        self.assertEqual(
            payload,
            bytes([20, 30, 10, 50, 60, 40, 80, 90, 70, 110, 120, 100]),
        )

    def test_ir_message_config_little_endian(self):
        pkt, payload = decode_frame(
            proto.build_ir_message_config(0x42, InfraredTransmitPattern.ALL, 0x0201, 5, True)
        )
        self.assertEqual(pkt, PacketType.INFRARED_MESSAGE_CONFIG)
        self.assertEqual(payload, bytes([0x42, 15, 0x01, 0x02, 5, 1]))


class TestResponseDecoders(unittest.TestCase):
    def test_battery(self):
        resp = parse_response(PacketType.STREAM_BATTERY, struct.pack(">HH", 10250, 450))
        self.assertEqual(resp.parsed, BatteryStatus(voltage_mv=10250, current_ma=450))
        self.assertAlmostEqual(resp.parsed.voltage_v, 10.25)
        self.assertAlmostEqual(resp.parsed.percent, 50.0)

    def test_compass(self):
        resp = parse_response(PacketType.STREAM_COMPASS, bytes([90]))
        self.assertEqual(resp.parsed, CompassReading(degrees=180))

    def test_is_on_floor(self):
        self.assertIs(parse_response(PacketType.STREAM_IS_ON_FLOOR, bytes([1])).parsed, True)
        self.assertIs(parse_response(PacketType.STREAM_IS_ON_FLOOR, bytes([0])).parsed, False)

    def test_odometry_signed(self):
        payload = struct.pack(">hhhB", -120, 45, -90, 1)
        resp = parse_response(PacketType.STREAM_ODOMETRY, payload)
        self.assertEqual(
            resp.parsed,
            OdometryReading(forward_mm=-120, left_right_mm=45, heading_change_deg=-90, is_walking=True),
        )

    def test_joint_angles_stream(self):
        raw = bytes([20, 30, 10, 50, 60, 40, 80, 90, 70, 110, 120, 100])
        resp = parse_response(PacketType.STREAM_JOINT_ANGLES, raw)
        self.assertEqual(
            resp.parsed,
            JointAnglesReading(
                front_left=JointAngles(hip=10, knee=20, thigh=30),
                front_right=JointAngles(hip=40, knee=50, thigh=60),
                back_left=JointAngles(hip=70, knee=80, thigh=90),
                back_right=JointAngles(hip=100, knee=110, thigh=120),
            ),
        )

    def test_info_responses(self):
        self.assertEqual(
            parse_response(PacketType.ROBOT_FIRMWARE_VERSION_DATA_ACK, bytes([2, 14])).parsed,
            FirmwareVersion(2, 14),
        )
        self.assertEqual(parse_response(PacketType.BLUETOOTH_VERSION_DATA_ACK, bytes([7])).parsed, 7)
        self.assertEqual(
            parse_response(PacketType.HEAD_COLOUR_GET_DATA_ACK, bytes([10, 20, 30])).parsed,
            HeadColour(10, 20, 30),
        )
        self.assertEqual(
            parse_response(PacketType.ROBOT_SERIAL_NUMBER_DATA_ACK, struct.pack(">HBI", 1, 2, 0x01020304)).parsed,
            PartIdentifier(part_type=1, variant=2, serial=0x01020304),
        )
        self.assertEqual(
            parse_response(PacketType.LEG_VERSION_DATA_ACK, bytes([0, 1, 1, 5, 1, 0])).parsed,
            LegVersionInfo(LegLocation.FRONT_LEFT, True, FirmwareVersion(1, 5), FirmwareVersion(1, 0)),
        )
        self.assertEqual(
            parse_response(PacketType.LEG_SERIAL_NUMBER_DATA_ACK, struct.pack(">BBHBI", 1, 1, 2, 0, 999)).parsed,
            LegSerialInfo(LegLocation.FRONT_RIGHT, True, PartIdentifier(2, 0, 999)),
        )
        self.assertEqual(
            parse_response(PacketType.ADDON_GET_DATA_ACK, struct.pack(">BBBBI", 6, 3, 1, 2, 12345)).parsed,
            AddonInfo(AddonLocation.BACK, HardwareType.BASIC_SHIELD, 1, ProvenanceType.FACTORY, 12345),
        )
        self.assertEqual(
            parse_response(PacketType.ROBOT_STATISTIC_GET_DATA_ACK, struct.pack(">BII", 0, 3600, 1)).parsed,
            RobotStatisticValue(RobotStatistic.POWER_ON_SECONDS, 3600, 1),
        )
        self.assertEqual(
            parse_response(PacketType.LEG_STATISTIC_GET_DATA_ACK, struct.pack(">BBBII", 2, 1, 2, 1800, 7)).parsed,
            LegStatisticValue(LegLocation.BACK_LEFT, True, LegStatistic.POWER_ON_SECONDS, 1800, 7),
        )
        self.assertEqual(
            parse_response(PacketType.INFRARED_PACKET_RECEIVED, bytes([2, 1, 2, 3, 4, 5, 6, 7, 8])).parsed,
            InfraredPacket(2, (1, 2), (3, 4), (5, 6), (7, 8)),
        )


if __name__ == "__main__":
    unittest.main()
