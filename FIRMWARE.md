# MekaMon body firmware

How the program inside the robot works, read from a decompilation of firmware 2.18.01.
For the messages themselves, see [PROTOCOL.md](PROTOCOL.md).

## How far to trust this

- **This describes 2.18.01, not your robot's firmware.** The robot we tested ran 1.10, and
  now runs 2.13. No copy of 1.10 was found, so nothing here is confirmed for it.
- None of this code was run. It was read from Ghidra's output, which can be wrong.
- The image has no function names. Text in `quotes` comes from the firmware; every other
  description is my reading. *Inferred* marks the weaker ones.

**Advice: do not update a robot you cannot afford to lose.** It worked on the one we tried, but
there is no way back. See [Updating](#updating).

Contents: [images](#firmware-images) · [hardware](#hardware-seen-in-the-code) ·
[startup and main loop](#startup-and-main-loop) · [commands](#command-handling) ·
[behaviours](#behaviours) · [power](#power) · [head light](#head-light) ·
[disconnecting](#when-bluetooth-disconnects) · [USB](#usb) · [hidden commands](#commands-the-app-never-uses) ·
[updating](#updating) · [function index](#function-index) · [unknowns](#not-worked-out)

## Firmware images

All 17 Android apps we have were searched: 16 versions of MekaMon, and Reach Edu 1.1.0. Nine contain body firmware, each in
`assets/data/firmware.json`:

| Firmware | From app | Bytes | Sectors | CRC-32 as shipped | CRC-32 descrambled |
|---|---|---|---|---|---|
| 2.13 ("EMERGENCY" in its file name) | 2.0.5 | 200704 | 49 | `927b1d58` | `d1ac212f` |
| 2.14 | 2.0.10, 2.0.11 | 200704 | 49 | `fe2e5e08` | `bdf9627f` |
| 2.15 | 2.1.0, 2.1.1, 2.1.2 | 204800 | 50 | `63fa75e2` | `926d9bad` |
| 2.17 | 2.2 | 192512 | 47 | `9a9a7590` | `5d425611` |
| 2.18.01 ("DEBUG" in its file name) | 2.3.0, Reach Edu 1.1.0 | 221184 | 54 | `70d425d6` | `5bdd8a3b` |

- None was found in 1.0.1, 1.1.0, 1.2.0, 1.3.0, 1.3.2, 1.4.0, 1.4.1 or 1.4.2. A copy
  scrambled or packed in some other way could have been missed.
- Reach Edu 1.1.0 also has the same 121 motions and 6 coding projects as MekaMon 2.3.0.
- The iOS versions of MekaMon 2.3.0 and Reach Edu 1.1.0 hold the same firmware, motions and
  coding projects as the Android ones. The copies came from decrypt.day; their data files still
  match the checksums sealed in the apps' signatures. Older iOS versions were not checked.
- No separate leg firmware was found. The messages between body and legs are in
  [LEGS.md](LEGS.md).

### What changed between versions

Found by following each image's command handler for every one-byte ID. For 2.18 the result
matches the names in its own log text.

| Firmware | Change |
|---|---|
| 2.13, 2.14 | Accept the same commands as each other |
| 2.15 | Adds 248 and 249, and the two-byte update commands for every storage slot |
| 2.17 | Transform (6) gains its mode byte. Adds 224-227, 247 and 250-253. Drops 41 and 63 |
| 2.18 | Accepts the same one-byte commands as 2.17 |

Command 41 logs `DistanceSetup` with three values. No app we have uses it, and its purpose
is **unknown**.

### firmware.json

```json
{
  "majorVersion": 2,
  "minorVersion": 18,
  "uuid": "deadbeefdeadbeefdeadbeef:deadbeefdeadbeefdeadbeef",
  "description": "Filename: firmwares/V02.18.01_3d05e67_DEBUG.bin",
  "content": "3KzcVlyDnF58E53+mGjdFnwT... (294,912 characters of base64)"
}
```

### The old download server

The 1.x apps carried no firmware. They downloaded it, with a login token, from:

    https://mekacentral.mekamon.com/api<version>/firmware/checklatest?majorVersion=
    https://mekacentral.mekamon.com/api<version>/firmware/download?majorVersion=&minorVersion=

**That server is gone.** On 20 December 2026 its name no longer existed, and the Internet
Archive listed no pages from it. The app kept its download in `Firmware/firmware.json` in
its own storage, so a phone that still has an old copy of the app might hold a 1.x
firmware.

### Scrambling

The shipped images are lightly scrambled, not strongly encrypted. Each 4096-byte sector is
XORed with its own repeating 4-byte key. The keys depend only on the sector number, so the same
set works for all five versions, and applying them a second time scrambles the image again.

> **Keys not included.** The key table and the descrambling code are deliberately left out of
> this public copy.

### Opening it in Ghidra

Import `V02.18.01_descrambled.bin` as raw binary: MIPS, 32-bit, little-endian, base
address `0x9D008000`. A file offset is then the address minus `0x9D008000`. Data in RAM
appears as `DAT_a000xxxx`, and PIC32 peripheral registers as `DAT_bf8xxxxx`.

## Hardware seen in the code

Photos of the boards are in [HARDWARE.md](HARDWARE.md). They confirm the processor and the flash
chip, and show an `ICSP` header that might allow firmware 1.10 to be read from the robot.

| Part | Evidence |
|---|---|
| Microchip PIC32 processor (PIC32MX250F256L in the photos) | Instruction set, memory addresses, registers |
| 4 MB flash chip (SST26VF032B) on SPI | Chip ID check, sector layout |
| Bluetooth module driven by text commands | `AT+VER?`, `AT+NAME%s`, `AT+TXPW%d`, `OK+CON`, `OK+DIS` |
| Motion sensor and compass on I2C | `IMU Config`, `I2C\|2: Sample Mode Set` |
| Four legs, each with its own processor | `%s: HELLO`, `%s: DEAD LEG`, leg firmware slots |
| Add-ons in seven positions | `CM: AddOn [...]` |
| Infrared on four sides | `IR\|%c: Beacon Received` |

The code says `FR BR BL FL` (0-3) for the legs, but messages use front left, front right,
back left, back right. A table at `0x9D03C3CC` converts between them.

The Bluetooth name is `Meka_`, the serial number in hex, then a letter chosen by the body
variant. A second, readable form of the serial looks like `MEKA BC-012/034-DF`.

## Startup and main loop

1. `FUN_9d033fa8` sets up each part in turn. One step, `FUN_9d025014`, works out why the
   robot started: `Power-On`, `Brownout`, `Watchdog`, `External`, `Software` or
   `High Voltage Detect`. It logs that with the serial number and version.
2. `FUN_9d03bfe4` then calls the main loop body, `FUN_9d02fc38`, which:
   - runs whichever timed jobs are due, from a 15-entry table at `0xA0005160`;
   - calls ten fixed routines, including the Bluetooth receiver.

The log text also shows a startup sequence for the legs: `CE: All Legs Detected`, `All Legs Found
Positions`, then `All Legs Operational`. On a real 1.10 robot, Bluetooth did not appear until all
four legs were fitted (seen once). I found nothing in 2.18 that links the two.

Time is counted at 8 ticks per millisecond (`DAT_a00002bc`). Each timed job has an on/off
flag, next due time, period and function. One of them, at `0x9D01108C`, is the movement
calculation (*inferred* from `SetKinInt`, which sets its period).

Settings, character data, statistics and firmware status are kept in the flash chip.
Settings and statistics come in two copies, A and B, so one can be lost.

## Command handling

`FUN_9d01d7bc` collects Bluetooth data and deals with the module's own `OK+...` replies.
Robot messages go to **`FUN_9d00cb74`**, one large function that:

1. takes the first byte as the ID, or the first two bytes if the first is 254 or 255;
2. logs a short name, such as `MSG: Transform`;
3. unpacks the arguments and passes them to the right part of the robot;
4. writes the reply, or `[129, id]` if it does not know the ID.

It answers an empty or damaged message with `[128]`.

Work is handed over through numbered "set" and "get" functions, one pair per part:

| Part | Set | Get |
|---|---|---|
| Movement (`Engine`) | `FUN_9d019f84` | `FUN_9d021d4c` |
| Body | `FUN_9d02fa00` | `FUN_9d034130` |
| Legs | `FUN_9d02cfec` | `FUN_9d02ae08` |
| Infrared | `FUN_9d0302cc` | `FUN_9d037738` |
| Motion sensor (`IMU`) | `FUN_9d0325b0` | `FUN_9d030a34` |
| Power | `FUN_9d03aca8` | `FUN_9d036458` |
| Add-ons | `FUN_9d03092c` | `FUN_9d039b08` |

Details that help when using the protocol:

- **Transform (6)** stores its three values only for modes 0-4, and only while an internal
  state (`DAT_a00000c0`) is 4. Otherwise it stores zeros, but still sends the normal
  reply, so a reply does not prove the robot will move. I did not trace what sets
  that state.
- **Animation (2)**, the old command, still works in 2.18. It replies `[131, result]`, one
  byte longer than the 1.x app expects.
- **The extra byte** in replies 131, 132 and 220-222 is the result: 0 means refused.
  Animations are refused unless the behaviour is `None` or `Create`.
- **AnimationControls (229)** has actions 2-6 as well as the app's 0 play, 1 pause and
  7 end. 6 reverses the direction; 2-5 appear to step frames and change speed (*inferred*).
- **Twitch (31)** ignores its arguments. It always plays the same small reaction.
- **Streams** are checked in turn, in this order: battery, calibration, compass, joints,
  on-floor, odometry.

## Behaviours

`FUN_9d01b3b4` switches behaviour and logs `CM: Change Behaviour to %s`:

| # | Name | # | Name | # | Name |
|---|---|---|---|---|---|
| 0 | None (normal walking) | 5 | Compliant | 10 | Linear |
| 1 | Idling | 6 | Translations | 11 | Mimic |
| 2 | Looking | 7 | Rotations | 12 | Puppeteer Joint Angle |
| 3 | Reacting | 8 | Swing | 13 | Puppeteer Coordinate |
| 4 | Balancing | 9 | Gyrate | 14 | Create |

- Command 232 takes these numbers directly.
- Command 8 uses its own numbers: 0 Gyrate, 1 Mimic, 2 Linear, 3 None, 4 Puppeteer
  Coordinate, 5 Puppeteer Joint Angle, 6 Create.
- The two Puppeteer behaviours can be entered only from None or Create. Asking for the
  behaviour already in use is also refused.
- Game state 0 chooses Idling if the app has connected, otherwise None. Game state 5
  chooses Create.

## Power

- Battery voltage is measured in steps of 16 mV.
- Current is calculated as `(reading - 512) × 15000 / 512`, so it runs from -15000 to
  about +15000. That is almost certainly **milliamps**, with the sign showing direction
  (*inferred*).
- **Below 9.0 V the battery counts as critical**, and the robot queues an internal event.
  It does not return to normal until a restart. The app's battery meter shows about 14%
  at that voltage.
- Text in 2.13 also mentions a check at startup: `PWR: Battery critical at startup`.

## Head light

`FUN_9d02221c` sets the light mode, and drives three channels together.

| Commands | Leads to |
|---|---|
| 46 colour | `FUN_9d038b70`, one call per channel |
| 230 mode | `FUN_9d02221c` |
| 234 flash | `FUN_9d03c6a0` for the two colours, `FUN_9d03584c` for timing |

In the code I read, 2.18 never checks whether the robot *has* a head light. It would
accept a colour either way, so a normal reply does not prove there is a light.

This matters for our robot, which rejected all four head commands on 1.10 and accepts 46 and
47 on 2.13. **Its head does have a colour light**: the owner saw it change colour on 2.13. So 1.10
rejected the commands even though the light was there, and its ID matches the black 2017 model. Notes supplied
by the owner earlier, with no source given, said V1 heads have no light; on this robot that is wrong.

## When Bluetooth disconnects

On `OK+DIS`, 2.18 turns infrared to listen-only, stops all data streams and runs a handler
that logs `CM: OnDis`. In most states it then (*inferred* from what each call sets):

1. goes to game state 0, behaviour None;
2. stops the motion-sensor calibration;
3. resets the gait to its defaults, clears body movement and ends any animation.

So 2.18 appears to stop by itself when the link drops. **This is untested, and 1.10 may
not do it**, so do not rely on it.

## USB

The code describes a USB device as well as Bluetooth. On a real robot
with 2.13, Windows showed the HID device with ID `04D8:003F`. USB on 2.18 has not been tried, and
**firmware 1.10 behaves differently**: see [HARDWARE.md](HARDWARE.md#the-usb-port).

- All five images contain the same kind of descriptor: a generic HID device named "MekaMon" by
  "Reach Robotics", with 64-byte messages in each direction. In 2.18 its USB ID is `04D8:003F`.
- It says it is self-powered. I found no sign that USB charges the battery.
- In 2.18, `FUN_9d039c68` passes each USB message to the same command handler as Bluetooth
  (`FUN_9d00cb74`), and counts it under `USB Chars/Packets`.
- Command 0xFF02 returns waiting lines from the robot's log.
- **Only 2.18.01 accepts commands over USB.** In 2.13 the USB routine (`FUN_9d02f4e8` in that image)
  asks for one 64-byte message when the port is connected, then never reads it or asks for another. A
  real 2.13 robot did just that: it took one message without replying, and refused the next. In 2.14,
  2.15 and 2.17 I found no USB route to the command handler either.
- In 2.18 a USB message appears to be the bare command, padded to 64 bytes, with no framing or
  checksum. This is untested.

## Commands the app never uses

All are from 2.18 and none was tried. **They are listed for reference, not as
suggestions.** Our robot may reject them or treat them differently.

Avoid these:

| ID | Effect |
|---|---|
| **210** | Loops forever on purpose. The robot stops responding until it restarts |
| **211** / 212 | Turns the movement calculation off / on |
| 213 | Changes how often the movement calculation runs, in ms |
| 239 | Restarts the robot |
| **240** | Restarts it into the bootloader, with no safety check |
| **248** | Writes firmware data, the same as 22 |
| **0xFF13-0xFF1F** | Firmware update for any storage slot |

The library refuses 240, 248, 254 and 255. **It does not refuse 210-213 or 239**, so do
not send those with `raw`.

208 (`CalClear`) also erases the motion-sensor calibration. The app does use that one.

The rest:

| ID | Firmware's name | Purpose |
|---|---|---|
| 200 | | Motion-sensor sample mode |
| 201, 205, 206, 207 | `IDsIMU`, `IDsFlash`, `IDsPot`, `IDsLeg` | Read chip IDs |
| 202, 203, 204, 241 | `prFlash`, `prStats`, `prConfig`, `prChar` | Print data to the log |
| 209, 215, 226 | `PrintOdom` (226) | Print motion-sensor, leg or odometry data |
| 214 | | Puts the head light in error mode |
| 216 / 217 | `SetStatsInt` / `GetStatsInt` | How often statistics are saved, in seconds |
| 223 | `Play` | A fourth form of 220-222 |
| 231 | | Add-on command |
| 233 | `Pause` | Pause or resume movement (*inferred*) |
| 242 | `SetBambi` | **unknown** |
| 243, 244, 245, 246 | `Look`, `Bob`, `Ease`, `Mixing` | Movement styling (*inferred*) |
| 249 | `UploadOut` | **unknown** |
| 253 | `IRDqMsg` | Clears queued infrared messages (*inferred*) |
| 0xFF02 | | Returns waiting log lines |
| 0xFF04 | | Turns the log on or off |
| 0xFF06, 0xFF07 | | Ask for, then read, the Bluetooth name |
| 0xFF0A | | Processor ID |
| 0xFF0C, 0E, 0F, 11, 12 | | One reading of battery, compass, calibration, joints or on-floor |

## Updating

PROTOCOL.md has the [update messages](PROTOCOL.md#firmware-update-group-never-send) and the
storage slots. In the code, `FUN_9d017148` handles every step.

- A sector can be written only after Open, and its number must be below 56.
- Uploads go to the flash chip. The bootloader does the installing, and it is **not in
  this image**, so I cannot say what it checks.
- The robot itself never confirms that a whole image arrived correctly. It relies on the
  app for that.
- I found nothing in 2.18 that goes back to an older version by itself.

One robot was updated from 1.10 to 2.13 over Bluetooth, with its legs left on 1.10. It restarted
and walks on a stand; see [PROTOCOL.md](PROTOCOL.md#firmware-update-group-never-send). With no
1.10 image to return to, a failed or unsuitable update could not be undone.

Lessons from doing it:

- Upload first, read every sector back, and install only if all of them match.
- An upload can stop and resume. The stored sectors survived a power cut.
- **Charge the battery first.** An upload takes 20 minutes or more. A later one, of 2.18.01, was
  stopped after 31 of 54 sectors because the battery ran out. Nothing had been installed, so the
  robot still runs 2.13. Losing power during an install could leave it unable to start.

## Function index

| Address | Purpose |
|---|---|
| `FUN_9d033fa8` | Startup |
| `FUN_9d01c624` | Processor peripherals setup |
| `FUN_9d025014` | Reset reason and startup log line |
| `FUN_9d02fc38` | Main loop body |
| `FUN_9d0374a4`, `FUN_9d0382f4`, `FUN_9d037420` | Timed jobs: switch on or off, set period, remove |
| `FUN_9d008190`, `FUN_9d00f194` | Log a line; format text |
| `FUN_9d01d7bc`, `FUN_9d0275dc` | Bluetooth receive, send |
| `FUN_9d00cb74` | Command handler |
| `FUN_9d038458`, `FUN_9d01e46c`, `FUN_9d03b5ec` | Streams: start or stop, produce, stop all |
| `FUN_9d0355ac` | Transform |
| `FUN_9d035654` | Game state |
| `FUN_9d01b3b4` | Change behaviour |
| `FUN_9d01ebc8` | Set one gait parameter |
| `FUN_9d0395b4`, `FUN_9d035254` | Play an animation |
| `FUN_9d033a38` | Find a stored animation |
| `FUN_9d03b630`, `FUN_9d034720` | On connect, on disconnect |
| `FUN_9d038204`, `FUN_9d03cc04`, `FUN_9d03a920` | Battery state, voltage, current |
| `FUN_9d03ac18` | Queue an internal event |
| `FUN_9d02a6dc` | Build the Bluetooth name and default character |
| `FUN_9d015d64`, `FUN_9d0194b0` | Load settings, print settings |
| `FUN_9d013798`, `FUN_9d01a9f4`, `FUN_9d01c19c` | Messages from the legs |
| `FUN_9d0345a8`, `FUN_9d0210c8`, `FUN_9d01bd08` | Infrared: mode, send, receive |
| `FUN_9d017148` | Firmware update steps |
| `FUN_9d03c490` | Restart into the bootloader |

All 736 decompiled functions are in `decompiled/firmware/firmware_decompiled.c`. Search
for a name above to jump to it.

## Files

In `decompiled/firmware/`:

| File | Contents |
|---|---|
| `V*_as_shipped.bin` | Images exactly as the app carries them |
| `V*_descrambled.bin` | The same images as plain code |
| `firmware_decompiled.c` | 2.18.01 as C |
| `strings.txt` | Text found in 2.18.01 |
| `ghidra/` | Ghidra project |

## Not worked out

- Anything specific to 1.10, including why it rejects the head commands and what it does
  when the link drops.
- The bootloader, and the programs in the legs.
- The walking mathematics, and the real mechanical limits of the joints.
- What sets the internal state that lets Transform through.
- 242, 249, 0xFF03, 0xFF05, 0xFF08, 0xFF0B and 0xFF0D.
