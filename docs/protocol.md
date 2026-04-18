# Levoit Classic 200S MCU UART Protocol

## Purpose

This document describes the UART protocol between the ESP32 module and the
local humidifier MCU in the Levoit Classic 200S.

It is written as an implementation handoff for replacement firmware that needs
to talk to the embedded MCU directly.

The intended replacement firmware should be able to:

- query and track current MCU state
- control power, display, mist level, target humidity, and auto mode
- detect out-of-water status
- read current humidity and temperature
- understand the current operating mode
- react to local front-panel and Wi-Fi button behavior

This document is based on:

- Ghidra analysis of `fw/split/ota_1.elf`
- live UART captures in `tools/mcu_uart_lab/`
- correlation against the product manual

## Scope And Confidence

The core transport and status protocol are understood well enough to implement
replacement firmware.

High-confidence areas:

- UART physical link and framing
- checksum and ACK structure
- `0x4011` status query
- `0x4012` asynchronous status update
- power, display, target humidity, auto-mode, and Wi-Fi LED commands
- current humidity and current temperature fields
- `water_lacking` behavior
- mode reporting

Medium-confidence areas:

- exact semantics of the MCU `auto_stop` bit in product UX terms
- exact raw values to transmit for the middle manual mist level
- some Wi-Fi LED behavior names

Provisional areas:

- status byte `4`, logged by the ESP32 firmware only as `container: %d`
- status byte `8`, referred to here as `fog_status`
- the exact MCU-side meaning of the fixed `0x09 0x05 0x01` bytes inside
  opcode `0x4010`

Where a field is provisional, this document says so explicitly.

## System Summary

The original product architecture has three relevant layers:

- the front-panel MCU, which owns sensors, local buttons, and actuators
- the ESP32, which handles cloud, app, and higher-level state logic
- a UART link between them

For a replacement controller, the practical model is:

- the MCU owns the actual humidifier hardware
- the host controller sends commands over UART
- the MCU reports current status and local button-driven state changes

There is no evidence of an authentication or session-open handshake.

The original ESP32 initializes the UART handlers and then immediately sends
`0x4011` to query MCU status.

## Physical UART Link

Recovered from Ghidra:

- original ESP32 side uses `UART1`
- `GPIO16` is ESP32 `RX`
- `GPIO17` is ESP32 `TX`
- baud rate is `9600`

Relevant Ghidra anchors:

- `vesync_uart_tl_init` at `0x401836b4`
- `vhal_uart_init` at `0x401c4b38`

Working live-tool settings that successfully communicated with the MCU:

- `9600 baud`
- `8N1`
- no flow control

## Protocol Layers

The wire protocol has two layers:

1. a transport frame
2. an application payload carried inside that frame

### Transport Frame Format

Each frame is:

| Offset | Size | Name | Notes |
| --- | --- | --- | --- |
| `0` | 1 | sync | always `0xa5` |
| `1` | 1 | flags | transport flags |
| `2` | 1 | sequence | matched by ACK |
| `3` | 1 | payload length low | little-endian |
| `4` | 1 | payload length high | little-endian |
| `5` | 1 | checksum | chosen so full-frame low-byte sum is `0xff` |
| `6..` | `len` | application payload | see below |

### Transport Flags

Recovered meanings:

- low nibble must equal `0x02`
- `0x10`: ACK-class frame
- `0x20`: ACK requested
- `0x40`: ACK error

Observed useful combinations:

- `0x02`: data frame, no ACK requested
- `0x22`: data frame, ACK requested
- `0x12`: ACK-class frame
- `0x52`: ACK-class error frame

### Transport Checksum

The checksum is selected so that the low byte of the sum of:

- sync
- flags
- sequence
- length low
- length high
- checksum
- all payload bytes

equals `0xff`.

Equivalent formula:

```text
checksum = (
  0xff - ((sync + flags + seq + len_lo + len_hi + sum(payload)) & 0xff)
) & 0xff
```

### Application Payload Format

The transport payload is:

| Offset | Size | Name | Notes |
| --- | --- | --- | --- |
| `0` | 1 | version/type | observed value `0x01` |
| `1` | 1 | opcode low | little-endian opcode |
| `2` | 1 | opcode high | little-endian opcode |
| `3` | 1 | status | usually `0x00` |
| `4..` | variable | body | opcode-specific |

So the application payload is:

```text
[0x01, opcode_lo, opcode_hi, status, body...]
```

### ACK Model

The original ESP32 transport keeps exactly one outstanding ACK-requested
transmit at a time and matches incoming ACKs by transport sequence byte.

Observed and recovered behavior:

- normal host->MCU commands are usually sent as `0x22` frames
- if the receiver sees `0x20` set in the flags, it should reply with an ACK
- successful ACKs normally use application payload:
  `[0x01, opcode_lo, opcode_hi, 0x00]`
- some ACKs also carry a body
  - most importantly, `0x4011` ACK carries the 15-byte status blob
- error ACKs use the same shape but with nonzero application status

Practical replacement-firmware guidance:

- increment a sequence byte per transmitted frame
- only allow one ACK-requested frame in flight at a time
- retransmit on timeout if needed
- accept that the MCU may also send unsolicited `0x4012` status frames at any
  time

## Session Model

No startup handshake beyond normal framed traffic has been identified.

The original ESP32 boot path is effectively:

1. initialize UART transport
2. register data and ACK handlers
3. send `0x4011` query status
4. parse returned 15-byte state
5. continue using asynchronous `0x4012` updates plus command traffic

Recommended replacement-firmware startup sequence:

1. configure UART
2. start transport decoder
3. send `0x4011`
4. wait for ACK carrying the status blob
5. initialize local state from that blob
6. then process async `0x4012` updates continuously

## Status Reporting

There are two status paths:

- `0x4011`: host queries current state and receives status in the ACK body
- `0x4012`: MCU pushes asynchronous status updates without being polled

For normal operation, replacement firmware should support both.

### Status Blob Layout

The MCU status payload is a fixed 15-byte structure.

| Byte | Name | Confidence |
| --- | --- | --- |
| `0` | `version_patch` | high |
| `1` | `version_minor` | high |
| `2` | `version_major` | high |
| `3` | `enabled` | high |
| `4` | `container_status_raw` | provisional |
| `5` | `water_lacking` | high |
| `6` | `auto_stop` | medium-high |
| `7` | `display_enabled` | high |
| `8` | `fog_status_raw` | provisional |
| `9` | `target_humidity` | high |
| `10` | `current_humidity` | high |
| `11` | `mode_raw` | high |
| `12` | `mist_level_raw` | high |
| `13` | `current_temperature_c` | high |
| `14` | `other_exception` | medium |

Field notes:

- bytes `0..2` encode version as `major.minor.patch`
- byte `3` is power / run enable
- byte `4` is only justified by the ESP32 log string `container: %d`
- byte `5` was physically validated with the tank water-level magnet
- byte `7` tracks display / indicator enable
- byte `8` is stored by the ESP32 but not well understood
- byte `13` lines up with ambient temperature in Celsius

### Version Layout

The three version bytes are consumed as:

```text
major = byte[2]
minor = byte[1]
patch = byte[0]
```

So a blob starting with:

```text
09 00 01
```

means firmware version:

```text
1.0.09
```

### Mode Mapping

Recovered from the ESP32 helper `humidifier_mode_to_string` at `0x40176180`:

| Raw Value | Meaning | Confidence |
| --- | --- | --- |
| `0` | auto | high |
| `1` | humidity | high |
| `2` | sleep | high |
| `3` | sleep | high |
| `4` | manual | high |

Notes:

- local front-panel behavior suggests `mode=1` is the non-auto mist mode used
  when cycling green/cyan/blue output levels
- the original cloud/app code uses the string `humidity` for mode `1`

### Which Fields To Trust For Replacement Firmware

If the replacement firmware only needs a practical state model, the most useful
fields are:

- `enabled`
- `water_lacking`
- `auto_stop`
- `display_enabled`
- `target_humidity`
- `current_humidity`
- `mode_raw`
- `mist_level_raw`
- `current_temperature_c`
- `other_exception`

Fields to parse but not over-interpret:

- `container_status_raw`
- `fog_status_raw`

## Command Set

### Required Commands For Normal Operation

| Opcode | Direction | Body | Meaning | Confidence |
| --- | --- | --- | --- | --- |
| `0x4011` | host -> MCU | none | query current status | high |
| `0x4012` | MCU -> host | 15-byte status blob | async status update | high |
| `0xa000` | host -> MCU | `01` on, `00` off | set power | high |
| `0xa105` | host -> MCU | `64` on, `00` off | set display | high |
| `0xa2e8` | host -> MCU | `00 target` | set target humidity | high |
| `0xa260` | host -> MCU | `00 01 level` | set manual mist level | medium-high |
| `0x4010` | host -> MCU | 6 bytes | set auto mode params | high structure |
| `0xa129` | host -> MCU | 6 bytes | set Wi-Fi LED behavior | high structure |

### Optional Or Less Important Commands

| Opcode | Direction | Meaning | Confidence |
| --- | --- | --- | --- |
| `0xd101` | host -> MCU | reboot MCU / reset-path control | medium |
| `0xd102` | MCU -> host | Wi-Fi button threshold event | high |
| `0xd103` | MCU -> host | Wi-Fi button threshold event | high |
| `0xd104` | MCU -> host | production/test entry event | medium |
| `0xd004` | host -> MCU | production progress | medium |
| `0xd005` | host -> MCU | production result | medium |

## Detailed Command Bodies

### `0x4011` Query Status

Request body:

```text
none
```

Full application payload:

```text
01 11 40 00
```

Expected result:

- transport ACK frame
- application opcode still `0x4011`
- application status `0x00`
- 15-byte body containing current state

### `0xa000` Set Power

Body:

```text
01 = on
00 = off
```

Examples:

```text
01 00 a0 00 01
01 00 a0 00 00
```

### `0xa105` Set Display

Body:

```text
64 = on
00 = off
```

This field appears to control the device display/indicator enable state, not
the Wi-Fi LED.

### `0xa2e8` Set Target Humidity

Body:

```text
00 target_humidity
```

Example for `45%`:

```text
00 2d
```

The observed product/UI range is `30-80`, but the protocol itself is simply a
raw byte. Replacement firmware should still enforce the product's expected
limits unless deliberately experimenting.

### `0xa260` Set Manual Mist Level

Body:

```text
00 01 level
```

This command definitely sets manual mist behavior, but the exact transmitted
raw values deserve special handling.

Observed app-to-MCU command values:

| Raw Level Sent | Observed Result |
| --- | --- |
| `1` | green / low-like |
| `4` | cyan / medium-like |
| `9` | blue / high-like |

Observed MCU status values during front-panel cycling:

| Reported `mist_level_raw` | Observed Result |
| --- | --- |
| `1` | green |
| `5` | cyan |
| `9` | blue |

Implementation guidance:

- treat the field as a raw mist-level byte, not a strict 3-value enum
- if implementing only three manual tiers, start by transmitting `1`, `4`, and
  `9`, because those values were directly observed from app-originated traffic
- on receive, accept at least `1`, `5`, and `9` as stable low/medium/high
  levels
- log and preserve the raw level in case medium-level normalization differs
  between transmit and receive paths

### `0x4010` Set Auto Mode

Body format:

```text
[target-3, target+3, 0x09, 0x05, 0x01, auto_stop]
```

Example captured from the real ESP32:

```text
4d 53 09 05 01 00
```

which corresponds to:

- target humidity `80`
- lower threshold `77`
- upper threshold `83`
- fixed bytes `09 05 01`
- `auto_stop = 0`

Another example:

```text
2a 30 09 05 01 00
```

corresponds to:

- target humidity `45`
- lower threshold `42`
- upper threshold `48`
- fixed bytes `09 05 01`
- `auto_stop = 0`

High-confidence conclusions:

- byte `0` is `target - 3`
- byte `1` is `target + 3`
- byte `5` is the boolean auto-stop byte

Still unresolved:

- the MCU-side meaning of fixed bytes `09 05 01`

Replacement-firmware guidance:

- use the observed structure exactly
- preserve `09 05 01`
- set byte `5` from your desired auto-stop boolean

### `0xa129` Set Wi-Fi LED

Body format:

```text
[mode, param2_lo, param2_hi, param3_lo, param3_hi, param4]
```

High-confidence structure:

- `mode` is normalized to `0`, `1`, or `2`
- `mode=2` behaves like blinking/pulsing
- `mode=1` behaves like steady on
- `mode=0` behaves like off/idle

Observed real bodies:

| Body | Interpretation | Confidence |
| --- | --- | --- |
| `02 f4 01 f4 01 00` | pairing/config blink | high |
| `02 7d 00 7d 00 00` | rapid provisioning blink | medium-high |
| `01 7d 00 7d 00 00` | connected / stable white | medium-high |
| `02 7d 00 7d 00 0a` | factory-reset LED behavior | high |
| `00 7d 00 7d 00 00` | standby/offline baseline | medium |
| `00 4b 00 4b 00 00` | startup baseline | medium |
| `01 00 00 00 00 00` | observed around auto-mode transition | provisional |

Important note:

- the Wi-Fi LED is controlled by `0xa129`
- the front-panel mist color is not controlled by `0xa129`
- front-panel color appears to be derived locally by the MCU from mode and
  mist level

## Front-Panel Behavior

### Normal Power / Mode Button

The normal front-panel power/mode button is handled locally by the MCU.

Observed behavior:

- no dedicated button-event opcode is sent for normal power/mode cycling
- instead, the MCU changes local state immediately
- then it emits `0x4012` status update frames
- the original ESP32 learns the new state from `0x4012`
- cloud/app state catches up later

Practical consequence:

- replacement firmware should treat `0x4012` as authoritative for local button
  changes
- do not wait for a separate "button pressed" event for the normal power/mode
  button

Observed front-panel states:

| State | Observed Front LED |
| --- | --- |
| `mode=auto`, `mist=1` | white |
| `mode=humidity`, `mist=1` | green |
| `mode=humidity`, `mist=5` | cyan |
| `mode=humidity`, `mist=9` | blue |
| `enabled=0` | off |

This color behavior appears to be an MCU-local presentation layer, not a
separate reported field.

### Wi-Fi Button

The Wi-Fi button path is different.

The MCU detects the long-press timing itself and emits dedicated events:

| Opcode | State Byte | Meaning | Confidence |
| --- | --- | --- | --- |
| `0xd102` or `0xd103` | `2` | first long-hold threshold reached | medium-high |
| `0xd102` | `3` | enter Wi-Fi config mode | high |
| `0xd103` | `4` | factory reset threshold reached | high |

Observed timing:

- about 5 to 6 seconds: state `2`, then `3`
- about 15 seconds: state `2`, then `4`

The original ESP32 behavior is:

- ACK the frame
- on state `3`, start config/pairing flow
- on state `4`, start factory reset flow
- send `0xa129` to drive the Wi-Fi LED accordingly

Replacement-firmware guidance:

- always ACK these events if the frame requested ACK
- decide in host firmware what "pairing mode" and "factory reset" mean
- if you want original front-panel Wi-Fi LED behavior, send matching `0xa129`
  bodies after handling the event

## What To Report Upstream

For a replacement firmware that needs to feed a higher-level app, MQTT broker,
or local API, the following state model is sufficient and well supported by the
reverse engineering:

- `enabled`
- `water_lacking`
- `display_enabled`
- `target_humidity`
- `current_humidity`
- `current_temperature_c`
- `mode`
- `mist_level_raw`
- `auto_stop`
- `other_exception`

Suggested user-facing derivations:

- out of water: `water_lacking != 0`
- display on: `display_enabled != 0`
- auto mode enabled: `mode_raw == 0`
- current mode string: from the mode table above
- front-panel color:
  - auto -> white
  - low/manual humidity -> green
  - medium/manual humidity -> cyan
  - high/manual humidity -> blue
  - off -> off

Suggested fields to expose only as raw/debug values:

- `container_status_raw`
- `fog_status_raw`

## Minimal Replacement-Firmware Behavior

If the goal is basic local operation rather than full VeSync feature parity,
the replacement firmware should do the following:

1. initialize UART at `9600 8N1`
2. implement transport framing and checksum
3. implement ACK send/receive behavior
4. send `0x4011` on startup
5. parse the 15-byte status blob
6. maintain current state from both `0x4011` and `0x4012`
7. support these host->MCU commands:
   - `0xa000`
   - `0xa105`
   - `0xa2e8`
   - `0xa260`
   - `0x4010`
   - `0xa129` if Wi-Fi LED behavior matters
8. ACK inbound `0xd102` / `0xd103` Wi-Fi-button events
9. optionally poll `0x4011` if you want periodic confirmation, but do not rely
   on polling alone because the MCU already pushes `0x4012`

In practice, the MCU already tells the host about most local state changes.
That makes the replacement firmware more of a state consumer and command source
than a timing-critical coprocessor.

## Practical Examples

### Example: Query Status

Application payload:

```text
01 11 40 00
```

One valid transport frame with sequence `0x00` and ACK requested:

```text
a5 22 00 04 00 e5 01 11 40 00
```

Expected response shape:

- ACK-class frame from MCU
- same sequence byte
- application payload begins with `01 11 40 00`
- 15-byte status body follows

### Example: Set Power On

Application payload:

```text
01 00 a0 00 01
```

Observed real frame:

```text
a5 22 13 05 00 7e 01 00 a0 00 01
```

### Example: Set Auto Mode To Target 45, Auto-Stop Off

Application payload:

```text
01 10 40 00 2a 30 09 05 01 00
```

Observed real frame:

```text
a5 22 18 0a 00 16 01 10 40 00 2a 30 09 05 01 00
```

## Known Unknowns

These are the remaining meaningful gaps.

### Status Byte `4`

The ESP32 logs this as `container: %d`, but live hardware testing suggests the
device may not have a separate container-presence sensor at all.

Do not build core logic on this bit unless more hardware validation confirms
its meaning.

### `fog_status`

The ESP32 stores this field but does not appear to use it to drive normal
cloud-visible state.

Current working assumption:

- it is some MCU-originated actuator/result flag
- probably related to mist generation
- not required for a valid basic host<->MCU conversation

### Manual Medium-Level Encoding

There is a mismatch between:

- observed app transmit value `4`
- observed MCU status value `5`

So the medium tier should be treated as "close enough to implement, but keep
the raw byte visible in logs".

### Fixed Bytes In `0x4010`

The fixed bytes `09 05 01` are stable and should be preserved exactly, but
their physical meaning inside the MCU has not been decoded.

### Less Common Wi-Fi LED Variants

Most important `0xa129` states are mapped, but not every observed body has a
fully proven semantic label.

## Ghidra Anchors

Useful functions for future verification:

- `humidifier_update_dev_status` at `0x4017891c`
  parses the 15-byte status blob.
- `humidifier_uart_data_handle` at `0x401794c8`
  handles inbound data frames.
- `humidifier_uart_ack_handle` at `0x401793f8`
  handles ACK frames.
- `humidifier_uart_query_mcu_status` at `0x401792c4`
  sends `0x4011`.
- `humidifier_uart_set_wifi_led` at `0x40178c4c`
  sends `0xa129`.
- `vesync_cfgnet_start` at `0x40117d64`
  starts Wi-Fi config flow.
- `vesync_wifi_single_led_set_behavior` at `0x4011c554`
  is the ESP32 Wi-Fi LED behavior helper.
- `humidifier_mode_to_string` at `0x40176180`
  provides the mode-name mapping.

## Bottom Line

The protocol is sufficiently understood to implement replacement firmware for
basic humidifier control and status reporting.

The replacement firmware should treat the following as settled:

- transport framing
- startup `0x4011` status query
- asynchronous `0x4012` status updates
- power, display, target humidity, auto mode, and Wi-Fi LED commands
- out-of-water, current humidity, current temperature, and operating mode

It should treat the following as provisional but usable:

- `container_status_raw`
- `fog_status_raw`
- medium manual-mist raw encoding
- a few less-common Wi-Fi LED patterns
