# MekaMon Python Controller (Hermes v2.3.0)

Pure-Python BLE protocol implementation, async client library, and interactive CLI for discontinued **MekaMon** robots — reverse-engineered from `MekaMon_2.3.0_APKPure.xapk` (which ships 32-bit `armeabi-v7a` binaries only and no longer runs on 64-bit-only Android devices).

See [PROTOCOL.md](PROTOCOL.md) for the complete wire-level specification.

## Installation

```bash
pip install -r requirements.txt
```

The protocol layer (`mekamon.protocol`, `mekamon.enums`) has zero external dependencies; `bleak` is only needed to connect over Bluetooth LE.

## CLI Quick Start

```bash
# 1. Find your MekaMon (make sure it is powered on and not connected elsewhere)
python mekamon_cli.py scan

# 2. Read firmware, Bluetooth version, serial number, leg versions, and battery
python mekamon_cli.py info

# 3. Interactive driving & command console
python mekamon_cli.py drive

# 4. One-off commands
python mekamon_cli.py led --rgb 0 255 128
python mekamon_cli.py led --mode rainbow
python mekamon_cli.py state play
python mekamon_cli.py walk --forward 0.6 --duration 1.5
python mekamon_cli.py monitor
python mekamon_cli.py anim 1
```

Pass `--address <BLE_ADDR>` to skip auto-scanning if you have multiple robots or want faster connects.

## Python Library Example

```python
import asyncio
from mekamon import GameState, HeadMode, MekaMonClient, discover_mekamons

async def main():
    bots = await discover_mekamons(timeout=5.0)
    if not bots:
        print("No MekaMon found")
        return

    async with MekaMonClient(bots[0].address) as bot:
        fw = await bot.get_firmware_version()
        print("Firmware:", fw)

        await bot.start_heartbeat_stream(1000)
        await bot.start_battery_stream(2000)
        await bot.set_head_mode(HeadMode.CUSTOM)
        await bot.set_head_colour(0, 180, 255)
        await bot.set_game_state(GameState.PLAY)

        for _ in range(10):
            await bot.walk(forward=0.5, strafe=0.0, turn=0.0)
            await asyncio.sleep(0.1)
        await bot.stop()

asyncio.run(main())
```

## Running Tests

```bash
python -m unittest discover -s tests -v
```
