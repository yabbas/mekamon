"""Tkinter control window. Bluetooth runs in its own asyncio thread."""

from __future__ import annotations

import asyncio
import queue
import threading
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

from . import protocol as p
from .data import ANIMATIONS, GAITS, ROUGH_ANIMATIONS, animation_id
from .gamepad import Gamepad, PadState
from .legs import LegControl, with_leg
from .motions import STANDING
from .robot import CommandRejected, MekaMon, RobotError, scan
from .tricks import TRICKS, perform

# key -> (forward, strafe, turn)
KEYS = {
    "w": (1, 0, 0), "s": (-1, 0, 0), "a": (0, -1, 0), "d": (0, 1, 0),
    "left": (0, 0, -1), "right": (0, 0, 1), "q": (0, 0, -1), "e": (0, 0, 1),
}

WALK_SLIDERS = (p.GaitParam.STANCE_ANGLE, p.GaitParam.STANCE_DISTANCE,
                p.GaitParam.WALKING_SPEED, p.GaitParam.STEP_DURATION,
                p.GaitParam.STEP_SHIFT, p.GaitParam.STEP_HEIGHT)

PAD_TRICKS = {"a": "greet", "x": "pushups", "y": "dance"}
PAD_HEIGHTS = (15, 60)  # the D-pad stays in this range; the slider goes further


def combine(keys, speed: int) -> tuple[int, int, int]:
    """Sum the held keys into one motion vector; opposite keys cancel.

    Turning is scaled down to the proportion the app uses.
    """
    axes = [max(-1, min(1, sum(KEYS[k][i] for k in keys))) for i in range(3)]
    turn = round(speed * p.APP_TURN_MAX / p.APP_WALK_MAX)
    return axes[0] * speed, axes[1] * speed, axes[2] * turn


def walk_settings(gait: p.Gait) -> dict[p.GaitParam, int]:
    """The settings on the Walking style panel, as the bytes sent to the robot."""
    return {param: p.gait_byte(param, getattr(gait, param.name.lower()))
            for param in (*WALK_SLIDERS, p.GaitParam.GAIT_TYPE)}


async def change_walk(robot: MekaMon, wanted: dict[p.GaitParam, int]) -> p.Gait | None:
    """Send settings, then return all of them as the robot now reports them."""
    for param, value in wanted.items():
        try:
            await robot.request(p.gait_param(param, value))
        except CommandRejected:
            pass  # the report will show the old value
    return await robot.get_gait()


class App:
    legs: LegControl | None = None  # set while the legs are moved by hand

    def __init__(self, root: tk.Tk, address: str | None, layout: p.Layout | None, modulus: int) -> None:
        self.root, self.layout, self.modulus = root, layout, modulus
        self.robot: MekaMon | None = None
        self.trick = None  # the running trick's future
        self.gamepad = Gamepad()
        self.pad: PadState | None = None  # the controller's previous state
        self.pad_blocked = True  # ignore the sticks until they have been centred
        self.held: set[str] = set()
        self.releases: dict[str, str] = {}
        self.devices: dict[str, object] = {}
        self.events: queue.Queue = queue.Queue()
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self._build(address)
        self._poll()
        self._tick()

    def _build(self, address: str | None) -> None:
        self.root.title("MekaMon")
        frame = ttk.Frame(self.root, padding=12)
        frame.pack(side="left", fill="both", expand=True)
        self._build_walk()
        self._build_legs()

        row = ttk.Frame(frame)
        row.pack(fill="x")
        self.target = ttk.Combobox(row, width=44)
        self.target.set(address or "")
        self.target.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Scan", command=self.scan).pack(side="left", padx=4)
        self.connect_button = ttk.Button(row, text="Connect", command=self.toggle)
        self.connect_button.pack(side="left")

        self.status = ttk.Label(frame, text="Scan, choose the robot, then Connect.")
        self.status.pack(anchor="w", pady=6)

        pad = ttk.Frame(frame)
        pad.pack(pady=4)
        for text, key, r, c in (("Turn left", "left", 0, 0), ("Forward", "w", 0, 1),
                                ("Turn right", "right", 0, 2), ("Left", "a", 1, 0),
                                ("Back", "s", 1, 1), ("Right", "d", 1, 2)):
            button = ttk.Button(pad, text=text, width=12, takefocus=False)
            button.grid(row=r, column=c, padx=3, pady=3, ipady=8)
            button.bind("<ButtonPress-1>", lambda _e, k=key: self.held.add(k))
            button.bind("<ButtonRelease-1>", lambda _e, k=key: self.held.discard(k))
        ttk.Button(pad, text="STOP (space)", takefocus=False, command=self.stop).grid(
            row=2, column=0, columnspan=3, sticky="ew", pady=4, ipady=8)

        self.speed = self._slider(frame, "Speed", 10, p.APP_WALK_MAX, 40)
        self.height = self._slider(frame, "Height", 0, 120, 36)
        self.height.bind("<ButtonRelease-1>", lambda _e: self.set_height())

        row = ttk.Frame(frame)
        row.pack(fill="x", pady=6)
        self.colour_button = ttk.Button(row, text="Head colour", command=self.pick_colour)
        self.colour_button.pack(side="left")
        ttk.Label(row, text="   Animation").pack(side="left")
        self.animation = ttk.Combobox(
            row, width=24, values=[f"{i} {name}" for i, (name, _) in ANIMATIONS.items()])
        self.animation.set("18 Bow")
        self.animation.pack(side="left", padx=4)
        ttk.Button(row, text="Play", command=self.play).pack(side="left")

        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(0, 6))
        ttk.Label(row, text="Tricks").pack(side="left")
        for name in TRICKS:
            ttk.Button(row, text=name.capitalize(), takefocus=False,
                       command=lambda n=name: self.do_trick(n)).pack(side="left", padx=4)

        self.colour_note = ttk.Label(frame)
        self.colour_note.pack(anchor="w")
        ttk.Label(frame, text="Keys: W/S forward/back, A/D sideways, arrows or Q/E turn"
                  ).pack(anchor="w")
        self.pad_label = ttk.Label(frame)
        self.pad_label.pack(anchor="w")
        self._show_pad()
        self.log = tk.Text(frame, height=9, width=70, state="disabled", takefocus=False)
        self.log.pack(fill="both", expand=True, pady=(6, 0))

        self.root.bind("<KeyPress>", self.key_down)
        self.root.bind("<KeyRelease>", self.key_up)
        self.root.bind("<FocusOut>", lambda _e: self.held.clear())
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_walk(self) -> None:
        box = ttk.LabelFrame(self.root, text="Walking style (all four legs)", padding=12)
        box.pack(side="left", fill="y", padx=(0, 12), pady=12)
        self.walk_start: dict[p.GaitParam, int] = {}  # what the robot had on connecting
        self.walk_type = tk.IntVar(value=p.GaitType.TROT)
        row = ttk.Frame(box)
        row.pack(anchor="w")
        self.walk_widgets: list = []  # greyed out until the robot reports its settings
        for kind in p.GaitType:
            button = ttk.Radiobutton(
                row, text=kind.name.capitalize(), variable=self.walk_type, value=kind,
                takefocus=False, command=lambda: self.set_walk(
                    {p.GaitParam.GAIT_TYPE: self.walk_type.get()}))
            button.pack(side="left", padx=(0, 16))
            self.walk_widgets.append(button)
        self.walk_sliders = {}
        for param in WALK_SLIDERS:
            slider = self._slider(box, param.name.replace("_", " ").capitalize(),
                                  *p.gait_range(param),
                                  walk_settings(GAITS["default"])[param], label_width=15)
            slider.config(length=220)
            slider.bind("<ButtonRelease-1>", lambda _e, k=param: self.set_walk(
                {k: int(self.walk_sliders[k].get())}))
            self.walk_sliders[param] = slider
            self.walk_widgets.append(slider)
        for text, wanted in (("Undo changes", lambda: self.walk_start),
                             ("App default", lambda: walk_settings(GAITS["default"]))):
            button = ttk.Button(box, text=text, takefocus=False,
                                command=lambda w=wanted: self.set_walk(w()))
            button.pack(fill="x", pady=(6, 0))
            self.walk_widgets.append(button)
        ttk.Label(box, text="Change a little at a time, on the floor.\n"
                  "Undo returns to the settings at connection.").pack(anchor="w", pady=6)
        self._allow_walk(False)

    def _build_legs(self) -> None:
        box = ttk.LabelFrame(self.root, text="Move one leg", padding=12)
        box.pack(side="left", fill="y", padx=(0, 12), pady=12)
        self.legs_button = ttk.Button(box, text="Start leg control", command=self.toggle_legs)
        self.legs_button.pack(fill="x")
        ttk.Label(box, text="Hold the robot up or put it on a stand first.").pack(
            anchor="w", pady=6)
        self.leg = tk.IntVar(value=p.Leg.FRONT_LEFT)
        grid = ttk.Frame(box)
        grid.pack(anchor="w")
        self.leg_widgets: list = []  # greyed out until the robot accepts joint control
        for leg in p.Leg:
            button = ttk.Radiobutton(grid, text=leg.name.replace("_", " ").capitalize(),
                                     variable=self.leg, value=leg, takefocus=False,
                                     command=self.show_leg)
            button.grid(row=leg // 2, column=leg % 2, sticky="w", padx=(0, 16))
            self.leg_widgets.append(button)
        self.joints = {}
        for joint, (low, high) in p.JOINT_LIMITS.items():
            slider = self._slider(box, joint.capitalize(), low, high,
                                  getattr(STANDING[0], joint))
            slider.config(length=260, command=self.leg_moved)
            self.joints[joint] = slider
        for text, action in (("Reset this leg", lambda: self.reset_legs(p.Leg(self.leg.get()))),
                             ("Reset all legs", lambda: self.reset_legs(*p.Leg))):
            button = ttk.Button(box, text=text, takefocus=False, command=action)
            button.pack(fill="x", pady=(6, 0))
            self.leg_widgets.append(button)
        ttk.Label(box, text="STOP (space) freezes the legs.\n"
                  "Each leg stays where you leave it.\nLifting two may tip the robot over."
                  ).pack(anchor="w", pady=6)
        self._allow_legs(False)

    def _slider(self, parent, label: str, low: int, high: int, value: int,
                label_width: int = 8) -> tk.Scale:
        row = ttk.Frame(parent)
        row.pack(fill="x")
        ttk.Label(row, text=label, width=label_width).pack(side="left")
        scale = tk.Scale(row, from_=low, to=high, orient="horizontal")
        scale.set(value)
        scale.pack(side="left", fill="x", expand=True)
        return scale

    # --- thread plumbing: coroutines report back through self.events ---

    def submit(self, coroutine, done=None):
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)

        def finished(f):
            error = None if f.cancelled() else f.exception()
            if error:
                self.events.put(lambda: self.failed(error))
            elif done:
                self.events.put(lambda: done(f.result()))
        future.add_done_callback(finished)
        return future

    def _poll(self) -> None:
        while not self.events.empty():
            self.events.get()()
        self.root.after(50, self._poll)

    def failed(self, error: BaseException) -> None:
        self.say(f"Error: {error or type(error).__name__}")
        self.status["text"] = "Something went wrong; see the log."
        if not self.robot:
            self.connect_button["state"] = "normal"

    def heard(self, message: p.Message) -> None:
        # Leg control gets up to 50 joint replies a second, which would bury the rest.
        if message.id != p.EXPECTED_REPLY[p.Cmd.SET_LEG_JOINT_ANGLES]:
            self.events.put(lambda: self.say(f"<- {message}"))

    def say(self, text: str) -> None:
        self.log["state"] = "normal"
        self.log.insert("end", text + "\n")
        self.log.delete("1.0", "end-500l")
        self.log.see("end")
        self.log["state"] = "disabled"

    # --- connection ---

    def scan(self) -> None:
        self.status["text"] = "Scanning for 8 seconds..."

        def done(results):
            self.devices = {f"{name or '(no name)'}  {device.address}": device
                            for device, name, _rssi, likely in results if likely}
            self.target["values"] = list(self.devices)
            if self.devices:
                self.target.current(0)
            self.status["text"] = (f"Found {len(self.devices)} possible robot(s)."
                                   if self.devices else
                                   "None found. Is it on, and not connected to a phone?")
        self.submit(scan(), done)

    def toggle(self) -> None:
        if self.robot:
            robot, self.robot = self.robot, None
            self._allow_colour(True)
            self._allow_walk(False)
            legs = self._end_legs()
            self.connect_button["text"] = "Connect"
            self.status["text"] = "Disconnected."
            self.submit(self._leave(robot, legs))
            return
        text = self.target.get().strip()
        if not text:
            self.status["text"] = "Scan and choose a robot first."
            return
        self.connect_button["state"] = "disabled"
        self.status["text"] = "Connecting..."

        async def connect():
            robot = MekaMon(
                self.devices.get(text, text), self.layout, self.modulus,
                on_message=self.heard)
            await robot.connect()
            return robot

        def done(robot):
            self.robot = robot
            # Firmware 1.10 rejects every head command.
            self._allow_colour(robot.v2_commands)
            self.connect_button.config(text="Disconnect", state="normal")
            self.status["text"] = "Connected. Click here in the window, then use the keys."
            self.root.focus_set()
            self.read_walk()
        self.submit(connect(), done)

    @staticmethod
    async def _leave(robot: MekaMon, legs: LegControl | None) -> None:
        if legs:
            await legs.finish()  # stand on all four before letting go
        await robot.disconnect()

    def _allow_colour(self, allowed: bool) -> None:
        self.colour_button["state"] = "normal" if allowed else "disabled"
        self.colour_note["text"] = (
            "" if allowed else "Head colour: not supported by this robot's firmware")

    def command(self, make) -> None:
        if self.robot:
            self.submit(make(self.robot))

    # --- walking style ---

    def _allow_walk(self, allowed: bool) -> None:
        for widget in self.walk_widgets:
            widget["state"] = "normal" if allowed else "disabled"

    def read_walk(self) -> None:
        """Start the sliders from the robot's own settings."""
        robot = self.robot

        async def read():
            try:
                return await robot.get_gait()
            except RobotError:
                return None

        def done(gait):
            if self.robot is not robot:
                return  # disconnected meanwhile
            if gait is None:
                self.say("The robot did not report its walking settings, so they are off.")
                return
            self.walk_start = walk_settings(gait)
            self._allow_walk(True)
            self.show_walk(self.walk_start)
            self.height.set(p.gait_byte(p.GaitParam.BODY_HEIGHT, gait.body_height))
        self.submit(read(), done)

    def show_walk(self, settings: dict[p.GaitParam, int]) -> None:
        for param, value in settings.items():
            if param == p.GaitParam.GAIT_TYPE:
                self.walk_type.set(value)
            else:
                self.walk_sliders[param].set(value)

    def set_walk(self, wanted: dict[p.GaitParam, int]) -> None:
        robot, wanted = self.robot, dict(wanted)
        if not robot or not self.walk_start:
            return
        if self.legs:
            self.status["text"] = "Finish leg control before changing the walking style."
            return

        def done(gait):
            if self.robot is not robot or gait is None:
                return
            actual = {param: walk_settings(gait)[param] for param in wanted}
            self.show_walk(actual)
            kept = [f"{param.name.lower().replace('_', ' ')} at {value}"
                    for param, value in actual.items() if value != wanted[param]]
            self.status["text"] = (f"The robot kept {', '.join(kept)}." if kept
                                   else "Walking style changed.")
        self.submit(change_walk(robot, wanted), done)

    # --- single legs ---

    def toggle_legs(self) -> None:
        if self.legs:
            self.legs_button["state"] = "disabled"
            self.submit(self.legs.finish())
        elif not self.robot:
            self.status["text"] = "Connect to the robot first."
        elif self.trick and not self.trick.done():
            self.status["text"] = "Wait for the trick to finish, or press STOP."
        else:
            self.held.clear()
            self.legs = LegControl(self.robot)
            self.legs_button.config(text="Asking the robot...", state="disabled")
            self.submit(self.legs.run())

    def _watch_legs(self) -> None:
        """Match the controls to what the robot has accepted."""
        if self.legs and self.legs.finished:
            refused = not self.legs_on
            self._end_legs()
            self.pad_blocked = True
            if refused:
                self.status["text"] = "This robot did not accept leg control; see the log."
            else:
                self.status["text"] = "Leg control ended."
        elif self.legs and self.legs.ready and not self.legs_on:
            self._allow_legs(True)
            self.legs_button.config(text="Finish and stand", state="normal")
            self.status["text"] = "Leg control on. Walking is off until you finish."
            self.show_leg()

    def _end_legs(self) -> LegControl | None:
        legs, self.legs = self.legs, None
        self._allow_legs(False)
        self.legs_button.config(text="Start leg control", state="normal")
        return legs

    def _allow_legs(self, allowed: bool) -> None:
        self.legs_on = allowed
        for widget in (*self.leg_widgets, *self.joints.values()):
            widget["state"] = "normal" if allowed else "disabled"

    def show_leg(self) -> None:
        """Set the sliders to where the chosen leg is heading."""
        if self.legs:
            for joint, slider in self.joints.items():
                slider.set(getattr(self.legs.target[self.leg.get()], joint))

    def leg_moved(self, _value=None) -> None:
        if self.legs and self.legs_on:
            joints = p.Joints(**{name: int(s.get()) for name, s in self.joints.items()})
            self.legs.target = with_leg(self.legs.target, self.leg.get(), joints)

    def reset_legs(self, *legs: p.Leg) -> None:
        if self.legs:
            for leg in legs:
                self.legs.target = with_leg(self.legs.target, leg, STANDING[leg])
            self.show_leg()

    # --- controls ---

    def set_height(self) -> None:
        if not self.legs:
            height = int(self.height.get())
            self.command(lambda robot: robot.height(height))

    def _tick(self) -> None:
        """Refresh the drive command while keys are held."""
        pad_vector = self._read_pad()
        self._watch_legs()
        robot = self.robot
        if robot and not robot.connected:
            self.robot = None
            self._allow_walk(False)
            self._end_legs()
            self.held.clear()
            self._allow_colour(True)
            self.connect_button["text"] = "Connect"
            self.status["text"] = "The robot disconnected."
            self.submit(robot.disconnect())
        elif robot:
            vector = combine(self.held, int(self.speed.get()))
            vector = vector if any(vector) else pad_vector
            if self.legs:
                vector = (0, 0, 0)  # walking would fight the leg positions
            if any(vector) and self.trick:
                self.trick.cancel()  # driving by hand takes over
            if any(vector) or getattr(self, "_moving", False):
                self.loop.call_soon_threadsafe(robot.drive, *vector)
            self._moving = any(vector)
        self.root.after(50, self._tick)

    def _show_pad(self) -> None:
        self.pad_label["text"] = (
            "Controller: left stick walks, right stick turns, B stops, A greet, X push-ups, "
            "Y dance, D-pad height" if self.pad else "Controller: none found")

    def _read_pad(self) -> tuple[int, int, int]:
        """Act on newly pressed buttons and return the motion the sticks ask for."""
        before, self.pad = self.pad, self.gamepad.read()
        if (before is None) != (self.pad is None):
            self._show_pad()
            self.pad_blocked = True
        if self.pad is None:
            return 0, 0, 0
        pressed = self.pad.buttons - before.buttons if before else frozenset()
        if "b" in pressed:
            self.stop()
        else:
            for button in pressed & PAD_TRICKS.keys():
                self.do_trick(PAD_TRICKS[button])
            step = 3 * (("up" in pressed) - ("down" in pressed))
            if step and self.robot and not self.legs and (self.trick is None or self.trick.done()):
                low, high = PAD_HEIGHTS
                height = max(low, min(high, int(self.height.get()) + step))
                self.height.set(height)
                self.command(lambda robot: robot.height(height))
        if self.pad.centred:
            self.pad_blocked = False
        if self.pad_blocked:
            return 0, 0, 0
        speed = int(self.speed.get())
        return self.pad.vector(speed, round(speed * p.APP_TURN_MAX / p.APP_WALK_MAX))

    def key_down(self, event) -> None:
        if event.widget in (self.target, self.animation):
            return  # typing in a box is not driving
        key = event.keysym.lower()
        if key == "space":
            self.stop()
        elif key in KEYS:
            if key in self.releases:  # Linux auto-repeat sends release+press pairs
                self.root.after_cancel(self.releases.pop(key))
            self.held.add(key)

    def key_up(self, event) -> None:
        key = event.keysym.lower()
        if key in self.held and key not in self.releases:
            def release():
                self.releases.pop(key, None)
                self.held.discard(key)
            self.releases[key] = self.root.after(40, release)

    def do_trick(self, name: str) -> None:
        if self.robot and not self.legs and (self.trick is None or self.trick.done()):
            self.trick = self.submit(perform(self.robot, name))

    def stop(self) -> None:
        self.held.clear()
        self.pad_blocked = True  # a stick still held must not restart the robot
        if self.trick:
            self.trick.cancel()
        if self.legs:
            self.legs.hold()
            self.show_leg()
        self.command(lambda robot: robot.stop())

    def pick_colour(self) -> None:
        rgb, _ = colorchooser.askcolor(parent=self.root)
        if rgb:
            self.command(lambda robot: robot.colour(*(int(v) for v in rgb)))

    def play(self) -> None:
        try:
            text = self.animation.get().strip()
            first = text.split(" ")[0]
            number = int(first) if first.isdigit() else animation_id(text)
            p.play_animation(number)
        except ValueError as error:
            self.say(str(error))
            return
        if not self.robot:
            return
        if self.legs:
            self.status["text"] = "Finish leg control before playing an animation."
            return
        if number in ROUGH_ANIMATIONS:
            self.stop()  # the dialog takes the keyboard away from driving
            if not messagebox.askokcancel(
                    "Rough animation", "This one may make the robot fall, flip or jump.\n"
                    "Put it on something soft with clear space around it.",
                    icon="warning", default="cancel", parent=self.root):
                return
        if self.trick:
            self.trick.cancel()
        self.command(lambda robot: robot.animation(number))

    def close(self) -> None:
        if self.robot:
            future = asyncio.run_coroutine_threadsafe(
                self._leave(self.robot, self.legs), self.loop)
            try:
                future.result(timeout=5)
            except Exception:
                pass  # closing anyway
        self.root.destroy()


def run(address: str | None, layout: p.Layout | None, modulus: int) -> None:
    root = tk.Tk()
    App(root, address, layout, modulus)
    root.mainloop()
