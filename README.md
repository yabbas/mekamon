# MekaMon control in Python

Drives a MekaMon over Bluetooth LE from a computer, without the discontinued app.
Needs Python 3.10+ and a Bluetooth adapter.

The protocol was recovered by decompiling the app and is described in
[PROTOCOL.md](PROTOCOL.md). The robot's own firmware is described in
[FIRMWARE.md](FIRMWARE.md). [LEGS.md](LEGS.md) covers reusing the legs on their own, and
[HARDWARE.md](HARDWARE.md) has photos of the boards, the USB port, and
[how to build a new battery pack](HARDWARE.md#battery-and-building-a-new-pack).

These have worked on a real robot (firmware 1.10): connecting, reading information,
driving in every direction, changing body height, the three tricks (greet, dance, push-ups)
and the bow animation. Gyrate mode has run once, with the robot on a stand. That robot was then
updated to 2.13, where reading information, walking forward, moving one joint and setting the
head colour have each been tried once, also on a stand.
**Everything else has been tested only against a simulated robot**,
so take it slowly.

## First run

    python -m pip install -r requirements.txt
    python -m mekamon scan
    python -m mekamon info
    python -m mekamon probe
    python -m mekamon drive

1. Fit all four legs and turn the robot on. Make sure no phone is connected to it. The robot
   we tested did not appear over Bluetooth with its legs off.
2. `scan` should list it, marked `*`.
3. `info` reads the firmware, serial number, battery and gait. If it gets answers, the
   link works. Like every command that connects, it also puts the robot in its Play
   state, so it may stand up or shift its legs. Put it on the floor first.
4. `probe` is needed only if walking goes wrong. It makes one gentle 2-second move and
   tells you which `--layout` to use. Normally the library picks it from the firmware
   version: `legacy` up to 2.15, `mode` above that.
5. `drive` opens the control window.

Keys: W/S forward and back, A/D sideways, arrows or Q/E turn, space stops.

An Xbox-style controller also works in the control window (Windows only; plug it in or
pair it first). The window does not need to be in front. Only Xbox-compatible (XInput)
controllers are seen.

| Control | Action |
|---|---|
| Left stick | Walk and sidestep; push further to go faster, up to the Speed slider |
| Right stick | Turn |
| B | Stop; the sticks are ignored until you let go of them |
| A / X / Y | Greet / push-ups / dance |
| D-pad up and down | Body height, 15 to 60 |

### Gyrate

The **Gyrate** button runs a mode built into the robot for 4 seconds, then returns to normal
walking. The robot's log calls it "Radius of gyration = 50.0mm", so the body probably circles on
the spot. STOP ends it early. It has not been tried with the robot standing on the floor, so
start on a stand or leave clear space. There is no controller button for it.

### Walking style

These sliders change how all four legs walk: stance angle and distance, walking speed, step
duration, step shift and step height, plus trot or crawl. They cover the ranges the app sends
and start from the robot's own settings. After each change the robot is asked what it now has,
so a slider jumps back if the robot did not take it. Change a little at a time, on the floor.

**Undo changes** returns to the settings the robot had when you connected; **App default**
uses the app's. Whether the robot remembers changes after being switched off is unknown.
Of these settings, only body height has been changed on a real robot so far. The separate
Speed slider on the left sets how hard the driving keys push.

### Moving one leg

In the control window, hold the robot up or put it on a stand, then press **Start leg
control**. Choose a leg and drag its Hip, Knee and Thigh sliders; the leg eases to that
position in about a second at most. Each leg stays where you leave it. STOP freezes the legs,
and **Finish and stand** returns them to standing. Walking, tricks and animations are off
until then.

**This does not work on firmware 1.10**: a real robot rejected the joint command. The window
says so if the robot refuses. On firmware 2.13 a real robot accepted joint control and
moved one hip as asked; the window itself has been tried only on a simulated robot.

## Other commands

    python -m mekamon move --forward 40 --seconds 2
    python -m mekamon trick greet                 # or dance, pushups, gyrate
    python -m mekamon animations                  # list them
    python -m mekamon animate "push ups"
    python -m mekamon animate "silly fall" --rough  # falls, flips and jumps need this
    python -m mekamon watch compass               # or battery, odometry, joint_angles...
    python -m mekamon motions decompiled/obb/assets/data/guest/mekamotion.json
    python -m mekamon play decompiled/obb/assets/data/guest/mekamotion.json "Happy wave"
    python -m mekamon raw 11                      # firmware version; prints any replies

`raw` blocks the firmware-update commands but not every risky one. Check an ID in
[FIRMWARE.md](FIRMWARE.md#commands-the-app-never-uses) before sending it.

Add `--address` (from `scan`) if several devices match.

## From Python

```python
import asyncio
from mekamon import GAITS, MekaMon, Stream, scan

async def main():
    device = (await scan())[0][0]
    async with MekaMon(device) as robot:
        print(await robot.firmware_version(), (await robot.battery()).level)

        await robot.colour(0, 255, 0)  # no effect on firmware 1.10
        await robot.gait(GAITS["carpet"])
        await robot.move(forward=40, seconds=2)
        await robot.animation("bow")

        async with robot.stream(Stream.COMPASS, period=0.2) as readings:
            async for reading in readings:
                print(reading.degrees)
                break

asyncio.run(main())
```

| To do this | Use |
|---|---|
| Walk for a time | `move(forward, strafe, turn, seconds)` |
| Walk continuously | `drive(forward, strafe, turn)`, called at least once a second |
| Walk a distance or turn an angle | `travel(forward, strafe, degrees)` |
| Stop | `stop()` |
| Pose the body | `lean(pitch, roll, yaw)`, `shift(x, y, z)`, `height(0..120)` |
| Change how it walks | `gait(GAITS[...])` or `gait(Gait(...))`, `get_gait()` |
| Do a homemade trick (works on firmware 1.10) | `await perform(robot, "greet")` |
| Play animations | `animation(name_or_id)`, `end_animation()` |
| Play app motion files | `play_motion(find_motion(load_motions(path), title))` |
| Move joints directly | `async with robot.joint_control():` then `set_joints(...)`, `glide(...)` |
| Move single legs smoothly | `LegControl` in `mekamon.legs` |
| Light the head | `colour(r, g, b)`, `flash(first, second)` |
| Read sensors | `battery()`, `read(Stream.X)`, `stream(Stream.X)` |
| Hear taps and knocks | `async with robot.listen(199) as events:` |
| Calibrate | `calibrate_imu()`, with the robot standing on a level floor |
| Anything else | `send(...)`, `request(...)` or `query(...)` with the builders in `mekamon.protocol` |

## Good to know

- The last Android app, MekaMon 2.3.0, contains only 32-bit code (`armeabi-v7a`), so it
  cannot run on phones that support only 64-bit apps.
- `travel()`, `lean()` and `shift()` are refused on firmware up to 2.15, whose motion command
  has no way to express them.
- On firmware 1.10 `colour()` is rejected, so the control window greys out its Head colour
  button. The same robot's head changed colour once it was updated to 2.13.
- The robot has a micro-USB port behind a panel. On firmware 1.10 it sends a live log that names
  each command the robot accepts; see [HARDWARE.md](HARDWARE.md#the-usb-port). On 2.13 it does
  nothing useful. The code of 2.18.01 accepts commands over USB, but that is untested.
- The front power button puts the robot to sleep. It then disappears from Bluetooth until woken.
- Stop using the robot when the battery falls to about 10 V. Below that ours ran out within minutes.
- `height()` works on firmware 1.10 (tried from 15 to 36).
- Built-in animations work on firmware 1.10; only the bow has been tried there. The
  robot does not answer the request for joint control, so leg control,
  `play_motion()` and `set_joints()` do not work there.
- STOP may not interrupt an animation that is already playing; this is untested.
- Walking values go to ±127, but the app stays within 80 for forward and strafe and
  24 for turning.
- `drive()` stops after 1 second without a refresh. If the Bluetooth link drops
  mid-move, no stop can be sent. Firmware 2.18 appears to stop by itself, but what 1.10
  does is unknown.
- Simple commands such as `colour()` and `animation()` do not wait for an answer.
  `request()` does: it retries, then raises `NoReply` or `CommandRejected`.
- Joint values outside the range the app's own motions use are refused.
- Firmware-update commands are always refused, because a mistake there could ruin the
  robot for good. One robot was updated from 1.10 to 2.13 with a separate script and still works,
  but no copy of firmware 1.10 was found, and the server that supplied it is gone, so there is
  no way back.

## Tests

    python -m unittest discover tests
