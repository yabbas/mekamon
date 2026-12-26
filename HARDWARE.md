# MekaMon hardware photos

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
found. It fails if read protection is on. Whether it is on is **unknown**, and so is the pin
order: trace it first. Use the programmer's read function only. **Never erase or program**: that
would destroy the only copy.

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
