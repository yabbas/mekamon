"""Run with: python -m unittest discover tests   (no robot needed)"""

import asyncio
import base64
import gzip
import json
import random
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mekamon import protocol as p
from mekamon import tricks
from mekamon import robot as robot_module
from mekamon.__main__ import build_parser
from mekamon.data import ANIMATIONS, GAITS, ROUGH_ANIMATIONS, animation_id
from mekamon import gui
from mekamon.gamepad import PadState, axis
from mekamon.gui import combine
from mekamon.legs import STEP, LegControl, with_leg
from mekamon.motions import STANDING, Motion, decode_motion, load_motions
from mekamon.robot import CommandRejected, MekaMon, NoReply, RobotError

APP_MOTIONS = (Path(__file__).resolve().parent.parent
               / "decompiled/obb/assets/data/guest/mekamotion.json")


class Framing(unittest.TestCase):
    def test_published_frames(self):
        # Byte strings published by the Hackaday project from sniffed traffic.
        for payload, wire in (([16], "02101300"), ([7, 1], "0307010c00"),
                              ([6, 0, 0, 0], "02060101010c00")):
            for modulus in (255, 256):
                self.assertEqual(p.encode_frame(bytes(payload), modulus).hex(), wire)

    def test_cobs_vectors(self):
        run = bytes(range(1, 255))
        for raw, encoded in ((b"", b"\x01"), (b"\0", b"\x01\x01"), (b"\0\0", b"\x01\x01\x01"),
                             (b"\x11\x22\0\x33", b"\x03\x11\x22\x02\x33"),
                             (run, b"\xff" + run),
                             (run + b"\xff", b"\xff" + run + b"\x02\xff")):
            self.assertEqual(p.cobs_encode(raw), encoded)
            self.assertEqual(p.cobs_decode(encoded), raw)

    def test_random_round_trip_through_split_notifications(self):
        rng = random.Random(1)
        payloads = [bytes([200]) + rng.randbytes(rng.randrange(0, 600)) for _ in range(300)]
        stream = b"".join(p.encode_frame(x) for x in payloads)
        reader, got = p.FrameReader(), []
        while stream:
            n = rng.randrange(1, 21)
            got += reader.feed(stream[:n])
            stream = stream[n:]
        self.assertEqual([m.payload for m in got], payloads)
        self.assertTrue(all(m.checksum_ok for m in got))

    def test_corruption_is_flagged(self):
        frame = bytearray(p.encode_frame(bytes([134, 50])))
        frame[2] ^= 1
        self.assertFalse(p.FrameReader().feed(bytes(frame))[0].checksum_ok)

    def test_checksum_variants_differ_only_for_large_sums(self):
        self.assertEqual(p.checksum(bytes([254]), 255), p.checksum(bytes([254]), 256))
        self.assertEqual((p.checksum(bytes([255]), 255), p.checksum(bytes([255]), 256)), (1, 0))


class Commands(unittest.TestCase):
    def test_layouts(self):
        self.assertEqual(p.motion(40, -1, 2), bytes([6, 3, 40, 255, 2]))
        self.assertEqual(p.motion(40, -1, 2, p.Layout.LEGACY), bytes([6, 255, 40, 2]))
        self.assertEqual(p.body_height(80), bytes([4, 0, 7, 80]))

    def test_bad_input_rejected(self):
        for call in (lambda: p.motion(128, 0, 0), lambda: p.body_height(121),
                     lambda: p.head_colour(0, 0, 256), lambda: p.encode_frame(b""),
                     lambda: p.react(x=2), lambda: p.setup_stream(p.Stream.BATTERY, 65536)):
            self.assertRaises(ValueError, call)

    def test_firmware_commands_refused_but_twitch_allowed(self):
        for command in [*range(18, 31), 32, 33, 240, 248, 254, 255]:
            self.assertRaises(ValueError, p.encode_frame, bytes([command]))
        p.encode_frame(p.twitch(1, 2))

    def test_payloads_match_the_app(self):
        # Expected bytes worked out by hand from the decompiled Encode methods.
        for payload, expected in (
            (p.game_state(), [7, 1, 0]),
            (p.stance(p.Stance.LEG_JOINT_ANGLES), [8, 5]),
            (p.play_animation(77), [220, 77, 12, 12, 0, 0]),
            (p.legacy_animation(18), [2, 18, 10, 10]),  # made a 1.10 robot bow
            (p.play_animation(1, 0, 1, 0.5, 2), [220, 1, 2, 50, 50, 2]),
            (p.hold_animation(3, 300, 2.5), [221, 3, 12, 12, 0, 0, 1, 44, 25]),
            (p.loop_animation(3, 1, 258), [222, 3, 12, 12, 0, 0, 0, 1, 1, 2]),
            (p.animation_control(p.AnimationControl.END), [229, 7]),
            (p.dead_reckon(50, -10, 90), [6, 4, 50, 246, 45]),
            (p.dead_reckon(), [6, 4, 0, 0, 0]),
            (p.lean(1, 0, -1), [6, 0, 45, 0, 211]),
            (p.shift(z=1), [6, 1, 0, 0, 70]),
            (p.react(x=1, y=0.5, z=-1, rotation=0, decay_rate=128, decay_threshold=1),
             [237, 176, 80, 40, 0, 128, 1]),
            (p.setup_stream(p.Stream.BATTERY, 10000), [10, 0x27, 0x10]),
            (p.infrared_beacon(2, p.InfraredSide.FRONT, 0x0102), [5, 2, 1, 2, 1]),
            (p.infrared_message(9), [251, 9, 15, 10, 0, 10, 1]),
            (p.infrared_burst(9, p.InfraredSide.LEFT, False), [252, 9, 8, 0]),
            (p.head_flash((1, 2, 3), (4, 5, 6), 1.0, 0.4),
             [234, 1, 2, 3, 4, 5, 6, 255, 100]),
            (p.compliance(1, 2, 3, 4), [61, 1, 2, 3, 4]),
            (p.joint_angles(p.Joints(101, 102, 103), *STANDING[1:]),
             [58, 102, 103, 101] + [180, 125, 150] * 3),
            (p.gait_all(GAITS["default"]), [13, 45, 110, 75, 55, 70, 90, 2, 36, 0, 0]),
        ):
            self.assertEqual(list(payload), expected)

    def test_unsafe_joints_refused(self):
        for bad in (p.Joints(0, 180, 125), p.Joints(150, 201, 125), p.Joints(150, 180, 49)):
            self.assertRaises(ValueError, p.joint_angles, bad, *STANDING[1:])

    def test_gait_round_trip(self):
        for gait in GAITS.values():
            data = gait.to_bytes()
            self.assertEqual(p.Gait.from_bytes(data).to_bytes(), data)

    def test_animation_names(self):
        self.assertEqual(animation_id("push UPS"), 15)
        self.assertEqual((animation_id("77"), animation_id(3)), (77, 3))
        self.assertRaises(ValueError, animation_id, "nope")
        self.assertEqual(list(ANIMATIONS), list(range(1, 75)))
        self.assertTrue(ROUGH_ANIMATIONS < set(ANIMATIONS))

    def test_keys_combine(self):
        self.assertEqual(combine({"w", "d", "q"}, 40), (40, 40, -12))
        self.assertEqual(combine({"w", "s"}, 40), (0, 0, 0))
        self.assertEqual(combine({"q", "left"}, 40), (0, 0, -12))


class Replies(unittest.TestCase):
    def test_decoding(self):
        for payload, expected in (
            ([129, 6], p.CommandError(6)),
            ([134, 0x2E, 0xE0, 1, 0], p.Battery(12000, 256)),
            ([138, 2, 18], p.Version(2, 18)),
            ([140, 90], p.Compass(180)),
            ([163, 1, 2, 3, 0, 0, 1, 0], p.Part(None, True, 258, 3, 256)),
            ([164, 1, 1, 0, 7, 2, 0, 0, 0, 9], p.Part(1, True, 7, 2, 9)),
            ([166, 2, 1, 3, 4, 5, 6],
             p.LegVersions(2, True, p.Version(3, 4), p.Version(5, 6))),
            ([173, 2, 0, 0, 1, 1, 0, 0, 0, 5], p.Statistic(None, True, 2, 257, 5)),
            ([175, 3, 1, 8, 0, 0, 0, 4, 0, 0, 0, 5], p.Statistic(3, True, 8, 4, 5)),
            ([192, 0, 0, 0, 0], p.LegsAccepted(True, True, True, True)),  # seen on 2.13
            ([192, 0, 0, 4, 0], p.LegsAccepted(True, True, False, True)),
            ([195] + [180, 125, 150] * 4, p.JointAngles(*STANDING)),
            ([198, 1, 2, 0, 0, 5, 0, 5, 0, 5],
             p.InfraredPacket(1, (2, 0), (0, 5), (0, 5), (0, 5))),
            ([199, 5, 1], p.Event("tap", 1)),
            ([219, 1], p.OnFloor(True)),
            ([228, 0xFF, 0xFF, 1, 0, 0, 90, 1], p.Odometry(-1, 256, 90, True)),
            ([145], None), ([134, 1], None), ([250], None),
        ):
            self.assertEqual(p.decode(bytes(payload)), expected)

    def test_gait_reply_from_a_real_robot(self):
        # Captured from a robot with firmware 1.10, which sends only 8 values.
        data = bytes.fromhex("2d645338475a0224")
        gait = p.decode(bytes([144]) + data)
        self.assertEqual(gait.to_bytes(), data + bytes(2))

    def test_battery_level(self):
        self.assertEqual([p.Battery(v, 0).level for v in (8000, 8500, 10250, 13000)],
                         [0, 0, 0.5, 1])

    def test_tables_agree(self):
        self.assertTrue(set(p.EXPECTED_REPLY.values()) <= set(p.RESPONSE_NAMES))
        self.assertEqual(set(p.Cmd) - {p.Cmd.TWITCH}, set(p.EXPECTED_REPLY))
        self.assertFalse(p.FIRMWARE_IDS & set(p.Cmd))


def pack_motion(frames):
    """Build the app's file format; None marks a frame without a key."""
    def leg(values):
        hip, knee, thigh = values or (0, 0, 0)
        return {"Hip": hip, "Knee": knee, "Thigh": thigh, "HasValue": values is not None}
    document = {"NumFrames": len(frames),
                "Frames": [{"Frame": i, "Legs": [leg(v)] * 4} for i, v in enumerate(frames)]}
    return base64.b64encode(bytes(4) + gzip.compress(json.dumps(document).encode())).decode()


class Motions(unittest.TestCase):
    def test_keyframes_are_interpolated_and_ends_held(self):
        motion = decode_motion("t", pack_motion([(150, 180, 120), None, (110, 160, 60), None]))
        self.assertEqual([f[0] for f in motion.frames],
                         [p.Joints(150, 180, 120), p.Joints(130, 170, 90),
                          p.Joints(110, 160, 60), p.Joints(110, 160, 60)])

    def test_unsafe_motion_refused(self):
        self.assertRaises(ValueError, decode_motion, "t", pack_motion([(0, 0, 0)]))

    @unittest.skipUnless(APP_MOTIONS.exists(), "the app has not been unpacked here")
    def test_every_bundled_motion_loads(self):
        motions = load_motions(APP_MOTIONS)
        self.assertEqual((len(motions), sum(len(m.frames) for m in motions)), (121, 9598))


class Controller(unittest.TestCase):
    def test_axis_has_a_dead_centre_and_full_range(self):
        self.assertEqual([axis(v) for v in (0, 8000, -8000, 32767, -32768)],
                         [0, 0, 0, 1, -1])
        self.assertTrue(0 < axis(8500) < 0.02)

    def test_vector_scales_to_the_speed_slider(self):
        self.assertEqual(PadState(1, -0.5, 1).vector(40, 12), (40, -20, 12))

    def setUp(self):
        self.app = app = gui.App.__new__(gui.App)  # without opening a window
        app.held, app.trick, app.pad, app.pad_blocked = set(), None, None, True
        app.robot = SimpleNamespace()
        app.speed = SimpleNamespace(get=lambda: 40)
        app.height = mock.Mock(get=lambda: 16)
        app._show_pad, app.do_trick, app.command = mock.Mock(), mock.Mock(), mock.Mock()
        app.gamepad = mock.Mock()

    def feed(self, *states):
        out = []
        for state in states:
            self.app.gamepad.read.return_value = state
            out.append(self.app._read_pad())
        return out

    def test_stick_must_be_centred_first_and_unplugging_stops(self):
        push = PadState(forward=1)
        self.assertEqual(self.feed(push, PadState(), push, None, push),
                         [(0, 0, 0), (0, 0, 0), (40, 0, 0), (0, 0, 0), (0, 0, 0)])

    def test_stop_button_overrides_a_held_stick(self):
        push, stop = PadState(forward=1), PadState(forward=1, buttons=frozenset("b"))
        self.assertEqual(self.feed(PadState(), push, stop, push, PadState(), push),
                         [(0, 0, 0), (40, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (40, 0, 0)])
        self.app.command.assert_called_once()

    def test_buttons_act_once_per_press(self):
        held = PadState(buttons=frozenset(["a", "down"]))
        self.feed(PadState(), held, held)
        self.app.do_trick.assert_called_once_with("greet")
        self.app.height.set.assert_called_once_with(15)  # limited, not 13


class FakeClient:
    """Acknowledges every command the way the app expects, unless told otherwise."""

    ANSWERS = {134: [134, 0x2E, 0xE0, 0, 9], 138: [138, 2, 18],
               195: [195] + [180, 125, 150] * 4, 219: [219, 1]}

    def __init__(self, device, disconnected_callback=None):
        self.is_connected = False
        self.dropped = disconnected_callback
        self.override = {}  # command ID -> list of replies, or a function making one
        self.sent = []
        self.reader = p.FrameReader()
        self.services = SimpleNamespace(get_characteristic=lambda _u: SimpleNamespace(
            properties=["write-without-response"]))

    async def connect(self):
        self.is_connected = True

    async def disconnect(self):
        self.is_connected = False

    async def start_notify(self, _uuid, callback):
        self.callback = callback

    async def write_gatt_char(self, _char, data, response):
        assert len(data) <= 20 and response is False
        for message in self.reader.feed(data):
            self.sent.append(message.payload)
            for reply in self.replies(message.payload):
                self.callback(None, bytearray(p.encode_frame(bytes(reply))))

    def replies(self, payload):
        command = payload[0]
        if command in self.override:
            answer = self.override[command]
            return answer(payload) if callable(answer) else answer
        out = []
        if command in p.EXPECTED_REPLY:
            expected = p.EXPECTED_REPLY[command]
            out.append(self.ANSWERS.get(expected, [expected]))
        for stream, reply in p.STREAM_REPLY.items():
            if command == stream and any(payload[1:]) and reply in self.ANSWERS:
                out.append(self.ANSWERS[reply])
        return out


class Robot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patch = mock.patch.object(robot_module, "BleakClient", FakeClient)
        patch.start()
        self.addCleanup(patch.stop)

    async def test_handshake_move_and_stop(self):
        async with MekaMon("x") as robot:
            sent = robot._client.sent
            self.assertEqual(sent, [bytes([16]), bytes([11]), bytes([7, 1, 0]),
                                    bytes([6, 3, 0, 0, 0])])
            sent.clear()
            await robot.move(forward=40, seconds=0.5)
            moving = [s for s in sent if s == bytes([6, 3, 40, 0, 0])]
            self.assertGreaterEqual(len(moving), 3)
            self.assertEqual(sent[-1], bytes([6, 3, 0, 0, 0]))
        self.assertFalse(robot.connected)

    async def test_deadman_stops_unrefreshed_drive(self):
        async with MekaMon("x") as robot:
            robot.DEADMAN = 0.3
            robot.drive(turn=30)
            await asyncio.sleep(0.8)
            self.assertIn(bytes([6, 3, 0, 0, 30]), robot._client.sent)
            self.assertEqual(robot._client.sent[-1], bytes([6, 3, 0, 0, 0]))

    async def test_lost_link_raises(self):
        async with MekaMon("x") as robot:
            robot._client.is_connected = False
            with self.assertRaises(ConnectionError):
                await robot.move(forward=40)

    async def test_notifications_reach_callback(self):
        got = []
        async with MekaMon("x", on_message=got.append) as robot:
            robot._client.callback(None, bytearray(p.encode_frame(bytes([145]))))
        self.assertEqual(got[0].name, "ConnectionEstablishedAck")

    async def test_request_resends_then_gives_up(self):
        async with MekaMon("x") as robot:
            client, robot.REPLY_TIMEOUT = robot._client, 0.05
            script = iter([[], [[128]], [[138, 2, 18]]])  # silence, bad checksum, answer
            client.override[11] = lambda _payload: next(script)
            client.sent.clear()
            self.assertEqual(str(await robot.firmware_version()), "2.18")
            self.assertEqual(client.sent, [bytes([11])] * 3)
            client.override[11] = []
            with self.assertRaises(NoReply):
                await robot.firmware_version()

    async def test_rejection_is_matched_to_its_command(self):
        async with MekaMon("x") as robot:
            robot._client.override[11] = [[129, 6], [138, 2, 18]]
            self.assertEqual((await robot.firmware_version()).major, 2)
            robot._client.override[11] = [[129, 11]]
            with self.assertRaises(CommandRejected):
                await robot.firmware_version()

    async def test_reply_about_another_leg_is_ignored(self):
        async with MekaMon("x") as robot:
            robot._client.override[35] = [[164, leg, 1, 0, 0, 0, 0, 0, 0, leg] for leg in (0, 2)]
            self.assertEqual((await robot.query(p.Cmd.LEG_SERIAL, p.Leg.BACK_LEFT)).serial, 2)

    async def test_silent_robot_still_connects(self):
        with (mock.patch.object(MekaMon, "REPLY_TIMEOUT", 0.02),
              mock.patch.object(FakeClient, "replies", lambda *_: []),
              self.assertLogs("mekamon", "WARNING")):
            async with MekaMon("x") as robot:
                self.assertTrue(robot.connected)

    async def test_legacy_layout(self):
        async with MekaMon("x", layout=p.Layout.LEGACY) as robot:
            self.assertEqual(robot._client.sent[1:], [bytes([7, 1]), bytes([6, 0, 0, 0])])
            for call in (robot.travel(10), robot.lean(1), robot.shift(1)):
                with self.assertRaises(RobotError):
                    await call

    async def test_animation_follows_the_firmware(self):
        for layout, sent in ((p.Layout.LEGACY, [2, 18, 10, 10]),
                             (p.Layout.MODE, [220, 18, 12, 12, 0, 0])):
            async with MekaMon("x", layout=layout) as robot:
                await robot.animation("bow")
                self.assertEqual(robot._client.sent[-1], bytes(sent))

    async def test_rough_animation_needs_permission(self):
        args = build_parser().parse_args(["animate", "full flip over", "--address", "x"])
        with mock.patch.object(MekaMon, "connect") as connect, \
                self.assertRaises(SystemExit) as stop:
            await args.run(args)
        self.assertIn("--rough", str(stop.exception.code))
        connect.assert_not_called()

    async def test_animate_command_reports_rejection(self):
        args = build_parser().parse_args(["animate", "bow", "--address", "x", "--quiet"])
        with mock.patch.object(FakeClient, "replies",
                               lambda _s, payload: [[129, 220]] if payload[0] == 220 else []), \
                mock.patch.object(MekaMon, "REPLY_TIMEOUT", 0.02), \
                self.assertLogs("mekamon", "WARNING"), self.assertRaises(SystemExit) as stop:
            await args.run(args)
        self.assertIn("rejected", str(stop.exception.code))

    async def test_tricks_restore_height_and_stay_gentle(self):
        gait = [[144, 45, 100, 83, 56, 71, 90, 2, 40]]
        for name in ("greet", "dance", "pushups"):
            with self.subTest(name), mock.patch.object(tricks, "BEAT", 0.01):
                async with MekaMon("x", layout=p.Layout.LEGACY) as robot:
                    robot._client.override[14] = gait
                    robot._client.sent.clear()
                    await tricks.perform(robot, name)
                    sent = list(robot._client.sent)
                heights = [s[3] for s in sent if s[0] == 4]
                self.assertEqual((min(heights), max(heights), heights[-1]), (15, 40, 40))
                for s in sent:
                    if s[0] == 6:
                        _, strafe, forward, turn = s
                        self.assertIn(strafe, (0, 40, 256 - 40))
                        self.assertEqual(forward, 0)
                        self.assertIn(turn, (0, 20, 256 - 20))

    async def test_cancelled_trick_stops_and_restores_height(self):
        async with MekaMon("x") as robot:
            robot._client.override[14] = [[144, 45, 100, 83, 56, 71, 90, 2, 36]]
            task = asyncio.create_task(tricks.perform(robot, "pushups"))
            await asyncio.sleep(0.5)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.assertEqual(robot._client.sent[-1], p.body_height(36))

    async def test_gyrate_always_returns_to_normal_walking(self):
        for name, beat, cancel in (("finished", 0.01, False), ("stopped", 10, True)):
            with self.subTest(name), mock.patch.object(tricks, "BEAT", beat):
                async with MekaMon("x", layout=p.Layout.LEGACY) as robot:
                    robot._client.override[14] = [[144, 45, 100, 83, 56, 71, 90, 2, 40]]
                    robot._client.sent.clear()
                    task = asyncio.create_task(tricks.perform(robot, "gyrate"))
                    if cancel:
                        while bytes([8, 0]) not in robot._client.sent:
                            await asyncio.sleep(0.01)
                        task.cancel()
                    await asyncio.wait([task], timeout=2)
                    self.assertEqual((task.done(), task.cancelled()), (True, cancel))
                    sent = list(robot._client.sent)
                self.assertEqual([s for s in sent if s[0] == 8], [bytes([8, 0]), bytes([8, 3])])
                self.assertFalse([s for s in sent if s[0] == 6 and any(s[1:])])

    async def test_gyrate_refused_still_restores_walking(self):
        async with MekaMon("x", layout=p.Layout.LEGACY) as robot:
            robot._client.override[14] = [[144, 45, 100, 83, 56, 71, 90, 2, 40]]
            robot._client.override[8] = lambda s: [[129, 8]] if s[1] == 0 else [[132]]
            with self.assertRaises(CommandRejected):
                await tricks.perform(robot, "gyrate")
            self.assertIn(bytes([8, 3]), robot._client.sent)

    async def test_layout_follows_the_firmware(self):
        for version, layout, stop in (((1, 10), p.Layout.LEGACY, [6, 0, 0, 0]),
                                      ((1, 2), p.Layout.LEGACY, [6, 0, 0, 0]),
                                      ((2, 13), p.Layout.LEGACY, [6, 0, 0, 0]),
                                      ((2, 15), p.Layout.LEGACY, [6, 0, 0, 0]),
                                      ((2, 17), p.Layout.MODE, [6, 3, 0, 0, 0]),
                                      ((2, 18), p.Layout.MODE, [6, 3, 0, 0, 0])):
            with self.subTest(version), \
                    mock.patch.dict(FakeClient.ANSWERS, {138: [138, *version]}):
                async with MekaMon("x") as robot:
                    self.assertEqual(robot.layout, layout)
                    # 2.13-2.15 walk the old way but have the newer animation command.
                    self.assertEqual(robot.animation_payload(18)[0], 2 if version[0] < 2 else 220)
                self.assertEqual(list(robot._client.sent[-1]), stop)

    async def test_stream_is_switched_off_again(self):
        async with MekaMon("x") as robot:
            robot._client.sent.clear()
            self.assertEqual((await robot.battery()).level, 1)
            self.assertEqual(robot._client.sent, [bytes([10, 3, 232]), bytes([10, 0, 0])])

    async def test_stream_ends_when_link_drops(self):
        async with MekaMon("x") as robot:
            async with robot.stream(p.Stream.COMPASS) as readings:
                robot._client.is_connected = False
                robot._client.dropped(robot._client)
                with self.assertRaises(ConnectionError):
                    await readings.__anext__()

    async def test_travel_waits_for_start_then_stop(self):
        walk = [[6]] + [[228, 0, n, 0, 0, 0, 0, w] for n, w in ((0, 0), (5, 1), (99, 0))]
        async with MekaMon("x") as robot:
            robot._client.override[6] = walk
            robot._client.sent.clear()
            self.assertEqual((await robot.travel(forward=10)).forward_mm, 99)
            self.assertEqual(robot._client.sent, [
                bytes([225]), bytes([227, 0, 100]), bytes([6, 4, 10, 0, 0]),
                bytes([6, 4, 0, 0, 0]), bytes([227, 0, 0])])

    async def test_travel_timeout_cancels_the_walk(self):
        async with MekaMon("x") as robot:
            robot._client.sent.clear()
            with self.assertRaises(NoReply):
                await robot.travel(forward=10, timeout=0.05)
            self.assertIn(bytes([6, 4, 0, 0, 0]), robot._client.sent)

    async def test_play_motion_restores_stance(self):
        end = (p.Joints(110, 160, 60),) * 4
        async with MekaMon("x") as robot:
            robot._client.sent.clear()
            await robot.play_motion(Motion("t", (STANDING,) * 10 + (end,)))
            sent = robot._client.sent
            joints = [s for s in sent if s[0] == 58]
            self.assertEqual(joints[-1], p.joint_angles(*end))
            self.assertLess(sent.index(bytes([8, 5])), sent.index(joints[0]))
            self.assertEqual(sent[-1], bytes([8, 3]))

    async def test_one_leg_eases_out_and_back(self):
        raised = p.Joints(hip=110, knee=112, thigh=148)
        async with MekaMon("x") as robot:
            legs = LegControl(robot)
            task = asyncio.create_task(legs.run())
            while not legs.ready:
                await asyncio.sleep(0.01)
            robot._client.sent.clear()
            legs.target = with_leg(legs.target, p.Leg.BACK_LEFT, raised)
            while legs.pose != legs.target:
                await asyncio.sleep(0.01)
            self.assertEqual(legs.pose[2], raised)
            await legs.finish()
            await task
            sent = list(robot._client.sent)
        frames = [s[1:] for s in sent if s[0] == 58]
        for before, after in zip(frames, frames[1:]):
            self.assertLessEqual(max(abs(a - b) for a, b in zip(before, after)), STEP)
        still = [180, 125, 150]
        self.assertTrue(all(list(f[:6]) == still * 2 and list(f[9:]) == still for f in frames))
        self.assertEqual(list(frames[-1]), still * 4)
        self.assertEqual(sent[-1], bytes([8, 3]))

    async def test_leg_hold_freezes_midway(self):
        async with MekaMon("x") as robot:
            legs = LegControl(robot)
            task = asyncio.create_task(legs.run())
            while not legs.ready:
                await asyncio.sleep(0.01)
            legs.target = with_leg(legs.target, 0, p.Joints(150, 101, 125))
            await asyncio.sleep(0.2)
            legs.hold()
            held = legs.pose
            await asyncio.sleep(0.1)
            self.assertEqual(legs.pose, held)
            self.assertTrue(101 < held[0].knee < 180)
            await legs.finish()
            await task

    async def test_leg_control_refused_by_a_silent_robot(self):
        async with MekaMon("x", layout=p.Layout.LEGACY) as robot:
            robot._client.override[8] = []
            robot.REPLY_TIMEOUT = 0.02
            legs = LegControl(robot)
            with self.assertRaisesRegex(NoReply, r"\[8, 5\]"):
                await legs.run()
            self.assertEqual(robot._client.sent[-1], bytes([8, 3]))
            self.assertTrue(legs.finished)
            self.assertFalse([s for s in robot._client.sent if s[0] == 58])
            await asyncio.wait_for(legs.finish(), 1)

    async def test_walking_settings_are_sent_and_read_back(self):
        # A 1.10 robot's own reply; the fake keeps every setting but step height.
        gait = list(bytes.fromhex("2d645338475a0224"))

        def store(payload):
            if payload[2] == p.GaitParam.STEP_HEIGHT:
                return [[129, 4]]
            gait[payload[2]] = payload[3]
            return [[130]]
        async with MekaMon("x", layout=p.Layout.LEGACY) as robot:
            robot._client.override.update({4: store, 14: lambda _p: [[144, *gait]]})
            robot._client.sent.clear()
            wanted = {p.GaitParam.STANCE_DISTANCE: 120, p.GaitParam.STEP_HEIGHT: 60}
            after = gui.walk_settings(await gui.change_walk(robot, wanted))
            self.assertEqual([list(s) for s in robot._client.sent],
                             [[4, 0, 1, 120], [4, 0, 5, 60], [14]])
        self.assertEqual(list(after.values()), [45, 120, 83, 56, 71, 90, 2])

    async def test_calibration(self):
        async with MekaMon("x") as robot:
            robot._client.override[56] = [[189], [190, 0], [190, 1]]
            robot._client.sent.clear()
            await robot.calibrate_imu()
            self.assertEqual([s[0] for s in robot._client.sent if s[0] != 6],
                             [218, 218, 48, 56, 49])


if __name__ == "__main__":
    unittest.main()
