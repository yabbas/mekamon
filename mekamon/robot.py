"""Bluetooth LE connection to a MekaMon, built on bleak."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress
from typing import AsyncIterator, Callable

from bleak import BleakClient, BleakScanner

from . import protocol as p
from .data import animation_id
from .motions import FPS, STANDING, Motion, Pose, blend

log = logging.getLogger("mekamon")


class RobotError(Exception):
    """Base class for problems reported while talking to the robot."""


class NoReply(RobotError):
    """The robot never answered a request."""


class CommandRejected(RobotError):
    """The robot answered a request with CommandError."""


async def scan(timeout: float = 8.0) -> list[tuple[object, str, int, bool]]:
    """Return (device, name, rssi, likely_mekamon), likeliest and nearest first."""
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    results = []
    for device, adv in found.values():
        name = adv.local_name or device.name or ""
        # Plenty of other gadgets offer the same UART service, so a service
        # match alone is a weaker hint than the name.
        uart = p.NUS_SERVICE in [u.lower() for u in adv.service_uuids]
        likely = "meka" in name.lower() or uart
        results.append((device, name, adv.rssi, likely))
    results.sort(key=lambda r: ("meka" not in r[1].lower(), not r[3], -r[2]))
    return results


# Request byte -> reply byte that must repeat it, so a late reply about one leg
# is not taken for the answer about another.
_ECHOES = {p.Cmd.ADDON_GET: ((1, 1),), p.Cmd.LEG_SERIAL: ((1, 1),),
           p.Cmd.ADDON_SERIAL: ((1, 1),), p.Cmd.LEG_VERSION: ((1, 1),),
           p.Cmd.ROBOT_STATISTIC_GET: ((1, 1),),
           p.Cmd.LEG_STATISTIC_GET: ((1, 1), (2, 3))}


class MekaMon:
    """async with MekaMon(address) as robot: await robot.move(forward=40, seconds=2)"""

    STREAM_PERIOD = 0.1   # seconds between motion frames while moving
    DEADMAN = 1.0         # drive() expires after this unless refreshed
    REPLY_TIMEOUT = 0.5   # the app resends after this long
    TRIES = 3

    def __init__(self, device, layout: p.Layout | None = None, modulus: int = 255,
                 on_message: Callable[[p.Message], None] | None = None,
                 on_send: Callable[[bytes, bytes], None] | None = None) -> None:
        self.layout = layout  # None: chosen from the firmware version on connecting
        # Newer animation and head commands; replaced once the firmware version is known.
        self.v2_commands = layout != p.Layout.LEGACY
        self.modulus = modulus
        self.on_message = on_message
        self.on_send = on_send
        self._client = BleakClient(device, disconnected_callback=self._dropped)
        self._reader = p.FrameReader()
        self._lock = asyncio.Lock()
        self._request_lock = asyncio.Lock()
        self._pending: tuple[bytes, asyncio.Future] | None = None
        self._listeners: list[tuple[int, asyncio.Queue]] = []
        self._vector = (0, 0, 0)
        self._expires = 0.0
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def __aenter__(self) -> "MekaMon":
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.disconnect()

    @property
    def connected(self) -> bool:
        return self._client.is_connected

    async def connect(self) -> None:
        await self._client.connect()
        try:
            write = self._client.services.get_characteristic(p.NUS_WRITE)
            if write is None:
                raise RuntimeError("connected, but this device has no UART service; "
                                   "it is probably not a MekaMon")
            self._write_char = write
            self._response = "write-without-response" not in write.properties
            await self._client.start_notify(p.NUS_NOTIFY, self._notified)
            await self._greet(p.connection_established())
            if self.layout is None:
                reply = await self._greet(p.command(p.Cmd.FIRMWARE_VERSION))
                if reply and reply.data:
                    self.layout = p.layout_for(reply.data)
                    self.v2_commands = p.has_v2_commands(reply.data)
                else:
                    self.layout = p.Layout.MODE
                    log.warning("firmware version unknown; assuming the mode layout")
            legacy = self.layout == p.Layout.LEGACY
            await self._greet(p.game_state()[:2] if legacy else p.game_state())
            await self._send_motion((0, 0, 0))
            self._task = asyncio.create_task(self._stream())
        except BaseException:
            await self._client.disconnect()
            raise

    async def _greet(self, payload: bytes) -> p.Message | None:
        try:
            return await self.request(payload)
        except RobotError as error:
            # Carry on: firmware may not answer as the app expects.
            log.warning("during connect: %s", error)
            return None

    async def disconnect(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        try:
            if self.connected:
                await self.stop()
        finally:
            await self._client.disconnect()

    # --- raw access ---

    async def send(self, payload: bytes) -> None:
        """Send any payload (command ID followed by its bytes) without waiting."""
        frame = p.encode_frame(payload, self.modulus)
        async with self._lock:
            for i in range(0, len(frame), 20):  # 20 bytes fits the minimum BLE MTU
                await self._client.write_gatt_char(self._write_char, frame[i:i + 20],
                                                   response=self._response)
        if self.on_send:
            self.on_send(payload, frame)

    async def request(self, payload: bytes) -> p.Message:
        """Send a payload and wait for its reply, resending as the app does.

        A resend can repeat an action such as take_steps if only the reply was lost.
        """
        if payload[0] not in p.EXPECTED_REPLY:
            raise ValueError(f"command {payload[0]} has no known reply; use send()")
        async with self._request_lock:
            for _ in range(self.TRIES):
                if not self.connected:
                    raise ConnectionError("the robot disconnected")
                future = asyncio.get_running_loop().create_future()
                self._pending = (payload, future)
                try:
                    await self.send(payload)
                    reply = await asyncio.wait_for(future, self.REPLY_TIMEOUT)
                except asyncio.TimeoutError:
                    continue
                finally:
                    self._pending = None
                if reply.id == p.CHECKSUM_ERROR:
                    continue
                if reply.id == p.COMMAND_ERROR:
                    raise CommandRejected(f"the robot rejected {list(payload)}")
                return reply
        raise NoReply(f"no usable reply to {list(payload)} after {self.TRIES} tries")

    async def query(self, cmd: p.Cmd, *args: int):
        """request() a command made of plain bytes and return the decoded reply."""
        return (await self.request(p.command(cmd, *args))).data

    def _notified(self, _char, data: bytearray) -> None:
        for message in self._reader.feed(bytes(data)):
            if message.checksum_ok:
                self._dispatch(message)
            if self.on_message:
                self.on_message(message)

    def _dispatch(self, message: p.Message) -> None:
        if self._pending:
            payload, future = self._pending
            if not future.done() and self._answers(payload, message):
                future.set_result(message)
        for reply_id, queue in self._listeners:
            if reply_id == message.id:
                if queue.full():
                    queue.get_nowait()  # a slow reader loses the oldest reading
                queue.put_nowait(message.data)

    @staticmethod
    def _answers(payload: bytes, message: p.Message) -> bool:
        reply = message.payload
        if message.id == p.CHECKSUM_ERROR:
            return True
        if message.id == p.COMMAND_ERROR:
            return len(reply) > 1 and reply[1] == payload[0]
        return (message.id == p.EXPECTED_REPLY[payload[0]]
                and all(len(reply) > theirs and reply[theirs] == payload[ours]
                        for ours, theirs in _ECHOES.get(payload[0], ())))

    def _dropped(self, _client) -> None:
        if self._pending and not self._pending[1].done():
            self._pending[1].set_exception(ConnectionError("the robot disconnected"))
        for _, queue in self._listeners:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(ConnectionError("the robot disconnected"))

    # --- streams ---

    @asynccontextmanager
    async def listen(self, reply_id: int) -> AsyncIterator[AsyncIterator]:
        """Iterate over decoded messages with one ID, e.g. 199 for taps and knocks."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        entry = (reply_id, queue)
        self._listeners.append(entry)

        async def readings():
            while True:
                item = await queue.get()
                if isinstance(item, Exception):
                    raise item
                yield item
        try:
            yield readings()
        finally:
            self._listeners = [e for e in self._listeners if e is not entry]

    @asynccontextmanager
    async def stream(self, kind: p.Stream, period: float = 0.1) -> AsyncIterator[AsyncIterator]:
        """async with robot.stream(Stream.COMPASS) as r: async for reading in r: ...

        The stream is switched off again on leaving the block.
        """
        async with self.listen(p.STREAM_REPLY[kind]) as readings:
            try:
                await self.request(p.setup_stream(kind, round(period * 1000)))
                yield readings
            finally:
                if self.connected:
                    with suppress(RobotError, ConnectionError):
                        await self.request(p.setup_stream(kind, 0))

    async def read(self, kind: p.Stream, timeout: float = 3.0, period: float = 0.1):
        """Take one reading from a stream."""
        async with self.stream(kind, period) as readings:
            try:
                return await asyncio.wait_for(readings.__anext__(), timeout)
            except asyncio.TimeoutError:
                raise NoReply(f"no {kind.name} reading within {timeout} s") from None

    # --- information ---

    async def battery(self) -> p.Battery:
        return await self.read(p.Stream.BATTERY, timeout=5.0, period=1.0)

    async def firmware_version(self) -> p.Version:
        return await self.query(p.Cmd.FIRMWARE_VERSION)

    async def serial_number(self) -> p.Part:
        return await self.query(p.Cmd.ROBOT_SERIAL)

    async def get_gait(self) -> p.Gait:
        return await self.query(p.Cmd.GAIT_GET_ALL)

    # --- movement ---

    def drive(self, forward: int = 0, strafe: int = 0, turn: int = 0) -> None:
        """Start moving, -127..127 per axis. Call again within DEADMAN to keep going.

        The app never exceeds 80 for forward and strafe, or 24 for turn.
        """
        p.motion(forward, strafe, turn)  # validates the ranges
        self._vector = (forward, strafe, turn)
        self._expires = time.monotonic() + self.DEADMAN
        self._wake.set()

    async def move(self, forward: int = 0, strafe: int = 0, turn: int = 0,
                   seconds: float = 1.0) -> None:
        """Move for a fixed time, then stop."""
        end = time.monotonic() + seconds
        try:
            while (left := end - time.monotonic()) > 0:
                self._check_stream()
                self.drive(forward, strafe, turn)
                await asyncio.sleep(min(left, self.DEADMAN / 4))
        finally:
            await self.stop()

    async def stop(self) -> None:
        self._vector = (0, 0, 0)
        for _ in range(3):  # repeated, because writes may be unacknowledged
            await self._send_motion((0, 0, 0))
            await asyncio.sleep(0.03)

    async def travel(self, forward: float = 0, strafe: float = 0, degrees: float = 0,
                     timeout: float = 30.0) -> p.Odometry:
        """Walk a distance and/or turn an angle, then return the odometry.

        Distances are -127..127 centimetres, and the robot aims to within about 4 cm
        and 5 degrees. Done when the robot reports it started, then stopped.
        """
        self._needs_modes()
        command = p.dead_reckon(forward, strafe, degrees)
        await self.request(p.command(p.Cmd.CLEAR_ODOMETRY))

        async def finish(readings) -> p.Odometry:
            started = False
            async for reading in readings:
                if started and not reading.walking:
                    return reading
                started = started or reading.walking

        async with self.stream(p.Stream.ODOMETRY) as readings:
            try:
                await self.request(command)
                return await asyncio.wait_for(finish(readings), timeout)
            except asyncio.TimeoutError:
                raise NoReply(f"the walk did not finish within {timeout} s") from None
            finally:
                if self.connected:
                    await self.send(p.dead_reckon())

    async def gait(self, gait: p.Gait) -> None:
        """Set the walking style; see mekamon.GAITS for the app's presets."""
        await self.send(p.gait_all(gait))

    async def height(self, value: int) -> None:
        await self.send(p.body_height(value))

    async def lean(self, pitch: float = 0, roll: float = 0, yaw: float = 0) -> None:
        self._needs_modes()
        await self.send(p.lean(pitch, roll, yaw))

    async def shift(self, x: float = 0, y: float = 0, z: float = 0) -> None:
        self._needs_modes()
        await self.send(p.shift(x, y, z))

    def _needs_modes(self) -> None:
        if self.layout == p.Layout.LEGACY:
            raise RobotError("the legacy motion layout has no mode byte, so the robot "
                             "would read this as walking")

    def _check_stream(self) -> None:
        if self._task and self._task.done() and not self._task.cancelled():
            self._task.result()  # re-raises whatever ended it
        if not self.connected:
            raise ConnectionError("the robot disconnected")

    async def _send_motion(self, vector: tuple[int, int, int]) -> None:
        await self.send(p.motion(*vector, layout=self.layout))

    async def _stream(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            while any(self._vector) and time.monotonic() < self._expires:
                await self._send_motion(self._vector)
                await asyncio.sleep(self.STREAM_PERIOD)
            await self.stop()

    # --- head and animations ---

    async def colour(self, red: int, green: int, blue: int) -> None:
        await self.send(p.head_colour(red, green, blue))

    async def flash(self, first: tuple[int, int, int], second: tuple[int, int, int],
                    ratio: float = 0.5, period: float = 0.5) -> None:
        await self.send(p.head_flash(first, second, ratio, period))

    async def animation(self, which: int | str) -> None:
        """Play a built-in animation by ID or name, e.g. animation("push ups").

        Those in mekamon.data.ROUGH_ANIMATIONS are falls, flips and jumps.
        """
        await self.send(self.animation_payload(animation_id(which)))

    def animation_payload(self, number: int) -> bytes:
        """The command this robot's firmware understands."""
        return p.play_animation(number) if self.v2_commands else p.legacy_animation(number)

    async def end_animation(self) -> None:
        await self.send(p.animation_control(p.AnimationControl.END))

    # --- joints ---

    @asynccontextmanager
    async def joint_control(self) -> AsyncIterator[None]:
        """Within this block set_joints() works; afterwards normal stance returns."""
        await self.stop()
        try:
            await self.request(p.stance(p.Stance.LEG_JOINT_ANGLES))
        except RobotError:
            # Only the reply may have been lost, so ask for normal stance all the same.
            with suppress(RobotError, ConnectionError):
                await self.request(p.stance(p.Stance.KINEMATIC))
            raise
        try:
            yield
        finally:
            if self.connected:
                await self.request(p.stance(p.Stance.KINEMATIC))

    async def set_joints(self, pose: Pose) -> None:
        """Move all joints at once. The robot is not told how fast to go, so step
        gradually between distant poses; glide() does that."""
        await self.send(p.joint_angles(*pose))

    async def glide(self, start: Pose, end: Pose, seconds: float = 0.5) -> None:
        steps = max(1, round(seconds * FPS))
        await self._play([blend(start, end, i / steps) for i in range(1, steps + 1)])

    async def play_motion(self, motion: Motion) -> None:
        """Play one of the app's motion files; see mekamon.load_motions."""
        async with self.joint_control():
            await self.glide(await self.current_pose(), motion.frames[0])
            await self._play(motion.frames)

    async def current_pose(self) -> Pose:
        """Where the joints are, or STANDING if the robot does not say."""
        try:
            pose = (await self.read(p.Stream.JOINT_ANGLES, timeout=1.0)).pose
        except NoReply:
            return STANDING
        # A resting joint can lie outside the limits set_joints() enforces.
        return tuple(p.Joints(**{name: max(low, min(high, getattr(leg, name)))
                                 for name, (low, high) in p.JOINT_LIMITS.items()})
                     for leg in pose)

    async def _play(self, frames) -> None:
        """Send frames on a fixed clock, skipping some if the link falls behind."""
        begin = time.monotonic()
        index = 0
        while index < len(frames):
            await self.set_joints(frames[index])
            due = int((time.monotonic() - begin) * FPS) + 1
            if index < len(frames) - 1:
                due = min(due, len(frames) - 1)  # never skip the last frame
            index = max(index + 1, due)
            await asyncio.sleep(max(0.0, begin + index / FPS - time.monotonic()))

    # --- calibration ---

    async def calibrate_imu(self, timeout: float = 30.0) -> None:
        """Run the app's still-robot calibration. Stand it on a level floor first."""
        if not (await self.read(p.Stream.ON_FLOOR)).on_floor:
            raise RobotError("the robot says it is not standing on the floor")
        await self.stop()
        async with self.listen(190) as readings:
            try:
                await self.request(p.command(p.Cmd.IMU_START_STATIC))
                await self.request(p.command(p.Cmd.IMU_SETUP_STATIC, 0, 30))

                async def finish() -> None:
                    async for done in readings:
                        if done.value:
                            return
                await asyncio.wait_for(finish(), timeout)
            except asyncio.TimeoutError:
                raise NoReply(f"calibration did not finish within {timeout} s") from None
            finally:
                if self.connected:
                    await self.request(p.command(p.Cmd.IMU_STOP_STATIC))
