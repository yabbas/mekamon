# MekaMon hardware

Contents: [what the photos show](#what-the-photos-show) ·
[battery and new packs](#battery-and-building-a-new-pack) · [USB port](#the-usb-port) ·
[Raspberry Pi module](#the-planned-raspberry-pi-module) · [leg photos](#leg)

Photos of an opened MekaMon Berserker, from the public FCC filing
[2ALOYAA](https://fccid.io/2ALOYAA/Internal-Photos/Internal-Photos-3479816) (dated July 2017).
All 23 photos are here unaltered, with the
[original PDF](images/fcc-2ALOYAA/internal-photos.pdf).

A second filing, [2ALOYAB](https://fccid.io/2ALOYAB/Internal-Photos/Internal-Photos-3605308)
(October 2017, "MekaMon Berserker BLK USA"), has 24 photos. All are in
[images/fcc-2ALOYAB](images/fcc-2ALOYAB), with its
[PDF](images/fcc-2ALOYAB/internal-photos.pdf). 16 of them, including every leg photo, are the
very same files as in the first filing. The [8 new ones](#new-in-the-second-filing) are at the
end.

These are the units sent for testing. Yours may differ. For how the leg is wired and
controlled, see [LEGS.md](LEGS.md).

## What the photos show

*Read* means the marking is legible. *Inferred* means I worked it out from position, wiring or
the firmware.

| Part | Where | How sure |
|---|---|---|
| PIC32MX250F256L processor (256 KB flash) | Body, U1 | Read. The firmware image fits its memory |
| 26F032B 4 MB flash chip | Body, U6 | Read. Same chip the firmware checks for |
| Four small 8-pin chips, one near each leg connector | Body, U8-U11 | Position read; **hip motor drivers** is *inferred* |
| `ICSP` programming header, 5 holes | Body, above the board number | Read |
| "shhh secret connector", 5 holes | Body, beside the Bluetooth module | Read; purpose **unknown** |
| Bluetooth module WYN822BLE with a Nordic nRF51822 chip | Body | Read, from photo 4-1 of the second filing |
| DRV8833 dual motor driver | Leg, U2 | Read. Two motors: thigh and knee |
| 20-pin chip, marking not legible | Leg, U3 | The leg's PIC is *inferred* |
| `B10K` position sensors: 10K, linear | Leg, one per joint | Read |
| Battery: 11.1 V, 1200 mAh, 12.6 V charge limit | Battery | Read |
| `+6V`, `GND_P`, `BAT+`, `EN`, `GND_S` | Power and USB board | Read. The body is fed 6 V |

Board numbers: body 80-MEKAMON-4-01, leg 80-MEKAMON-4-02, power 80-MEKAMON-4-14 (2017-05-25).

### The body's ICSP header may give you firmware 1.10

ICSP is Microchip's programming connection. A Microchip programmer that supports the PIC32MX
might **read** the body's program through it, which would recover the 1.10 firmware we have not
found. No way to read it over Bluetooth or USB is known: 1.10 rejects command 202, which prints
flash sectors in 2.18. ICSP fails if read protection is on. Whether it is on is **unknown**, and so is the pin
order: trace it first. Use the programmer's read function only. **Never erase or program**: that
would destroy that robot's copy. It has to be a robot that still runs 1.10: the one we tested has
since been updated to 2.13.

### Battery, and building a new pack

The original battery is marked 11.1 V, 1200 mAh, with a 12.6 V charge limit. That is three
lithium-ion cells in series (3S).

What we measured on one robot:

| | |
|---|---|
| Highest current logged on 1.10 | about 9 A (`Peak: 9111mA`) |
| Standing still | usually 0.1 to 0.6 A |
| Firmware treats as critical | below 9.0 V (2.18 code) |
| Homemade 3S pack running out | 9.6 V to 5.9 V within about 13 minutes |

**Near the end the voltage falls very quickly.** Stop at about 10 V, and never start a firmware
install on a low battery. It was not tested whether USB charges the battery, and no sign of it was
found.

**Suggested parts. This pack has not been built or tested yet.**

| Part | What to look for |
|---|---|
| 3 identical new cells | Brand-name 18650 lithium-ion rated 10 A or more, such as Samsung 25R or Molicel P26A. Buy them together, with tabs welded on |
| Protection board (BMS) | 3S, 12.6 V, lithium-ion, 20-25 A, **balance** version |
| USB-C charger module | IP2326 chip, set to **3S / 12.6 V**. Gives up to about 15 W, so a 2500 mAh pack takes roughly 3 hours |
| Fuse | 15 A, in the `P+` wire |

Wiring:

1. Cells in series to `B-`, `B1`, `B2` and `B+` on the BMS, following its own diagram.
2. Robot to `P-` and `P+`, through the fuse.
3. Charger output to the same `P-` and `P+`.

Safety:

- Before connecting the charger to the pack, check with a multimeter that it gives 12.6 V and not
  8.4 V.
- Do not solder directly to cells: the heat damages them. Have tabs spot-welded.
- Take the pack out of the robot to charge it, and stay nearby.
- Do not charge a pack that has been run down to about 6 V, even if it seems to recover. Recycle it.
- Check the label, not just the size. Cells marked `ER` are not rechargeable and can catch fire if
  charged. LiFePO4 cells (3.2 V) need a different charger and BMS, and three give too little voltage.
- A BMS is a last resort, not a fuel gauge. Many cut off only at 2.3 to 3.0 V per cell.
- TP4056 boards charge one cell only. A plain USB-C "trigger" board does not control charging.

Sources disagree on whether the IP2326 balances three cells, which is why the BMS should be a balance
version: [module notes](https://done.land/components/power/powersupplies/battery/chargers/charge/powermanagementics/ip2326/),
[LaskaKit charger](https://laskakit.cz/en/la123029), [a 3S 25 A BMS](https://robu.in/?p=43646).

### The USB port

The power board has a micro-USB socket (J1, photo 5-1), hidden behind a panel on the finished
robot. What it does depends on the firmware.

**Firmware 1.10**, tested on a real robot on 26 December 2026: Windows shows a serial port with
USB ID `04D8:000A`, named "Mekamon". It needs no special driver. The robot sends plain text, with
nothing sent to it first. USB and Bluetooth work at the same time.

At power-on it sends one line with the serial number, ending `RESET (Power-On)`. After that, a
status line arrives about twice a second:

    DIS Motor: 5.7V, Battery: 10.8V, Power: G Peak: 1376mA Motor: 0mA Seq: 189

| Field | Meaning |
|---|---|
| `DIS` / `CON` | Bluetooth disconnected / connected |
| First `Motor` | Motor supply voltage |
| `Battery` | Battery voltage. It dips when the motors work |
| `Power` | `G` in normal use. `L` appeared after the robot sat down by itself. `S` is very probably **sleep**: it appeared with the motor supply at 1.9 V, after a press of the power button and after sitting idle. `F` was also seen in normal use. The others are **unknown** |
| `Peak`, second `Motor` | Highest current so far (*inferred*), and current now |
| `Seq` | Counts the status lines since power-on |

**Sleep:** pressing the front power button leaves the robot still, with two red lights flashing. The
code of 2.13 calls this `CM: Button Sleep`. The robot was then absent from Bluetooth scans on both
1.10 and 2.13. With USB plugged in, the PC still sees it.

Other lines appear as things happen, such as `Sit.` and `BLE module: <OK+CON>`. **Commands sent
over Bluetooth are logged too.** Accepted ones have a name, such as `GameState 1`. Ones it rejects
appear only as raw bytes, such as `Bluetooth: <2e 00 ff 00>`.

**The robot reads what is sent to the port**, but no command for it is known. Seven characters were
sent: an empty line, `?`, and a framed firmware version request (`02 0B 0E 00`). None got a reply.
Robot statistic 4 ("serial characters") then went from 0 to 7. Letters and digits have not been
tried, because an unknown one might do something harmful. No sign was found that the port charges the battery.

**Firmware 2.13** appears in Windows as a HID device, `04D8:003F`, with no serial port, on a real
robot. It takes one USB message, ignores it, and accepts no more. 2.14 to 2.18 should also appear as
HID, but only 2.18.01 has code to act on USB messages: see
[FIRMWARE.md](FIRMWARE.md#usb).

### The planned Raspberry Pi module

Reach Robotics' own [ReachEDU Administrator Guide](https://docs.rs-online.com/4aa3/0900766b816f2582.pdf)
(PDF dated June 2019) shows a Raspberry Pi on a black MekaMon, on page 8:

![Raspberry Pi on a MekaMon](images/reachedu-guide/p08-raspberry-pi.jpg)

> The upcoming custom Raspberry Pi module opens the inner workings of MekaMon up to other
> programming languages, giving students free reign over MekaMon's functions.

No sign was found that it ever went on sale. What the photo shows:

![Close-up of the Raspberry Pi](images/reachedu-guide/p08-raspberry-pi-closeup.jpg)

- The board looks like a Raspberry Pi Zero, in a white mount that sits around the head.
- One USB cable is plugged into the Pi. It is in the second port from the camera connector, which on
  a Pi Zero is the data port and not the power-only one. That suggests the Pi talked to the robot
  over USB (*inferred*: the other end of the cable is out of the picture). Of the firmware we have,
  only 2.18.01 could do that.
- A small board with a lit yellow light is on the far end of the Pi's pins. Its purpose is **unknown**.
- The head is lit blue. The black robot we tested has a colour light too, which works on 2.13.

Photo: Reach Robotics. The close-up is an enlarged crop of the same photo.

## Leg

The numbers are the PDF page, then the photo on that page.

**5-2: leg opened.** A motor and a position sensor at each end, the control board between them.

![Leg opened](images/fcc-2ALOYAA/p05-2.jpg)

**6-1: leg board, front.** U3 on the left, DRV8833 (U2) in the middle, four-wire cable to the
body at P6, three-wire add-on cable at P5.

![Leg board front](images/fcc-2ALOYAA/p06-1.jpg)

**6-2: leg board, back.** The bare gold pads are test points. Some may be for programming.

![Leg board back](images/fcc-2ALOYAA/p06-2.jpg)

**7-1, 7-2: position sensor (potentiometer), both sides.**

![Position sensor back](images/fcc-2ALOYAA/p07-1.jpg)
![Position sensor front](images/fcc-2ALOYAA/p07-2.jpg)

**8-1, 8-2: three-contact board on the leg**, marked `+` and `-`. It matches the three-wire
cable at P5, so it is the add-on connector (*inferred*).

![Add-on contacts, solder side](images/fcc-2ALOYAA/p08-1.jpg)
![Add-on contacts, contact side](images/fcc-2ALOYAA/p08-2.jpg)

**12-1: motor with its small board.**

![Leg motor](images/fcc-2ALOYAA/p12-1.jpg)

## Body

**1-1, 1-2: body, battery and shell.**

![Body and battery](images/fcc-2ALOYAA/p01-1.jpg)
![Shell opened](images/fcc-2ALOYAA/p01-2.jpg)

**2-1: main board, first side.** Flash chip, `ICSP` header, four 10-pin leg connectors,
infrared parts on the corners.

![Main board first side](images/fcc-2ALOYAA/p02-1.jpg)

**2-2, 3-1: main board, second side**, with and without the Bluetooth module.

![Main board second side](images/fcc-2ALOYAA/p02-2.jpg)
![Main board, Bluetooth removed](images/fcc-2ALOYAA/p03-1.jpg)

**3-2, 4-1: Bluetooth module.** "ANT" marks the aerial.

![Bluetooth module](images/fcc-2ALOYAA/p03-2.jpg)
![Bluetooth module aerial](images/fcc-2ALOYAA/p04-1.jpg)

**4-2, 5-1: power and USB board.**

![Power board first side](images/fcc-2ALOYAA/p04-2.jpg)
![Power board second side](images/fcc-2ALOYAA/p05-1.jpg)

## Lights and add-ons

**9-1, 9-2: light board**, with connections marked R, G and B.

![Light board front](images/fcc-2ALOYAA/p09-1.jpg)
![Light board back](images/fcc-2ALOYAA/p09-2.jpg)

**10-1, 10-2: an add-on and its board**: three contacts, three LEDs and one small chip.

![Add-on opened](images/fcc-2ALOYAA/p10-1.jpg)
![Add-on board](images/fcc-2ALOYAA/p10-2.jpg)

**11-1, 11-2: three add-on connectors in the body shell.** With one on each leg, that makes the
seven add-on positions the firmware knows about.

![Body add-on connectors](images/fcc-2ALOYAA/p11-1.jpg)
![Body add-on connectors fitted](images/fcc-2ALOYAA/p11-2.jpg)

## New in the second filing

These are smaller, 640 x 480. The main visible difference is a white wire on the Bluetooth
module.

**1-1, 1-2: body and battery label.**

![Body and battery](images/fcc-2ALOYAB/p01-1.jpg)
![Battery label](images/fcc-2ALOYAB/p01-2.jpg)

**2-1 to 3-2: main board.**

![Shell opened](images/fcc-2ALOYAB/p02-1.jpg)
![Main board first side](images/fcc-2ALOYAB/p02-2.jpg)
![Main board second side](images/fcc-2ALOYAB/p03-1.jpg)
![Main board, Bluetooth removed](images/fcc-2ALOYAB/p03-2.jpg)

**4-1, 4-2: Bluetooth module with the wire, probably an aerial.**

![Bluetooth module](images/fcc-2ALOYAB/p04-1.jpg)
![Bluetooth module back](images/fcc-2ALOYAB/p04-2.jpg)
