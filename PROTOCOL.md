# MekaMon Bluetooth protocol

How the MekaMon app talks to the robot, worked out by decompiling version 2.3.0 of
the app (`MekaMon_2.3.0_APKPure.xapk`). The app's own name for this protocol is
"Hermes". Its native code is 32-bit only (`armeabi-v7a`), so the app cannot run on
Android phones that support only 64-bit apps.

## How far to trust this

| Mark | Meaning |
|---|---|
| (none) | Read directly from the app's code or bundled data |
| *inferred* | My reading of names or behaviour; the code does not state it |
| **unknown** | Not found |

**Little of this has been checked against a real robot.** On one with firmware 1.10,
these worked as described: framing, 16, 7, 11, 34, 37 and the battery stream. Walking,
body height and animations work too, using older forms described below. Three things
differed: it rejected 57 (BluetoothVersion) and all the head light commands, and its gait
reply (144) held only the first 8 values. Its [USB log](HARDWARE.md#the-usb-port) names the
commands it accepts but shows 57 and 46 only as raw bytes, so 1.10 probably does not have them.

The same robot was later updated to 2.13. There 57, 46 and 47, joint control (8, 58), the joint
angle stream (60) and walking forward all worked.

The app's code shows what it sends and expects, not how the robot reacts. Points marked
**(2.18 code)** come from the robot side instead: a decompilation of firmware 2.18.01,
described in [FIRMWARE.md](FIRMWARE.md). They may not hold for 1.10.

Three older projects reached some of the same facts by sniffing or disassembly:
[Wes Freeman (Hackaday)](https://hackaday.io/project/159212-augmented-mekamon-robot),
[zredlined](https://github.com/zredlined/control-my-mekamon) and
[dzik32](https://github.com/dzik32/Mekamon-BLE-Project). Differences are noted below.

Contents: [transport](#transport) · [framing](#framing) · [sessions](#sessions) ·
[movement](#movement) · [gait](#gait) · [animations](#animations) ·
[joints](#joints) · [head light](#head-light) · [sensors](#sensor-streams) ·
[infrared](#infrared) · [identity](#identity-and-statistics) ·
[calibration](#imu-calibration) · [firmware](#firmware-update-group-never-send) ·
[all IDs](#every-message-id) · [unknowns](#what-is-still-unknown)

## Transport

Bluetooth LE, Nordic UART service.

| Role | UUID |
|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` |
| Write (host to robot) | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| Notify (robot to host) | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |

- The app accepts a device whose name contains `MEKA_`, ignoring case.
- If the name is exactly 14 characters, its last letter gives the body colour:
  W white, B black, G grey.
- Each frame is one write **without response**. No frame exceeds 20 bytes, so the app
  never asks for a larger MTU.
- Replies are treated as a byte stream, so a frame may span notifications.
- I found no pairing, password or encryption in the app's protocol code.

## Framing

    frame    = COBS(payload) + checksum + 0x00
    checksum = (sum of the COBS bytes) % 255 + 1
    payload  = message ID, then its arguments

[COBS](https://en.wikipedia.org/wiki/Consistent_Overhead_Byte_Stuffing) removes zero
bytes so that `0x00` can end the frame. The checksum covers the encoded bytes, not
the payload, and is never zero.

| Payload | Frame |
|---|---|
| `[16]` | `02 10 13 00` |
| `[7, 1]` | `03 07 01 0C 00` |
| `[6, 0, 0, 0]` | `02 06 01 01 01 0C 00` |

The older projects used `(sum + 1) % 256`. The two agree while the sum is below 255,
which covers every frame they published.

Multi-byte numbers are **big-endian**, with one exception: infrared intervals are
little-endian. "Signed" bytes are two's complement. Below, `name:2` means a two-byte
field.

## Sessions

### Connecting

1. Connect and subscribe to notifications.
2. Send `[16]` (ConnectionEstablished). The app sends nothing else until `[145]`
   arrives, repeating `[16]` every 0.5 s.
3. Ask for what you need. The app asks for the firmware version (11), a battery
   reading every 10 s (10), leg statistics (44), then serial numbers (34, 35, 36).
4. Enter the Play state with `[7, 1, 0]` before moving.

### Requests and replies

Nearly every command has a matching reply ID; the [table](#every-message-id) lists
them. The app sends commands in two ways:

| Way | Behaviour | Used for |
|---|---|---|
| Queued | One at a time. Waits for the reply, resending after 0.5 s | Settings and questions |
| Immediate | Sent at once, never resent, reply ignored | Motion, joint frames, most animations |

Two replies report problems:

| Reply | Meaning |
|---|---|
| `[128]` ChecksumError | The robot received a damaged frame. Does not say which |
| `[129, id]` CommandError | The robot rejected command `id` |

### Game state: 7

`[7, state, force_defaults]`, reply 133. Older projects sent only `[7, state]`.

States: 0 idle, 1 play, 2 sleep, 3 passive, 5 game create. `force_defaults` is 0 or 1;
the calls I read pass 0.

## Movement

### Transform: 6

`[6, mode, A, B, C]`, with A, B and C signed. Reply 6.

| Mode | A | B | C | App's scaling |
|---|---|---|---|---|
| 0 rotation | pitch | roll | yaw | -1..1 × 45 |
| 1 translation | x | y | z | -1..1 × 70 |
| 2 centre point | x | y | z | -1..1 × 70 |
| 3 walking | forward | right | clockwise | A, B up to ±80; C up to ±24 |
| 4 dead reckoning | forward | right | degrees / 2 | clamped to ±127 |

**Walking.** The app sends these as immediate commands, at most every 0.1 s. Stop
with `[6, 3, 0, 0, 0]`. Values up to ±127 fit in the byte, but the app never goes
beyond the limits above. It also reshapes diagonal joystick input before scaling.

The 2018-19 projects used `[6, strafe, forward, turn]` with no mode byte, and drove
real robots with it. **Firmware 1.10 uses that older form**, tested on a real robot:
`[6, 0, 40, 0]` walked forward, `[6, 0, 0, 0]` stopped it, and `[6, 3, 0, 40, 0]`
turned it clockwise instead of stepping sideways. Driving in every direction with this
form also worked. The code of 2.13, 2.14 and 2.15 reads the older form too, and 2.17 and
2.18 read the mode form. 2.16 was not found. On a robot, 1.10 was tested in every direction, and 2.13 only
walking forward, which the older form did correctly. The library
chooses by version; `python -m mekamon probe` checks.

**Dead reckoning** walks a distance or turns an angle. The app's sequence:

1. `[225]` clear odometry.
2. `[227, 0, 100]` stream odometry every 100 ms.
3. `[6, 4, forward, right, degrees / 2]`.
4. Wait until the odometry `walking` flag goes to 1, then back to 0.
5. `[6, 4, 0, 0, 0]`, then `[227, 0, 0]` and `[225]`.

Sending all zeros in mode 3 also resets the odometry **(2.18 code)**.

Distances are in **centimetres**. Reach Edu labels its block "Walk %2cm %1degrees", and the
2.18 code agrees: the robot multiplies them by 10 and compares
the result with its odometry, which is in millimetres. It stops correcting within about 4 cm
and 5 degrees of the target, so very small moves may do nothing. 2.17 uses the same
distance figures. None of this has been tried on a robot.

### Other movement commands

| ID | Payload | Notes |
|---|---|---|
| 8 KinematicStance | `[8, stance]` | 0 gyrate, 1 mimic, 2 linear, **3 kinematic (normal walking)**, 4 leg control point, **5 leg joint angles**, 6 create |
| 232 KinematicStanceExtended | `[232, stance]` | 0 none, 7 body tilt |
| 224 TakeSteps | `[224, count]` | |
| 31 Twitch | `[31, direction, severity]` | No reply. The robot ignores both arguments **(2.18 code)** |
| 237 DirectionalReaction | `[237, z, x, y, rotation, decay_rate, decay_threshold]` | Recoil from a hit. First four are -1..1 × 80, signed; rate 0..128; threshold 1..100. Note the order z, x, y |
| 238 TriggerLinearMotion | `[238, cycles, direction, range, speed]` | Cycles at least 1; 0 forward / 1 backward; 0 full / 1 half; speed 0..1 × 255 |
| 236 SetLegDamage | `[236, leg, hip, thigh, knee]` | Simulates battle damage (*inferred*) |

**Stances on firmware 1.10**, tested on a real robot:

| Sent | Reply | USB log |
|---|---|---|
| `[8, 0]` | 132 | `Radius of gyration = 50.0mm.` |
| `[8, 3]` | 132 | `Kinematic mode restored.` |
| `[8, 5]` | none | `KinematicMode 5` |

Gyrate (0) was tried once, on a stand. Motor current rose from about 300 mA to 700 mA until
`[8, 3]`, and walking forward at 20 made no clear difference to it. App 1.0.1 used Gyrate as the
"disable robot" effect in battles, with the walking speed set to 0. It offered mimic and linear
only on a settings screen, and neither has been tried on a robot. That app has no stances above 3.

## Gait

On firmware 1.10, 14 and setting body height with 4 both work, tested on a real robot.

Ten parameters shape the walk. The app holds each as 0..1 and converts it to a byte,
rounding down.

| # | Parameter | Byte |
|---|---|---|
| 0 | stance angle | value × 90 |
| 1 | stance distance | value × 200 |
| 2 | walking speed | value × 150 |
| 3 | step duration | value × 75 + 15 |
| 4 | step shift | value × 75 + 15 |
| 5 | step height | value × 120 |
| 6 | gait type | 2 trot, 4 crawl |
| 7 | body height | value × 120 |
| 8 | crank randomness | value × 100 |
| 9 | stance randomness | value × 100 |

| ID | Payload | Reply |
|---|---|---|
| 4 GaitSet | `[4, gait_id, parameter, byte]`; the app uses gait_id 0 | 130 |
| 13 GaitSetAll | `[13, ten bytes in the order above]` | 143 |
| 14 GaitGetAll | `[14]` | `[144, ten bytes]` |

Presets in the app (randomness is always 0):

| Preset | Angle | Dist. | Speed | Duration | Shift | Step h. | Type | Body h. |
|---|---|---|---|---|---|---|---|---|
| default | .5 | .55 | .5 | .54 | .74 | .75 | trot | .3 |
| battle | .5 | .55 | .45 | .54 | .74 | .75 | trot | .3 |
| battle-fast | .5 | .55 | .6 | .54 | .74 | .75 | trot | .3 |
| battle-boost | .5 | .55 | .8 | .54 | .74 | .75 | trot | .3 |
| battle-no-move | .5 | .3 | .1 | .1 | .1 | .1 | trot | 0 |
| battle-shutdown | .5 | .3 | .4 | .5 | .85 | .55 | trot | 0 |
| carpet | .5 | .5 | .4 | .8 | .4 | .6 | crawl | .5 |
| laminate | .5 | .5 | .5 | .7 | .5 | .7 | crawl | .4 |
| tile | .5 | .5 | .6 | .6 | .6 | .8 | crawl | .3 |

As bytes, the default gait is `[13, 45, 110, 75, 55, 70, 90, 2, 36, 0, 0]`.

## Animations

**Firmware 1.10 rejects 220** with `[129, 220]`, tested with ID 18 at every length from 2
to 6 bytes. It uses an older command instead, found in app 1.0.1
(November 2017). `[2, 18, 10, 10]` made a real 1.10 robot bow. The library chooses by
firmware version:

| ID | Payload | Reply |
|---|---|---|
| 2 Animation | `[2, id, blend_in, blend_out]` | 131 |

Blends are in 1/50 s, at least 2; that app always uses 0.2 s, which is 10. It plays 2 for a win
and 3 for a defeat. The 1.x apps have this command's classes, and 220 first appears in
app 2.0.5. The newer commands:

| ID | Payload |
|---|---|
| 220 PlayAnimation | `[220, id, blend_in, blend_out, layering, transform]` |
| 221 PlayAnimationHold | `[221, id, blend_in, blend_out, modify, transform, pause_frame:2, timeout]` |
| 222 PlayAnimationLoop | `[222, id, blend_in, blend_out, modify, transform, first_frame:2, last_frame:2]` |
| 229 AnimationControls | `[229, action]`: 0 play, 1 pause, 7 end |

Each replies with its own ID. 220, 221 and 222 replies carry one extra byte that the
app ignores: 0 means the robot refused to play it **(2.18 code)**.

- Blends are in 1/50 s, at least 2. The app usually uses 0.25 s, which is 12.
- Layering is 0..100 percent; the app's simple play calls use 0.
- Timeout is in 0.1 s, at most 25.5 s.
- Transform: 0 none, 1 mirror left-right, 2 mirror front-back, 3 / 4 / 5 rotate
  90 / 180 / 270 degrees anticlockwise.
- The meaning of `modify` is **unknown**.

### Built-in animations

Lengths are in frames at 50 per second. The app uses some names twice; the library
adds "2" to IDs 65 and 66 so that names are unique.

| ID | Name | Frames | ID | Name | Frames |
|---|---|---|---|---|---|
| 1 | Power Down | 480 | 38 | Rain Fury | 350 |
| 2 | Big Win | 250 | 39 | Snipe | 50 |
| 3 | Death | 350 | 40 | Nanite Repair | 150 |
| 4 | Fire | 30 | 41 | Armour Repair | 50 |
| 5 | Hit 3 | 100 | 42 | Bolster Plates | 50 |
| 6 | Offence Lunge | 230 | 43 | Heatsinks | 50 |
| 7 | Hit Left Side | 130 | 44 | Hextech Diagnostic | 50 |
| 8 | Hit Right Side | 130 | 45 | Limb Shot | 150 |
| 9 | Hit Turn Left | 100 | 46 | Overstrike | 50 |
| 10 | Hit Turn Right | 100 | 47 | Power Surge | 60 |
| 11 | Idle Temper | 300 | 48 | Relentless Barrage | 250 |
| 12 | Surprise | 205 | 49 | Reroute Power | 50 |
| 13 | Yawn | 280 | 50 | Rewire Systems | 50 |
| 14 | Front Legs Stomp | 300 | 51 | Testudo Stance | 150 |
| 15 | Push Ups | 450 | 52 | Basic Shield | 40 |
| 16 | Stretch Leg | 150 | 53 | Reboot 2 | 200 |
| 17 | Itchy | 360 | 54 | Bow Greet | 150 |
| 18 | Bow | 150 | 55 | Missile | 200 |
| 19 | Stretch 2 | 250 | 56 | Gun Spray | 90 |
| 20 | Tail Wag | 300 | 57 | Back Fire | 350 |
| 21 | Stomp Left | 100 | 58 | Reboot | 150 |
| 22 | Stomp Right | 100 | 59 | Big Cannon | 400 |
| 23 | Wiggle | 300 | 60 | Gun Blasts | 140 |
| 24 | Anxious | 300 | 61 | Offence Lunge 2 | 230 |
| 25 | Wag | 150 | 62 | Wiggle Jump | 90 |
| 26 | React | 300 | 63 | Fire 2 | 30 |
| 27 | Bow Right | 150 | 64 | Dramatic Death | 300 |
| 28 | Itchy Right | 200 | 65 | Front Legs Stomp | 300 |
| 29 | Itchy Left | 200 | 66 | Stretch Leg | 150 |
| 30 | Fire Hydrant | 300 | 67 | Silly Fall | 300 |
| 31 | Kinetic Sentry Guns | 25 | 68 | Full Flip Over | 300 |
| 32 | Coup de Grace 1 | 250 | 69 | Sway Walk | 300 |
| 33 | Coup de Grace 2 | 250 | 70 | Death Flip 1 | 150 |
| 34 | Kinetic Sentry Barrage | 50 | 71 | Death Flip 2 | 150 |
| 35 | Overdrive | 150 | 72 | Death and Rise | 170 |
| 36 | Overload | 50 | 73 | Happy Prince | 300 |
| 37 | Power Leech | 50 | 74 | Passive Greet | 150 |

The app's "wave hello" coding block plays ID 77, which is missing from that table.

## Joints

| ID | Payload | Reply |
|---|---|---|
| 58 SetLegJointAngles | `[58, (knee, thigh, hip) × 4 legs]` | `[192, result × 4 legs]` |
| 59 SetLegControlPoint | `[59, (x, y, z) × 4 legs]` | `[193, result × 4 legs]` |
| 60 SetupJointAngles | `[60, milliseconds:2]` starts stream 195 | 194 |
| 61 SetLegCompliance | `[61, one byte per leg]` | 196 |

Legs always run front left, front right, back left, back right.

**Switch to stance 5 first** (`[8, 5]`), and back to 3 (`[8, 3]`) afterwards. **Firmware
1.10 has no joint-angle control**, tested on a real robot: it rejects 58, 60 and 61 with
CommandError, and did not answer `[8, 5]` in three tries. Its USB log does show
`KinematicMode 5`, but that seems only to repeat the number it was sent (*inferred*). 59 has not been tried on it. Control
points use stance 4; their units are **unknown**.

**Joint control works on firmware 2.13**, tested on a real robot on a stand: `[8, 5]` was
acknowledged, and lowering the front left hip by 10 moved that joint by 10 and no other. Every
192 reply was `[192, 0, 0, 0, 0]`. In the 2.18 code, 0 means every angle for that leg was in
range. Otherwise the robot limits the angle, still moves, and adds up 1 knee, 2 thigh and 4 hip.
The limits there are knee 107.5-205, thigh 43.75-162.5 and hip 97.5-205. That code sets no
result for 59.

Joint values are **unsigned** bytes. Standing is knee 180, thigh 125, hip 150. Zero is
an extreme position, not neutral. Across the 121 motions shipped with the app, the
values stay within knee 101-200, thigh 50-150 and hip 100-200. The library refuses
anything outside those ranges. 2.18 has limits of its own (above), but the mechanical ones are
unknown.

Compliance 0 is normal and 255 fully limp (*inferred*: the app sends 255 for all legs
when it goes to the background in the animation editor). A standing robot will drop.

### Motion files

The app's editor motions are in
`decompiled/obb/assets/data/guest/mekamotion.json`: a list of objects with `title`
and `data`, where

    data = base64(4-byte length + gzip(JSON))
    JSON = {"NumFrames": n, "Frames": [{"Frame": i, "Legs": [leg × 4]}]}
    leg  = {"Hip": 150, "Knee": 180, "Thigh": 125, "HasValue": true}

A leg with `HasValue` false is not a keyframe; blend between its neighbours. The app
sends one 58 frame every 20 ms as an immediate command.

## Head light

**Firmware 1.10 rejects all four of these**, tested on a real robot. That robot does have a
colour light: after an update to 2.13, its owner saw the head change colour. App 1.0.1 from 2017
sends 46 to firmware 1.2 and later, so why 1.10 rejects it is **unknown**. A normal reply does not
by itself prove there is a light; see [FIRMWARE.md](FIRMWARE.md#head-light).

On 2.13, after `[46, 0, 255, 0]`, 47 returned
`[177, 0, 243, 0]`, so the value read back is not exactly the one sent.

| ID | Payload | Reply |
|---|---|---|
| 46 HeadColourSet | `[46, r, g, b]` | 176 |
| 47 HeadColourGet | `[47]` | `[177, r, g, b]` |
| 230 HeadModeSet | `[230, mode]` | 230 |
| 234 HeadFlashingSet | `[234, r1, g1, b1, r2, g2, b2, ratio, duration]` | 234 |

Modes: 0 sleep, 1 normal, 2 custom, 3 rainbow, 4 error, 5 snooze, 6 flashing.
Ratio is 0..1 × 255. Duration is in units of 4 ms, so at most 1.02 s.

## Sensor streams

Start a stream by setting its period, `[id, milliseconds:2]`. A period of 0 stops it.
`[247]` (KillStreams) stops them all (*inferred* from the name).

| Stream | Start | Ack | Reading |
|---|---|---|---|
| Battery | 10 | 142 | `[134, millivolts:2, current:2]` |
| Compass | 3 | 141 | `[140, degrees / 2]` |
| Heartbeat | 17 | 146 | `[147]` |
| Joint angles | 60 | 194 | `[195, (knee, thigh, hip) × 4 legs]` |
| On floor | 218 | 218 | `[219, 1 if on the floor]` |
| Odometry | 227 | 227 | `[228, forward:2, sideways:2, heading:2, walking]` |

- **Battery:** the app's meter shows `(millivolts - 8500) / 3500`, limited to 0..1.
  So 8.5 V is empty and 12 V is full. Firmware 2.18 treats anything below 9.0 V as
  critical. `current` is signed and almost certainly in milliamps **(2.18 code)**.
- **Odometry:** signed; millimetres and degrees. `[225]` resets it.
- The app uses 100 ms for odometry, joints and floor, and 10 s for the battery.

### Events

`[199, event, value]` arrives unprompted (*inferred*: no command to enable it was
found).

| Event | Meaning | Value |
|---|---|---|
| 5 | tapped | axis: 0 x, 1 y, 2 z |
| 7 | right way up | |
| 8 | upside down | |
| 10 | joint pushed | 0 front, 1 right, 2 back, 3 left, 5 not set |
| 19 | power button pressed | |
| 20 | power button sequence | a number |
| 21 | on-floor change | 0 or 1 |

## Infrared

Robots see each other by infrared, with a transmitter on each side.

| ID | Payload | Reply |
|---|---|---|
| 250 InfraredModeSet | `[250, mode]` | 250 |
| 5 SetupInfrared (beacon) | `[5, beacon_id, sides, interval_low, interval_high]` | 137 |
| 251 InfraredMessageConfig | `[251, message, sides, interval_low, interval_high, count, return_to_listen]` | 251 |
| 252 InfraredSendMessageBurst | `[252, message, sides, return_to_listen]` | 252 |
| 39 InfraredIntensitySet | `[39, intensity]` | 168 |
| 40 InfraredIntensityGet | `[40]` | `[169, intensity]` |

- Modes: 0 off, 1 beacon, 2 message, 3 message (listen only).
- Beacon IDs are 0-3. Sides add up: 1 front, 2 right, 4 back, 8 left, 15 all.
- Intervals are **little-endian**; their unit is probably milliseconds (*inferred*).
  The message defaults are interval 10 and count 10.

Received packets are `[198, mode, front:2, right:2, back:2, left:2]`, a pair of bytes
for each receiver:

| Mode | First byte | Second byte |
|---|---|---|
| 1 beacon | sender's beacon ID | which side of the sender it came from: 0 front, 1 right, 2 back, 3 left, 5 nothing |
| 2 message | the message | 1 if one was received |

ID 136 (StreamInfrared) is named in the app but nothing decodes it.

## Identity and statistics

| ID | Payload | Reply |
|---|---|---|
| 11 RobotFirmwareVersion | `[11]` | `[138, major, minor]` |
| 57 BluetoothVersion | `[57]` | `[191, version]` |
| 34 RobotSerialNumber | `[34]` | `[163, type:2, variant, serial:4]` |
| 35 LegSerialNumber | `[35, leg]` | `[164, leg, present, type:2, variant, serial:4]` |
| 36 AddonSerialNumber | `[36, addon]` | `[165, addon, present, type:2, variant, serial:4]` |
| 37 LegVersion | `[37, leg]` | `[166, leg, present, major, minor, boot_major, boot_minor]` |
| 1 AddonGet | `[1, addon]` | `[135, addon, hardware, variant, provenance, serial:4]` |
| 43 RobotStatisticGet | `[43, statistic]` | `[173, statistic, value:4, serial:4]` |
| 44 LegStatisticsTriggerGetAll | `[44]` | `[174]`; makes the robot refresh its leg data (*inferred*) |
| 45 LegStatisticGet | `[45, leg, statistic]` | `[175, leg, present, statistic, value:4, serial:4]` |

- **Legs:** 0 front left, 1 front right, 2 back left, 3 back right.
- **Add-ons:** 0-3 as for legs, 4 left shoulder, 5 right shoulder, 6 back.
- **Hardware:** 0 none, 1 main body, 2 leg, 3 basic shield, 4 Fury rifle.
- **Provenance:** 0 none, 1 unserialised, 2 factory, 3 custom.
- **Robot statistics:** 0 power-on seconds, 1 Bluetooth packets, 2 bytes, 3 bad
  packets, 4 serial characters, 5 game animations, 6 idle animations, 7 infrared
  packets, 8 power-up cycles, 9 watchdogs, 10 Bluetooth connections,
  11 disconnections, 12 leg recoveries.
- **Leg statistics:** 0 knee distance, 1 thigh distance, 2 power-on seconds,
  3 faults, 4 power-up cycles, 5 watchdogs, 6 last fault, 7 hip distance,
  8 brownouts.

## IMU calibration

| ID | Payload | Reply |
|---|---|---|
| 48 StartStatic | `[48]` | 178 |
| 49 StopStatic | `[49]` | 179 |
| 56 SetupStatic | `[56, milliseconds:2]` | 189, then stream `[190, finished]` |
| 50 StartCompass | `[50]` | 180 |
| 51 StopCompass | `[51, flag]` | 183 |
| 52 SetupCompass | `[52, milliseconds:2]` | 181, then stream `[182, x, y, z]` (progress) |
| 53 IsCalibrated | `[53]` | `[184, 0 or 1]` |
| 54 SetInclination | `[54, degrees, minutes]` | 185 |
| 55 SetDeclination | `[55, degrees, minutes]` | 186 |
| 208 ImuReset | `[208]` | 208 |

The app's still calibration: check the robot is on the floor (218), `[7, 1, 0]`,
`[48]`, `[56, 0, 30]`, wait for `[190, 1]`, then `[49]`.

The purpose of the flag in 51 is **unknown**.

## Firmware update group: never send

**IDs 18-30, 32 and 33 rewrite the robot's firmware.** A stray one could leave a robot
unusable, and the product is discontinued. I saw a checksum and a
CRC in this code, but no signature check on the app's side. The library refuses these
IDs. They are listed only so that they can be recognised.

| ID | Payload | Reply |
|---|---|---|
| 18 Status | `[18]` | `[149, state, major, minor, last_sector, 1 more byte]` |
| 19 Open | `[19, major, minor]` | 150 |
| 20 Close | `[20]` | 151 |
| 21 SectorOpen | `[21, sector]` | 152 |
| 22 StreamData | `[22, 16 data bytes]` | none |
| 23 SectorClose | `[23]` | 153 |
| 24 SectorCheck | `[24, sector]` | `[154, sector, byte_sum:3, crc32:4]` |
| 25 Abandon | `[25]` | 155 |
| 28 Valid | 4 bytes; carries the sector count | 158 |
| 29 SectorVerify | `[29]` | `[159, result, sector, byte_sum:3, crc32:4]` |
| 30 SectorReject | `[30]` | 160 |
| 32 ForceBootload | `[32]` | 161 |
| 33 SoftReset | `[33, 85, 170]` | 162 |

Sectors are 4096 bytes, and the CRC is ordinary CRC-32. States: 0 unknown, 1 empty,
2 updating, 3 uploaded, 4 validated, 5 bootload. Results: 0 OK, 1 error, 2 state
error, 3 parameter error, 4 repeat.

**Tried on one real 1.10 robot**, which its owner was willing to lose: 18, 19, 21, 22, 24, 25,
29 and 30 all work. One sector was opened, written and verified with a matching sum and CRC, then
rejected and abandoned, and the state returned to 1 (empty).

The full 2.13 image was then uploaded, as shipped, and installed. All 49 sectors were read back
and matched, and 20, `[28, 49, 0, 0]`, 32 and `[33, 85, 170]` were each accepted. The robot
restarted and reported version 2.13 with all four legs present. Its Bluetooth name gained a
letter at the end, and its USB ID changed from `04D8:000A` to `04D8:003F`. This worked once, on
one robot, and there is still no 1.10 image to go back to.

Stream data must be sent as confirmed Bluetooth writes. Unconfirmed writes arrived damaged
(`BAD CHECKSUM` in the USB log) even 40 ms apart; confirmed ones gave no errors in 43 sectors, at
about 24 seconds each. After a power cut mid-upload, 18 gave the last good sector and the upload
resumed from there.

A robot running 2.13 accepts the same upload messages: 31 of the 54 sectors of 2.18.01 were stored
and verified with no errors before its battery ran out. Installing from 2.13 has not been tried.

On 1.10 the reply to 24 has one more byte than app 1.0.1 expects:
`[154, 0, sector, byte_sum:3, crc32:4]`. Before the test, all 56 sectors read as blank, so the
update area held no copy of 1.10.

### What the robot does with them

Read from a decompilation of the bundled 2.18.01 image. Firmware 1.10 and the bootloader
were not available, so nothing in this section is confirmed for them.
The server that once supplied 1.x firmware no longer exists. [FIRMWARE.md](FIRMWARE.md)
covers the code in full.

The image is for a PIC32 and runs from 0x9D008000. As shipped, each 4096-byte sector is
XORed with its own 4-byte key. Uploads go to a separate 4 MB flash chip, not over the
running program. Installing is left to the bootloader, which is not in the image.

| Slot | First flash sector | Reachable with IDs 18-33 |
|---|---|---|
| Body primary | 0x3BC | yes, always this one |
| Body backup | 0x37C | no |
| Body demo / diagnostic / spare | 0x336 / 0x2F6 / 0x2B6 | no |
| Leg primary / backup | 0x378 / 0x2B2 | no |

Slot records are kept in sector 0x3FD, in one copy. Image data starts 8 sectors into a
body slot.

1. Open needs state 1 and sets state 2. Close sets 3, Valid sets 4, ForceBootload sets 5.
2. SoftReset needs state 5, then restarts the robot about 8 seconds later.
3. When 2.18 starts and finds itself in the primary slot, it marks that slot empty.

**The robot does not check the image at any of these steps.** It reports a sector's CRC
when asked, but Close, Valid and ForceBootload look only at the state. They do not compare
a CRC or count the sectors received. Nothing found in 2.18 copies an image to the backup
slot by itself.

2.18 also accepts these, which the app does not use and the library refuses:

| ID | Effect |
|---|---|
| 240 | Sets the bootloader flag and restarts, with no state check |
| 248 | Same as 22, writes 16 bytes |
| 0xFF13-0xFF1F | The same operations with a slot type and number, so they reach every slot |

ID 239 is a plain restart. ID 210 makes 2.18 hang, and 211 turns off its movement
calculation. The library does not block those three, so do not send them with `raw`.
More are in [FIRMWARE.md](FIRMWARE.md#commands-the-app-never-uses).

## Every message ID

"Size" is the whole reply payload, including its ID. The app rejects any other size.
Firmware IDs are in the section above.

| Command | ID | Reply | Size | | Command | ID | Reply | Size |
|---|---|---|---|---|---|---|---|---|
| AddonGet | 1 | 135 | 9 | | ImuSetInclination | 54 | 185 | 1 |
| SetupCompass | 3 | 141 | 1 | | ImuSetDeclination | 55 | 186 | 1 |
| GaitSet | 4 | 130 | 1 | | ImuSetupStatic | 56 | 189 | 1 |
| SetupInfrared | 5 | 137 | 1 | | BluetoothVersion | 57 | 191 | 2 |
| Transform | 6 | 6 | 1 | | SetLegJointAngles | 58 | 192 | 5 |
| GameState | 7 | 133 | 1 | | SetLegControlPoint | 59 | 193 | 5 |
| KinematicStance | 8 | 132 | 2 | | SetupJointAngles | 60 | 194 | 1 |
| SetupBattery | 10 | 142 | 1 | | SetLegCompliance | 61 | 196 | 1 |
| RobotFirmwareVersion | 11 | 138 | 3 | | ImuReset | 208 | 208 | 1 |
| GaitSetAll | 13 | 143 | 1 | | SetupIsOnFloor | 218 | 218 | 1 |
| GaitGetAll | 14 | 144 | 11 | | PlayAnimation | 220 | 220 | 2 |
| ConnectionEstablished | 16 | 145 | 1 | | PlayAnimationHold | 221 | 221 | 2 |
| SetupHeartbeat | 17 | 146 | 1 | | PlayAnimationLoop | 222 | 222 | 2 |
| Twitch | 31 | none | | | TakeSteps | 224 | 224 | 1 |
| RobotSerialNumber | 34 | 163 | 8 | | ClearOdometry | 225 | 225 | 1 |
| LegSerialNumber | 35 | 164 | 10 | | SetupOdometry | 227 | 227 | 1 |
| AddonSerialNumber | 36 | 165 | 10 | | AnimationControls | 229 | 229 | 1 |
| LegVersion | 37 | 166 | 7 | | HeadModeSet | 230 | 230 | 1 |
| InfraredIntensitySet | 39 | 168 | 1 | | KinematicStanceExtended | 232 | 232 | 1 |
| InfraredIntensityGet | 40 | 169 | 2 | | HeadFlashingSet | 234 | 234 | 1 |
| RobotStatisticGet | 43 | 173 | 10 | | SetLegDamage | 236 | 236 | 1 |
| LegStatisticsTriggerGetAll | 44 | 174 | 1 | | DirectionalReaction | 237 | 237 | 1 |
| LegStatisticGet | 45 | 175 | 12 | | TriggerLinearMotion | 238 | 238 | 1 |
| HeadColourSet | 46 | 176 | 1 | | KillStreams | 247 | 247 | 1 |
| HeadColourGet | 47 | 177 | 4 | | InfraredModeSet | 250 | 250 | 1 |
| ImuStartStatic | 48 | 178 | 1 | | InfraredMessageConfig | 251 | 251 | 1 |
| ImuStopStatic | 49 | 179 | 1 | | InfraredSendMessageBurst | 252 | 252 | 1 |
| ImuStartCompass | 50 | 180 | 1 | | | | | |
| ImuStopCompass | 51 | 183 | 1 | | | | | |
| ImuSetupCompass | 52 | 181 | 1 | | | | | |
| ImuIsCalibrated | 53 | 184 | 2 | | | | | |

Messages the robot sends without a one-to-one request:

| ID | Message | Size | | ID | Message | Size |
|---|---|---|---|---|---|---|
| 128 | ChecksumError | 1 | | 190 | ImuStreamStatic | 2 |
| 129 | CommandError | 2 | | 195 | StreamJointAngles | 13 |
| 134 | StreamBattery | 5 | | 198 | InfraredPacketReceived | 10 |
| 140 | StreamCompass | 2 | | 199 | EventEducational | 3 |
| 147 | StreamHeartbeat | 1 | | 219 | StreamIsOnFloor | 2 |
| 182 | ImuStreamCompass | 4 | | 228 | StreamOdometry | 8 |

**Not every firmware accepts every ID.** Traced through the command handlers of 2.13 to
2.18, not tried on a robot:

| Firmware | App commands it rejects |
|---|---|
| 2.13, 2.14, 2.15 | 1, 17, 24, 50, 51, 52, 54, 55, 224, 225, 227, 247, 250, 251, 252 |
| 2.17, 2.18 | 1, 17, 24, 50, 51, 52, 54, 55 |

So on 2.13-2.15 there is no odometry, dead reckoning, step count, stream stop-all or
infrared messaging. Compass calibration (50-52, 54, 55) works on none of them.

Only in the 1.x apps: 2 Animation, reply 131 AnimationAck, size 1. Firmware 2.18 still
accepts it, and replies with 2 bytes.

Named in the app but with no use found: 9 AnimationComponent, 136 StreamInfrared, 187 EnterSleepAck, 188 ExitSleepAck.

## What is still unknown

1. Why firmware 1.10 rejects the head light commands, when that robot's head has a light.
2. What firmware 1.10 does if the link drops while it is walking. 2.18 appears to stop;
   see [FIRMWARE.md](FIRMWARE.md#when-bluetooth-disconnects).
3. The real mechanical joint limits.
4. Units for leg control points.
5. Which motion form firmware 2.16 uses. No copy was found.

Answered since the first version, all from the 2.18 code: battery current, the extra reply
byte in KinematicStance and the animations (0 means refused), the Twitch arguments, and the
dead reckoning distance unit.

## Finding this in the code

The decompiled output is under `decompiled/`:

| Path | Contents |
|---|---|
| `ghidra/protocol_functions.c` | 921 decompiled functions: encoders, decoders, callers |
| `il2cpp/dump.cs` | Every class, field and enum. Search for `enum PacketType` |
| `java/` | The Android side, including the Bluetooth plugin |
| `obb/assets/data/` | Bundled firmware, motions and coding projects |
| `firmware/` | The robot's own firmware, as shipped, descrambled and decompiled |
| `app_1.0.1_csharp/` | The 2017 app as readable C#; source of the old animation command |

For example, the battery reply is `Hermes.StreamBatteryResponse$$Decode_body`.
