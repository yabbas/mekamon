# MekaMon legs: wiring, messages and bootloader

How the body talks to a leg, read from body firmware 2.18.01, and how the leg is built, from
the photos in [HARDWARE.md](HARDWARE.md).

**How far to trust this:** nothing here has been tried on a leg. The messages come from the
body's side only; the program inside the leg has not been found. *Inferred* marks weaker
conclusions.
Multi-byte fields are described from the code that builds or unpacks them.

## What is in a leg

- **An 8-bit Microchip PIC**, probably a PIC16F1 type with 8K words of program memory
  (*inferred* from its bootloader commands, the program address range and the reset flags it
  reports). The bootloader can report the exact chip ID. In the photos it is probably U3, a
  20-pin chip whose marking cannot be read.
- **A DRV8833 motor driver** (U2, marking legible). It drives two motors, which fits: thigh and
  knee.
- **A 10K linear potentiometer** (`B10K`) at each of those two joints, measuring its position.
- **The PIC controls the thigh and knee.** The body sends it target positions, and it sends
  positions back.
- **The body drives the hip itself**: it reads the hip position sensor on an analogue input,
  runs the control loop and outputs PWM, direction and enable signals. To reuse a leg you must
  supply a hip motor driver and control loop. There is no third driver on the leg board; the
  four small chips beside the body's leg connectors are probably the hip drivers (*inferred*).
- An optional add-on, which the body reaches through the PIC. It has three contacts: `+`, `-`
  and one data wire (*inferred*), on P5.

![Leg board front](images/fcc-2ALOYAA/p06-1.jpg)

## Serial link

- One serial port per leg, **19200 baud, 8 data bits, no parity, 1 stop bit**, normal polarity.
  (The baud rate assumes the 40 MHz clock that the firmware's own code states.)
- The body has separate send and receive lines. See the connector below.

| Leg | Body UART | Leg detect (high = present) | Leg power (high = on) | Hip enable | Hip direction |
|---|---|---|---|---|---|
| Front right (0) | U1 | RG14 | RG12 | RA7 | RA6 |
| Back right (1) | U5 | RC14 | RD3 | RC13 | RD13 |
| Back left (2) | U2 | RB4 | RB7 | RB5 | RE9 |
| Front left (3) | U3 | RC1 | RG15 | RC2 | RC4 |

These are pins of the body's PIC32, useful for tracing the board.

### Leg connector

Alexander Watson opened a leg in 2019 and published a
[hand-drawn wiring map](https://medium.com/@zredlined/making-my-own-spot-mini-edfa09a7e55c)
of its 10-pin plug. The pin numbers and wire colours are his. The uses are *inferred* by
combining his map, the photos and the firmware.

| Pin | Wire | Goes to | Probable use |
|---|---|---|---|
| 1 | Red | Leg board, P6 | Leg power +, probably 6 V |
| 7 | Black | Leg board, P6 | Ground |
| 5 | White | Leg board, P6 | Serial, one direction |
| 8 | Green | Leg board, P6 | Serial, the other direction |
| 2 | Red | Hip motor | Hip motor (PWM) |
| 3 | Black | Hip motor | Hip motor (PWM) |
| 4 | Orange | Hip position sensor | Sensor: supply, ground or signal |
| 9 | Pink | Hip position sensor | Sensor: supply, ground or signal |
| 10 | Brown | Hip position sensor | Sensor: supply, ground or signal |
| 6 | none | | Unused |

- **Why this fits:** the photos show the same red, black, white and green wires on P6. The
  firmware needs exactly these nine lines: two for power, two for serial, two for the hip motor
  and three for the hip sensor.
- **Where it differs from the article:** he took the control lines for I2C or SPI and counted
  three power pairs. The firmware shows ordinary serial, and only one pair powers the leg.
- **Numbering:** looking into the leg's plug, 1-5 run left to right along the bottom and 6-10
  along the top. The body's connector is a mirror image. He gives the pin spacing as 1 mm.
- **Still to measure:** the supply voltage, the serial voltage (3.3 V or 5 V), which of white
  and green sends, and the three hip sensor wires. Check every pin against your own leg before
  powering it.

To drive only the thigh and knee you should need just pins 1, 5, 7 and 8.

## Normal messages

    FE  type  payload...  checksum  FF

- Checksum = (type + payload bytes) AND 0x7F.
- Every byte between FE and FF is below 0x80, so numbers are split into 7-bit pieces, lowest
  first. A 10-bit position is `value & 7F`, then `value >> 7`. A 32-bit number takes 5 bytes.

### Body to leg

| Type | Payload | Meaning | Whole message |
|---|---|---|---|
| `E` | | Motors on (*inferred*) | `FE 45 45 FF` |
| `D` | | Motors off, leg limp (*inferred*) | `FE 44 44 FF` |
| `b` | | Ask for positions | `FE 62 62 FF` |
| `Y` | thigh (2), knee (2) | Set targets, reply with positions. Leg version 1.10 or later | `FE 59 10 05 55 05 48 FF` = thigh 656, knee 725 |
| `B` | thigh (2), knee (2) | Set targets, reply is only `c`. Older legs | |
| `s` | index 0-8 | Read one statistic | `FE 73 00 73 FF` |
| `h`, `X` | index 0-7 | Read 8 bytes of a 64-byte block; contents **unknown** | |
| `S` | one byte | Pass a byte to the add-on (*inferred*) | |
| `O` | | Read the add-on's identity (*inferred*) | `FE 4F 4F FF` |
| `A`, then `R` | | Restart into the bootloader for an update (*inferred*) | `FE 41 41 FF`, `FE 52 52 FF` |

### Leg to body

"Length" counts type, payload and checksum. The body rejects any other length.

| Type | Length | Payload |
|---|---|---|
| `H` | 17 | Sent when the leg program starts: version minor, version major, chip ID (2, *inferred*), serial (5), type (3), variant (2), reset flags (1) |
| `w` | 17 | Same as `H` |
| `b`, `y` | 6 | thigh (2), knee (2) |
| `c` | 2 | Nothing: acknowledges `B` |
| `s` | 8 | index, value (5) |
| `h`, `X` | 13 | index, two 32-bit values (5 + 5) |
| `f` | 3 | `06` = accepted: answer to `S` |
| `o` | 12 | Add-on serial (5), type (3), variant (2) |

Statistics: 0 knee distance, 1 thigh distance, 2 seconds powered, 3 faults, 4 power-ons,
5 watchdog resets, 6 last fault, 7 hip distance, 8 brown-outs.

After more than 20 unanswered messages the body logs `DEAD LEG` and cycles the leg's power.
What a leg does when messages stop is **unknown**.

### Position units

Positions are 10-bit sensor counts, 0-1023, with 512 at the sensor's centre and about 3.075
counts per degree. They are also the app's joint byte times 4.

| Joint | Count from the walking maths' angle | Body's limits | Normal stance |
|---|---|---|---|
| Thigh | 512 + 3.075 × (degrees - 125) | 175-650 | 656 before limiting, so 650 |
| Knee | 512 + 3.075 × (degrees - 55) | 430-820 | 725 |
| Hip (body side) | 512 + 3.075 × (degrees - 52) | 390-820 | 628 |

These are the limits the body applies, not proven mechanical stops.

Hip control in the body: output = 8 × error + 4 × (change in error over 3 samples) by default,
limited to ±1023. The integral gain is 0.

## Bootloader

The body talks to the leg's bootloader with frames that match Microchip's
[8-bit bootloader](https://onlinedocs.microchip.com/oxy/GUID-C6916C91-B44E-4984-8A69-9C06B0E156FD-en-US-2/GUID-7ABA22F1-3E08-4EC8-B2EA-B3E72150A9BD.html):

    55  command  length (2)  key (2)  address (4)  data...

Numbers are lowest byte first. The reply repeats the 10 bytes, then adds data.

| Command | Microchip's name | Used by the body |
|---|---|---|
| 0 | Read Version | yes |
| **1** | **Read Flash** | **no, so it may have been left out of the leg** |
| 2 | Write Flash | yes, 16 bytes at a time, key `55 AA` |
| 3 | Erase Flash | yes, key `55 AA` |
| 4-7 | Read/write EEPROM and configuration | no |
| 8 | Calculate Checksum | yes |
| 9 | Reset Device | yes |

The leg program occupies word addresses 0x0200-0x1F7F: 7552 words, sent as 15104 bytes.
The bootloader is presumably below 0x0200.

### At power-on

1. The body switches the leg's power on and sends Read Version.
2. If the bootloader answers, the body asks for a checksum, then sends Reset.
3. The leg program starts and sends `H`. The body also accepts `H` straight away.
4. The body sends `E` or `D`, then `b` until it gets a position, and starts moving the leg.

So the bootloader appears to be reachable just after every power-on, with no special trick.

## Getting the leg program

No app contains it: only body firmware was found. Three routes, least invasive first:

1. **Ask the bootloader.** Power one leg on the bench, with nothing attached to the motors if
   possible, and send:
   - Read Version: `55 00 00 00 00 00 00 00 00 00`. The 16 bytes after the echo should hold
     the bootloader version, packet size, **chip ID** (bytes 7-8) and page size.
   - Read Flash, 16 bytes from 0x0200: `55 01 10 00 00 00 00 02 00 00`. Data back means the
     whole program can be copied. Status `FF` means the command is not supported.
   - Never send 2, 3, 5 or 7. Erasing or writing would destroy the only copy.
2. **Read the body's flash chip.** The 4 MB SST26VF032B has places for a leg image at
   `0x378000` (main) and `0x2B2000` (backup), stored without scrambling once written, as far
   as the code shows. They are only filled if a leg update was ever sent. The same chip has
   places for body firmware at `0x3BC000` and `0x37C000`, so a full copy might also hold 1.10.
3. **Microchip programmer** on the leg board. The back has bare test pads, and some may be the
   programming pads, but which is **unknown**. This fails if read protection is on.

You may not need the program at all. The messages above are enough to drive the thigh and knee.

## Not worked out

- Exact supply and serial voltages, current, and which serial wire is which.
- The `h` and `X` blocks. They are probably settings or calibration.
- The value the body expects from an erased leg (0xED80) does not match my own sum (0xE280).
- Whether older legs, or body firmware 1.10, use exactly the same messages.
