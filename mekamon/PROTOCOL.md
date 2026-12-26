# MekaMon BLE Protocol Specification (Hermes v2.3.0)

Reverse-engineered directly from `MekaMon_2.3.0_APKPure.xapk` (`com.reachrobotics.mekamon`, version `2.3.0`, versionCode `54`).

> **Why the official XAPK does not run on 64-bit-only Android devices:**
> The APK is a Unity IL2CPP (metadata v24.0) build that ships native libraries exclusively for 32-bit `armeabi-v7a` (`libil2cpp.so`, `libunity.so`, etc.) with no `arm64-v8a` binaries.

All UUIDs, opcodes, framing rules, byte layouts, endianness, clamping ranges, and scaling constants below were extracted and verified from `assets/bin/Data/Managed/Metadata/global-metadata.dat` and `lib/armeabi-v7a/libil2cpp.so`.

---

## 1. BLE Transport

MekaMon uses the standard **Nordic UART Service (NUS)** over Bluetooth Low Energy:

| Role | UUID | Properties / Usage |
| --- | --- | --- |
| **Service (NUS)** | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | Primary GATT service |
| **RX Characteristic (Host → Robot)** | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | Written with **Write Without Response** (`withResponse = false`) |
| **TX Characteristic (Robot → Host)** | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | Subscribed via **Notifications** |

### Device Discovery

- `MekaCentral.BluetoothDeviceConnectionInfo.IsValid` requires:
  - non-empty BLE address
  - non-empty advertised name starting with/matching **`MEKA_`**
- `BluetoothManager` reconnect timeout constant: `20.0` seconds.
- Incoming notifications are pushed into a circular byte buffer (`BluetoothReceiveCircularBuffer`) and reassembled into frames delimited by `0x00`.
- All standard control/telemetry packets are 3–16 bytes on the wire and fit inside the default 20-byte BLE ATT payload without fragmentation.

---

## 2. Packet Framing & Checksum

Every message exchanged on the wire uses **COBS (Consistent Overhead Byte Stuffing)** encoding, a 1-byte modular checksum, and a trailing `0x00` delimiter.

### Encoding Pipeline (Host → Robot)

1. Build the **unstuffed payload**:
   ```
   unstuffed = [PacketType, ...payload_bytes]
   ```
2. **COBS-encode** `unstuffed` (`ConsistentOverheadByteStuffing.Encode`, max block = `0xFE` / 254 data bytes):
   ```
   stuffed = cobs_encode(unstuffed)   # contains no 0x00 bytes; length = len(unstuffed) + 1 for len < 254
   ```
   > Because `PacketType` is always non-zero, `stuffed[1]` is always equal to `PacketType`.
3. Compute the **1-byte checksum over the *stuffed* bytes** (`HermesPacket.CalculateChecksum`):
   ```python
   checksum = (sum(stuffed) % 255) + 1   # always in 1..255 (never 0x00)
   ```
4. Append the checksum and a **`0x00` terminator** (`HermesPacket.CreateRequest`):
   ```
   wire_frame = stuffed + bytes([checksum, 0x00])
   ```

### Decoding Pipeline (Robot → Host)

1. Append incoming BLE notification chunks to a byte stream buffer.
2. Skip any leading `0x00` bytes (`OffsetNotOf(0)`).
3. Find the next `0x00` byte (`IndexOf(0)`). Wait if none has arrived yet.
4. Extract `frame = bytes[start .. end]` (inclusive of trailing `0x00`).
5. Validate (`HermesPacket.ProcessResponse`):
   - `len(frame) >= 2`
   - `frame[-1] == 0x00`
   - `frame[-2] == (sum(frame[:-2]) % 255) + 1`
6. Set `stuffed = frame[:-2]`.
7. Read `packet_type = stuffed[1]`, then `unstuffed = cobs_decode(stuffed)`.
8. Verify `unstuffed[0] == packet_type` and parse `unstuffed[1:]`.

### Worked Examples

| Command | Unstuffed Bytes | COBS Stuffed | Checksum | Wire Frame |
| --- | --- | --- | --- | --- |
| `ConnectionEstablished` | `10` | `02 10` | `(0x12 % 255) + 1 = 13` | `02 10 13 00` |
| `KillStreams` | `F7` | `02 F7` | `(0xF9 % 255) + 1 = FA` | `02 F7 FA 00` |
| `HeadColourSet(255, 0, 128)` | `2E FF 00 80` | `03 2E FF 02 80` | `(0x1B2 % 255) + 1 = B4` | `03 2E FF 02 80 B4 00` |
| `GameState(Play, false)` | `07 01 00` | `03 07 01 01` | `(0x0C % 255) + 1 = 0D` | `03 07 01 01 0D 00` |

---

## 3. Endianness Convention

- **Big-endian** is used for almost all multi-byte integers: `SetupBattery`, `SetupCompass`, `SetupHeartbeat`, `SetupIsOnFloor`, `SetupJointAngles`, `SetupOdometry`, `PlayAnimationHold.PauseFrame`, `PlayAnimationLoop.LoopA/BFrame`, `StreamBattery`, `StreamOdometry`, `RobotSerialNumber`, `AddonGet`, `RobotStatisticGet`, `LegStatisticGet`.
- **Exception — Little-endian (`uint16`)** is used for the `Interval` field in:
  - `SetupInfraredRequest` (`0x05`)
  - `InfraredMessageConfig` (`0xFB`)

---

## 4. Core Request Packets (Host → Robot)

All lengths below are **unstuffed** byte counts (including the leading `PacketType` byte).
Wire length is `unstuffed_len + 3` for all packets `< 254` bytes.

### 4.1 Connection, State & Streaming

| Packet | ID | Exp. Resp | Len | Payload Layout (`unstuffed[1..]`) |
| --- | --- | --- | --- | --- |
| `ConnectionEstablished` | `0x10` | `0x91` | 1 | *(none)* |
| `GameState` | `0x07` | `0x85` | 3 | `[state: uint8 (GameStateType), force_defaults: uint8 (0/1)]` |
| `KillStreams` | `0xF7` | `0xF7` | 1 | *(none)* |
| `SetupCompass` | `0x03` | `0x8D` | 3 | `[interval_ms: uint16 BE]` (`0` disables) |
| `SetupInfrared` | `0x05` | `0x89` | 5 | `[beacon_id: uint8, tx_pattern: uint8, interval_ms: uint16 LE]` |
| `SetupBattery` | `0x0A` | `0x8E` | 3 | `[interval_ms: uint16 BE]` |
| `SetupHeartbeat` | `0x11` | `0x92` | 3 | `[interval_ms: uint16 BE]` |
| `SetupJointAngles` | `0x3C` | `0xC2` | 3 | `[interval_ms: uint16 BE]` |
| `SetupIsOnFloor` | `0xDA` | `0xDA` | 3 | `[interval_ms: uint16 BE]` |
| `SetupOdometry` | `0xE3` | `0xE3` | 3 | `[interval_ms: uint16 BE]` |
| `ImuReset` | `0xD0` | `0xD0` | 1 | *(none)* |
| `ClearOdometry` | `0xE1` | `0xE1` | 1 | *(none)* |

### 4.2 Head LEDs

| Packet | ID | Exp. Resp | Len | Payload Layout |
| --- | --- | --- | --- | --- |
| `HeadColourSet` | `0x2E` | `0xB0` | 4 | `[r: uint8, g: uint8, b: uint8]` |
| `HeadColourGet` | `0x2F` | `0xB1` | 1 | *(none)* |
| `HeadModeSet` | `0xE6` | `0xE6` | 2 | `[mode: uint8 (HeadModeType)]` |
| `HeadFlashingSet` | `0xEA` | `0xEA` | 9 | `[pri_r, pri_g, pri_b, sec_r, sec_g, sec_b, ratio: uint8, duration: uint8]` |

### 4.3 Movement, Stance & Motion

| Packet | ID | Exp. Resp | Len | Payload Layout |
| --- | --- | --- | --- | --- |
| `Transform` | `0x06` | `0x06` | 5 | `[mode: uint8 (TransformationMode), axis_a: int8, axis_b: int8, axis_c: int8]` |
| `KinematicStance` | `0x08` | `0x84` | 2 | `[stance: uint8 (KinematicStanceType)]` |
| `KinematicStanceExtended` | `0xE8` | `0xE8` | 2 | `[stance: uint8 (KinematicStanceExtendedType)]` |
| `TakeSteps` | `0xE0` | `0xE0` | 2 | `[step_cycle_count: uint8]` |
| `TriggerLinearMotion` | `0xEE` | `0xEE` | 5 | `[cycles: uint8 (0→1), direction: uint8, range: uint8, speed: uint8]` |
| `Twitch` | `0x1F` | `0x00` | 3 | `[direction: uint8, severity: uint8]` |
| `DirectionalReaction` | `0xED` | `0xED` | 7 | `[dir_x, dir_y, dir_z, rot, decay_rate, decay_threshold]` (see below) |

#### `Transform` (`0x06`) Exact Scaling (from `TransformRequest..ctor`)

`AxisA`, `AxisB`, and `AxisC` are stored as signed two's-complement `int8` (`vcvt.s32.f32`).
`ScaleInput(value, scale)` computes `clamp(value * scale, -128.0, 127.0)`.

| `mode` | Name | `axis_a` | `axis_b` | `axis_c` | Scale |
| --- | --- | --- | --- | --- | --- |
| `0` | `Rotation` | Pitch (`× 70`) | Roll (`× 70`) | Yaw (`× 70`) | `70.0` |
| `1` | `Translation` | X (`× 45`) | Y (`× 45`) | Z (`× 45`) | `45.0` |
| `2` | `CenterPoint` | X (`× 45`) | Y (`× 45`) | Z (`× 45`) | `45.0` |
| `3` | `Walking` | Forward/Back (`× 80`) | Left/Right Strafe (`× 80`) | Turn/Yaw (`× 24`) | Diamond `80.0`, Yaw `24.0` |
| `4` | `DeadReckoning` | Forward (`[-127, 127]`) | Horizontal (`[-127, 127]`) | Rotation deg (`[-127, 127]`) | Direct (`0, 0, 0` stops) |

Note the axis swap inside `TransformRequest.BuildMovementRequest(translation, rotation)`:
`translation.y` (forward/back) is mapped to `AxisA`, `translation.x` (strafe) is mapped to `AxisB`, and `rotation` (turn) is mapped to `AxisC`.

#### `DirectionalReaction` (`0xED`) Ranges

- `dir_x`, `dir_y`, `dir_z`, `rot`: each clamped to `[-80.0, +80.0]`, then `+ 80.0` (encoded as `0..160`).
- `decay_rate`: clamped to `[0, 128]`.
- `decay_threshold`: clamped to `[1, 100]`.

#### `TriggerLinearMotion` (`0xEE`)

- `cycles`: `uint8`; if `0`, encoder forces `1`.
- `direction`: `0 = Forward`, `1 = Backward`.
- `range`: `0 = Full`, `1 = Half`.
- `speed`: `uint8`.

### 4.4 Animations

| Packet | ID | Exp. Resp | Len | Payload Layout |
| --- | --- | --- | --- | --- |
| `PlayAnimation` | `0xDC` | `0xDC` | 6 | `[anim_id, blend_in, blend_out, layering_pct, transform]` |
| `PlayAnimationHold` | `0xDD` | `0xDD` | 9 | `[anim_id, blend_in, blend_out, modify, transform, pause_frame: uint16 BE, pause_timeout]` |
| `PlayAnimationLoop` | `0xDE` | `0xDE` | 10 | `[anim_id, blend_in, blend_out, modify, transform, loop_a: uint16 BE, loop_b: uint16 BE]` |
| `AnimationControls` | `0xE5` | `0xE5` | 2 | `[command: uint8 (AnimationCommandType)]` |

### 4.5 Legs & Gaits

| Packet | ID | Exp. Resp | Len | Payload Layout |
| --- | --- | --- | --- | --- |
| `SetLegJointAngles` | `0x3A` | `0xC0` | 13 | 4 legs (`FL, FR, BL, BR`), each 3 bytes: **`[knee, thigh, hip]`** |
| `SetLegControlPoint` | `0x3B` | `0xC1` | 13 | 4 legs (`FL, FR, BL, BR`), each 3 bytes: `[x, y, z]` |
| `SetLegCompliance` | `0x3D` | `0xC4` | 5 | `[fl, fr, bl, br]` (`uint8` each) |
| `SetLegDamage` | `0xEC` | `0xEC` | 5 | `[fl, fr, bl, br]` (4 leg bytes) |
| `GaitSet` | `0x04` | `0x82` | 4 | `[gait_id, param_type, encoded_value]` |
| `GaitSetAll` | `0x0D` | `0x8F` | 11 | 10 encoded `GaitParameterType` bytes (`0..9`) |
| `GaitGetAll` | `0x0E` | `0x90` | 1 | *(none)* |

> **Important Joint Order:** In both `SetLegJointAngles` (`0x3A`) and `StreamJointAngles` (`0xC3`), the byte order per leg is **`(Knee, Thigh, Hip)`** — *not* `(Hip, Thigh, Knee)`.

### 4.6 Infrared (IR)

| Packet | ID | Exp. Resp | Len | Payload Layout |
| --- | --- | --- | --- | --- |
| `InfraredIntensitySet` | `0x27` | `0xA8` | 2 | `[tx_power: uint8]` |
| `InfraredIntensityGet` | `0x28` | `0xA9` | 1 | *(none)* |
| `InfraredModeSet` | `0xFA` | `0xFA` | 2 | `[mode: uint8 (IRMode)]` |
| `InfraredMessageConfig` | `0xFB` | `0xFB` | 7 | `[message: uint8, tx_pattern: uint8, interval_ms: uint16 LE, num_messages: uint8, return_to_listen: uint8]` |
| `InfraredSendMessageBurst` | `0xFC` | `0xFC` | 4 | `[message: uint8, tx_pattern: uint8, return_to_listen: uint8]` |

### 4.7 Device Info, Versions & Statistics

| Packet | ID | Exp. Resp | Len | Payload Layout |
| --- | --- | --- | --- | --- |
| `AddonGet` | `0x01` | `0x87` | 2 | `[addon_location: uint8]` |
| `RobotFirmwareVersion` | `0x0B` | `0x8A` | 1 | *(none)* |
| `RobotSerialNumber` | `0x22` | `0xA3` | 1 | *(none)* |
| `LegSerialNumber` | `0x23` | `0xA4` | 2 | `[leg_location: uint8]` |
| `AddonSerialNumber` | `0x24` | `0xA5` | 2 | `[addon_location: uint8]` |
| `LegVersion` | `0x25` | `0xA6` | 2 | `[leg_location: uint8]` |
| `RobotStatisticGet` | `0x2B` | `0xAD` | 2 | `[stat_type: uint8 (RobotStatisticType)]` |
| `LegStatisticsTriggerGetAll` | `0x2C` | `0xAE` | 1 | *(none)* |
| `LegStatisticGet` | `0x2D` | `0xAF` | 3 | `[leg_location: uint8, stat_type: uint8 (LegStatisticType)]` |
| `BluetoothVersion` | `0x39` | `0xBF` | 1 | *(none)* |

---

## 5. Response & Telemetry Stream Packets (Robot → Host)

`stuffed_len` is the exact length checked by `Decode()` (after removing checksum and terminator, before COBS decode). `unstuffed_len = stuffed_len - 1`.

| Packet | ID | Stuffed Len | Payload Layout (`unstuffed[1..]`) |
| --- | --- | --- | --- |
| `ChecksumError` | `0x80` | 2 | *(none)* |
| `CommandError` | `0x81` | 2 | *(none)* |
| `StreamBattery` | `0x86` | 6 | `[voltage_mv: uint16 BE, current_ma: uint16 BE]` (`8500–12000 mV` = `0–100%`) |
| `AddonGetDataAck` | `0x87` | 10 | `[addon_loc, hw_type, variant, provenance, serial: uint32 BE]` |
| `StreamInfrared` | `0x88` | — | Legacy IR stream opcode |
| `RobotFirmwareVersionDataAck` | `0x8A` | 4 | `[major: uint8, minor: uint8]` |
| `StreamCompass` | `0x8C` | 3 | `[heading_div2: uint8]` → `degrees = byte * 2` |
| `GaitGetAllDataAck` | `0x90` | 12 | `[10 encoded gait parameter bytes]` |
| `ConnectionEstablishedAck` | `0x91` | 2 | *(none)* |
| `StreamHeartbeat` | `0x93` | 2 | *(none)* |
| `RobotSerialNumberDataAck` | `0xA3` | 9 | `[type: uint16 BE, variant: uint8, serial: uint32 BE]` |
| `LegSerialNumberDataAck` | `0xA4` | 11 | `[leg_loc, is_present, type: uint16 BE, variant: uint8, serial: uint32 BE]` |
| `LegVersionDataAck` | `0xA6` | 8 | `[leg_loc, is_present, fw_major, fw_minor, bl_major, bl_minor]` |
| `InfraredIntensityGetReply` | `0xA9` | 2 | `[tx_power: uint8]` |
| `RobotStatisticGetDataAck` | `0xAD` | 11 | `[stat_type: uint8, value: uint32 BE, serial: uint32 BE]` |
| `LegStatisticGetDataAck` | `0xAF` | 13 | `[leg_loc, is_present, stat_type, value: uint32 BE, serial: uint32 BE]` |
| `HeadColourGetDataAck` | `0xB1` | 5 | `[r: uint8, g: uint8, b: uint8]` |
| `EnterSleepAck` | `0xBB` | 2 | *(none)* |
| `ExitSleepAck` | `0xBC` | 2 | *(none)* |
| `BluetoothVersionDataAck` | `0xBF` | 3 | `[version: uint8]` |
| `StreamJointAngles` | `0xC3` | 14 | 4 legs (`FL, FR, BL, BR`), each **`[knee, thigh, hip]`** (`uint8`) |
| `InfraredPacketReceived` | `0xC6` | 11 | `[mode, front_a1, front_a2, right_a1, right_a2, back_a1, back_a2, left_a1, left_a2]` |
| `StreamIsOnFloor` | `0xDB` | 3 | `[is_on_floor: uint8 (1 = true)]` |
| `StreamOdometry` | `0xE4` | 9 | `[fwd_mm: int16 BE, right_mm: int16 BE, heading_deg: int16 BE, is_walking: uint8]` |

### Simple Acknowledge-Only Responses (no extra payload)

`GaitSetAck (0x82)`, `AnimationAck (0x83)`, `KinematicStanceAck (0x84)`, `GameStateAck (0x85)`, `SetupInfraredAck (0x89)`, `SetupCompassAck (0x8D)`, `SetupBatteryAck (0x8E)`, `GaitSetAllAck (0x8F)`, `SetupHeartbeatAck (0x92)`, `LegStatisticsTriggerGetAllAck (0xAE)`, `HeadColourSetAck (0xB0)`, `SetLegJointAnglesDataAck (0xC0)`, `SetLegControlPointDataAck (0xC1)`, `SetupJointAnglesAck (0xC2)`, `SetLegComplianceAck (0xC4)`, `InfraredIntensitySetAck (0xA8)`, plus echoed opcodes (`0x06`, `0xD0`, `0xDA`, `0xDC`, `0xDD`, `0xDE`, `0xE0`, `0xE1`, `0xE3`, `0xE5`, `0xE6`, `0xE8`, `0xEA`, `0xEC`, `0xED`, `0xEE`, `0xF7`, `0xFA`, `0xFB`, `0xFC`).

---

## 6. Enumerations

### `GameStateType`
| Value | Name |
| --- | --- |
| 0 | `Idle` |
| 1 | `Play` |
| 2 | `Sleep` |
| 3 | `Passive` |
| 5 | `GameCreate` |

### `HeadModeType`
| Value | Name |
| --- | --- |
| 0 | `Sleep` |
| 1 | `Normal` |
| 2 | `Custom` |
| 3 | `Rainbow` |
| 4 | `Error` |
| 5 | `Snooze` |
| 6 | `Flashing` |

### `TransformationMode`
| Value | Name |
| --- | --- |
| 0 | `Rotation` |
| 1 | `Translation` |
| 2 | `CenterPoint` |
| 3 | `Walking` |
| 4 | `DeadReckoning` |

### `KinematicStanceType`
| Value | Name |
| --- | --- |
| 0 | `Gyrate` |
| 1 | `Mimic` |
| 2 | `Linear` |
| 3 | `Kinematic` |
| 4 | `LegControlPoint` |
| 5 | `LegJointAngles` |
| 6 | `Create` |

### `KinematicStanceExtendedType`
| Value | Name |
| --- | --- |
| 0 | `None` |
| 1 | `Unknown1` |
| 7 | `BodyTilt` |

### `AnimationCommandType` / `AnimationTransformType`
- `AnimationCommandType`: `0 = Play`, `1 = Pause`, `7 = End`
- `AnimationTransformType`: `0 = NoTransform`, `1 = MirrorLeftRight`, `2 = MirrorFrontBack`, `3 = Rotate90CCW`, `4 = Rotate180CCW`, `5 = Rotate270CCW`

### `LegLocation` / `AddonLocation` / `HardwareType` / `ProvenanceType`
- `LegLocation`: `0 = FrontLeft`, `1 = FrontRight`, `2 = BackLeft`, `3 = BackRight`, `4 = None`
- `AddonLocation`: `0 = FrontLeft`, `1 = FrontRight`, `2 = BackLeft`, `3 = BackRight`, `4 = LeftShoulder`, `5 = RightShoulder`, `6 = Back`, `7 = None`
- `HardwareType`: `0 = None`, `1 = MainBody`, `2 = Leg`, `3 = BasicShield`, `4 = FuryRifle`
- `ProvenanceType`: `0 = None`, `1 = Unserialised`, `2 = Factory`, `3 = Custom`

### `GaitParameterType` / `GaitType`
- `GaitParameterType`: `0 = StanceAngle`, `1 = StanceDistance`, `2 = WalkingSpeed`, `3 = StepDuration`, `4 = StepShift`, `5 = StepHeight`, `6 = GaitType`, `7 = BodyHeight`, `8 = CrankRandomness`, `9 = StanceRandomness`
- `GaitType`: `2 = Trot`, `4 = Crawl`

### `IRMode` / `InfraredTransmitPatternFlag` / `RobotSensorLocation`
- `IRMode`: `0 = Off`, `1 = Beacon`, `2 = Message`, `3 = MessageListenOnly`
- `InfraredTransmitPatternFlag` (bitmask): `0 = None`, `1 = Front`, `2 = Right`, `4 = Back`, `8 = Left`, `15 = All`
- `RobotSensorLocation`: `0 = Front`, `1 = Right`, `2 = Back`, `3 = Left`, `5 = NotSet`, `255 = Any`

### `RobotStatisticType` / `LegStatisticType`
- `RobotStatisticType`: `0 = PowerOnSeconds`, `1 = BluetoothPacketCount`, `2 = BluetoothByteCount`, `3 = BluetoothBadPacketCount`, `4 = SerialCharactersCount`, `5 = GameAnimationCount`, `6 = IdleAnimationCount`, `7 = InfraredPacketCount`, `8 = PowerupCycleCount`, `9 = WatchdogCount`, `10 = BluetoothConnectionCount`, `11 = BluetoothDisconnectionCount`, `12 = LegRecoveryCount`, `13 = None`
- `LegStatisticType`: `0 = KneeDistance`, `1 = ThighDistance`, `2 = PowerOnSeconds`, `3 = FaultCount`, `4 = PowerupCycleCount`, `5 = WatchdogCount`, `6 = LastFault`, `7 = HipDistance`, `8 = NumberOfBrownouts`, `9 = None`

---

## 7. Complete `PacketType` Opcode Index

For completeness, firmware update (`0x12–0x21`, `0x95–0xA2`) and IMU calibration (`0x30–0x38`, `0xB2–0xBE`) opcodes are listed below (intentionally omitted from the Python controller for safety):

- **Core / Motion / LEDs**: `0x00` Unknown, `0x01` AddonGet, `0x04` GaitSet, `0x06` Transform, `0x07` GameState, `0x08` KinematicStance, `0x09` AnimationComponent, `0x0B` RobotFirmwareVersion, `0x0D` GaitSetAll, `0x0E` GaitGetAll, `0x10` ConnectionEstablished, `0x1F` Twitch, `0x22` RobotSerialNumber, `0x23` LegSerialNumber, `0x24` AddonSerialNumber, `0x25` LegVersion, `0x27` InfraredIntensitySet, `0x28` InfraredIntensityGet, `0x2B` RobotStatisticGet, `0x2C` LegStatisticsTriggerGetAll, `0x2D` LegStatisticGet, `0x2E` HeadColourSet, `0x2F` HeadColourGet, `0x39` BluetoothVersion, `0x3A` SetLegJointAngles, `0x3B` SetLegControlPoint, `0x3D` SetLegCompliance
- **Streams Setup**: `0x03` SetupCompass, `0x05` SetupInfrared, `0x0A` SetupBattery, `0x11` SetupHeartbeat, `0x3C` SetupJointAngles, `0xDA` SetupIsOnFloor, `0xE3` SetupOdometry
- **Extended Control**: `0xC7` EventEducational, `0xD0` ImuReset, `0xDC` PlayAnimation, `0xDD` PlayAnimationHold, `0xDE` PlayAnimationLoop, `0xE0` TakeSteps, `0xE1` ClearOdometry, `0xE5` AnimationControls, `0xE6` HeadModeSet, `0xE8` KinematicStanceExtended, `0xEA` HeadFlashingSet, `0xEC` SetLegDamage, `0xED` DirectionalReaction, `0xEE` TriggerLinearMotion, `0xF7` KillStreams, `0xFA` InfraredModeSet, `0xFB` InfraredMessageConfig, `0xFC` InfraredSendMessageBurst
- **Firmware Update Requests**: `0x12` FirmwareStatus, `0x13` FirmwareOpen, `0x14` FirmwareClose, `0x15` FirmwareSectorOpen, `0x16` FirmwareStreamData, `0x17` FirmwareSectorClose, `0x18` FirmwareSectorCheck, `0x19` FirmwareAbandon, `0x1C` FirmwareValid, `0x1D` FirmwareSectorVerify, `0x1E` FirmwareSectorReject, `0x20` FirmwareForceBootload, `0x21` FirmwareSoftReset
- **IMU Calibration Requests**: `0x30` ImuCalibrationStartStatic, `0x31` ImuCalibrationStopStatic, `0x32` ImuCalibrationStartCompass, `0x33` ImuCalibrationStopCompass, `0x34` ImuCalibrationSetupCompass, `0x35` ImuCalibrationIsCalibrated, `0x36` ImuCalibrationSetInclination, `0x37` ImuCalibrationSetDeclination, `0x38` ImuCalibrationSetupStatic
- **Responses & Streams**: `0x80` ChecksumError, `0x81` CommandError, `0x82` GaitSetAck, `0x83` AnimationAck, `0x84` KinematicStanceAck, `0x85` GameStateAck, `0x86` StreamBattery, `0x87` AddonGetDataAck, `0x88` StreamInfrared, `0x89` SetupInfraredAck, `0x8A` RobotFirmwareVersionDataAck, `0x8C` StreamCompass, `0x8D` SetupCompassAck, `0x8E` SetupBatteryAck, `0x8F` GaitSetAllAck, `0x90` GaitGetAllDataAck, `0x91` ConnectionEstablishedAck, `0x92` SetupHeartbeatAck, `0x93` StreamHeartbeat, `0x95–0xA2` FirmwareDataAcks, `0xA3` RobotSerialNumberDataAck, `0xA4` LegSerialNumberDataAck, `0xA5` AddonSerialNumberDataAck, `0xA6` LegVersionDataAck, `0xA8` InfraredIntensitySetAck, `0xA9` InfraredIntensityGetReply, `0xAD` RobotStatisticGetDataAck, `0xAE` LegStatisticsTriggerGetAllAck, `0xAF` LegStatisticGetDataAck, `0xB0` HeadColourSetAck, `0xB1` HeadColourGetDataAck, `0xB2–0xBE` ImuCalibrationAcks/Streams (`0xB6` CompassStream, `0xBE` StaticStream), `0xBB` EnterSleepAck, `0xBC` ExitSleepAck, `0xBF` BluetoothVersionDataAck, `0xC0` SetLegJointAnglesDataAck, `0xC1` SetLegControlPointDataAck, `0xC2` SetupJointAnglesAck, `0xC3` StreamJointAngles, `0xC4` SetLegComplianceAck, `0xC6` InfraredPacketReceived, `0xDB` StreamIsOnFloor, `0xE4` StreamOdometry

---

## 8. Recommended Connection Lifecycle

1. Scan for BLE devices whose advertised name starts with `MEKA_` (or advertising service `6e400001-b5a3-f393-e0a9-e50e24dcca9e`).
2. Connect and subscribe to notifications on TX (`6e400003-b5a3-f393-e0a9-e50e24dcca9e`).
3. Send `ConnectionEstablished` (`02 10 13 00`) and wait for `0x91`.
4. Query firmware/BT/serial (`0x0B`, `0x39`, `0x22`).
5. Enable heartbeat (`SetupHeartbeat(1000)`) and battery telemetry (`SetupBattery(2000)`).
6. Switch state to `GameState(Play, False)` to stand up and accept motion commands.
7. Send `Transform(Walking, fwd, strafe, yaw)` at ~10–20 Hz while driving, and send `Transform(Walking, 0, 0, 0)` when idle.
8. On disconnect/exit: send `KillStreams` (`0xF7`) and optionally `GameState(Idle)` or `GameState(Sleep)`.
