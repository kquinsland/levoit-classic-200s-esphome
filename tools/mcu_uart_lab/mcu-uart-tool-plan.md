# MCU UART Tool Plan

## Goal

Build a Python tool that can validate the recovered ESP32<->MCU protocol
against real hardware.

The tool should let you:

- connect to the MCU over a serial port
- inspect raw and decoded traffic live
- send raw or typed packets
- actively control the MCU with operator-friendly commands such as:
  - `power on`
  - `set display off`
  - `set mist low|medium|high`
  - `set target humidity 55`
  - `set auto mode target 55 auto-stop on`
- record sessions for later comparison
- confirm or falsify the current static-analysis model without editing code
  every time

The immediate target is a usable operator tool, not a polished product.

Observation alone is not sufficient. The tool must be able to replace the
ESP32 for normal control flows during validation.

## Constraints From The RE Work

- Current working transport:
  - UART, `9600 baud`
  - sync byte `0xa5`
  - transport header: `flags`, `seq`, `len_lo`, `len_hi`, `checksum`
  - checksum chosen so the low-byte sum of the full frame equals `0xff`
- Current working app payload:
  - `[0x01, opcode_lo, opcode_hi, status, body...]`
- Current working boot behavior:
  - the ESP32 appears to start by sending `0x4011` to query MCU status
  - no extra session/auth handshake has been identified yet
- Current working inbound status body:
  - fixed 15-byte payload parsed by `humidifier_update_dev_status()`
- Known risk:
  - we may still be wrong about some opcodes, body fields, or ACK behavior
  - the tool must preserve raw bytes even when decode logic is wrong

## Project Placement

Do not add a repo-root Python project yet.

Instead, create a dedicated `uv` subproject:

```text
tools/mcu_uart_lab/
```

Reason:

- this repo is primarily an RE workspace, not a Python package
- isolating the tool avoids forcing `ruff` and `ty` onto old bundled scripts
- if dependency compatibility forces Python `3.13` instead of the repo's
  pinned `3.14`, that change stays local to the tool

## Proposed Stack

- package manager: `uv`
- linter and formatter: `ruff`
- type checker: `ty`
- TUI: `textual`
- serial I/O: `pyserial`
- tests: `pytest`

### Why `textual`

- it gives a proper TUI, not just a print loop with curses
- it works well with live tables, logs, filters, and detail panes
- it is a better fit than a plain REPL once you need live decode + packet
  compose + state summary at the same time

### Why `pyserial` With A Reader Thread

Use plain `pyserial` first, with a dedicated reader thread feeding queues.

Reason:

- the UART rate is low enough that thread overhead does not matter
- the protocol core stays independent from any particular event loop
- CLI, tests, replay, and the TUI can all reuse the same transport boundary
- this avoids coupling correctness to `pyserial-asyncio` behavior

Textual can then poll an event queue on a timer or consume an asyncio bridge.

## Runtime Modes

The tool should be designed around modes, not around a single UI workflow.

### 1. `observe`

- open a serial port
- decode traffic
- never transmit
- useful when sniffing through a tap or when send safety matters more than
  interaction

### 2. `direct`

- connect directly to the MCU
- allow manual packet transmission
- allow typed control commands, not just raw hex
- optionally auto-ACK inbound frames that request ACKs
- this is the primary mode needed to validate the current protocol model
- this mode must be good enough to drive the humidifier without the ESP32 in
  the loop once the protocol model is correct

### 3. `proxy`

- future mode
- bridge two serial ports and sit between ESP32 and MCU
- log both directions
- optionally intercept, drop, modify, or replay frames

This mode is not required for the first milestone, but the core architecture
should make it easy to add later.

### 4. `replay`

- read a saved session log
- run the same decoders used by live mode
- useful for parser development and regression checks

## Architecture

Keep the protocol core separate from the UI.

The TUI should consume events from the core, not own parsing logic.

### Layer 1: Raw Transport Codec

Files:

```text
src/levoit_mcu_lab/protocol/transport.py
```

Responsibilities:

- encode transport frames
- decode transport frames from a byte stream
- validate checksum
- expose flags, sequence, payload length, and payload bytes
- preserve malformed frames as structured errors instead of discarding context

Suggested types:

- `TransportFlags`
- `TransportFrame`
- `TransportDecodeError`
- `TransportStreamDecoder`

### Layer 2: App Payload Codec

Files:

```text
src/levoit_mcu_lab/protocol/app.py
```

Responsibilities:

- encode `[version, opcode_lo, opcode_hi, status, body...]`
- decode opcode, status, and body from a verified transport payload
- preserve unknown opcodes

Suggested types:

- `AppPacket`
- `KnownOpcode`
- `AppDecodeError`

### Layer 3: Humidifier Protocol Model

Files:

```text
src/levoit_mcu_lab/protocol/commands.py
src/levoit_mcu_lab/protocol/status.py
src/levoit_mcu_lab/protocol/pretty.py
```

Responsibilities:

- build typed commands for known opcodes
- parse the 15-byte status blob
- decode known ACK payloads
- keep unknown fields visible
- present operator-facing control intents that map cleanly onto protocol
  packets

Suggested typed helpers:

- `build_query_status()`
- `build_set_power(enabled: bool)`
- `build_set_display(enabled: bool)`
- `build_set_target_humidity(target: int)`
- `build_set_manual_level(level: int)`
- `build_set_auto_mode(target: int, automatic_stop: bool)`
- `build_set_wifi_led(...)`
- `build_reboot_mcu(...)`

Suggested control-intent layer on top of raw builders:

- `control_set_power("on" | "off")`
- `control_set_mist("low" | "medium" | "high")`
- `control_set_target_humidity(int)`
- `control_set_display("on" | "off")`
- `control_set_auto_mode(target: int, automatic_stop: bool)`

Suggested parsed models:

- `StatusBlob`
- `DecodedEvent`
- `DecodedAck`

Important rule:

- every typed decoder should retain the original raw bytes
- unknown opcodes must still render as raw hex, not disappear from the UI

### Layer 4: Conversation Engine

Files:

```text
src/levoit_mcu_lab/engine/session.py
src/levoit_mcu_lab/engine/events.py
src/levoit_mcu_lab/engine/policies.py
```

Responsibilities:

- maintain local transmit sequence state
- track one outstanding ACK-requested TX at a time
- correlate ACKs by sequence
- handle optional resend timers
- emit high-level events for the UI
- optionally auto-ACK inbound data frames in `direct` mode

Suggested concepts:

- `SessionMode`
- `AckPolicy`
- `PendingTx`
- `EngineEvent`

Important design choice:

- the engine should support both:
  - `operator send one packet now`
  - `tool automatically respond with ACKs`

Without this split, it will be hard to test whether the MCU expects the same
ACK behavior the firmware used.

### Layer 5: Transport Adapters

Files:

```text
src/levoit_mcu_lab/transport/serial_port.py
src/levoit_mcu_lab/transport/mock_port.py
src/levoit_mcu_lab/transport/proxy.py
```

Responsibilities:

- own the actual port handles
- read bytes from the serial device
- push bytes into the engine
- serialize writes
- expose a mock transport for tests

The first version only needs:

- `SerialPortEndpoint`
- `MockEndpoint`

### Layer 6: Capture And Replay

Files:

```text
src/levoit_mcu_lab/capture/session_log.py
src/levoit_mcu_lab/capture/replay.py
```

Use NDJSON for session logs.

Each record should include:

- timestamp
- direction
- raw bytes as hex
- frame decode result
- app decode result
- parse errors, if any
- operator action metadata, if any

Reason:

- NDJSON is easy to diff, sanitize, replay, and inspect manually
- it is more useful than CSV once unknown fields and parse errors matter

## TUI Layout

The MVP TUI should expose five panes.

### 1. Connection And Mode Bar

Show:

- port
- baud
- mode: `observe` or `direct`
- send lock status
- auto-ACK status
- capture file path

### 2. Traffic Timeline

A scrolling table of frames and events.

Columns:

- time
- direction
- transport flags
- seq
- opcode
- status
- short decode summary
- parse state

### 3. Packet Detail View

For the selected row, show:

- raw bytes
- transport decode
- app decode
- typed interpretation
- checksum result
- any mismatch or uncertainty

### 4. Live State View

Derived from parsed status traffic.

Show at least:

- enabled
- container
- water lack
- auto-stop
- display
- `fog_status`
- target humidity
- current humidity
- mode
- mist level
- temperature
- `other_exception`

### 5. Compose And Send Panel

Support three send styles:

- raw frame hex
- app packet builder
- typed command presets

The typed preset path is the fastest way to validate current RE findings.

Examples:

- `query status`
- `power on`
- `power off`
- `set display on/off`
- `set mist low/medium/high`
- `set target humidity`
- `set manual level`
- `set auto mode`

Advanced fields should still be visible:

- manual seq override
- manual flags override
- app status byte override
- raw body hex

## Safety Rules

The tool should assume hardware can be damaged or confused by bad traffic.

Default safety behavior:

- start in `direct` mode with transmit locked unless `--observe` is passed
- keep sending locked until the operator explicitly unlocks it
- require confirmation for dangerous opcodes
  - `0xd101` reboot
  - production/test opcodes
  - any raw frame with unknown opcode in typed mode
- rate-limit repeated sends unless the user disables the guard
- always log transmitted bytes

Hardware note:

- do not drive the MCU UART in parallel with the ESP32 unless the ESP32 side is
  electrically isolated or the setup is a proper proxy

## Command-Line Surface

Use a single entry point:

```text
mcu-lab
```

Subcommands:

- `mcu-lab tui --port /dev/ttyUSB0 --baud 9600`
- `mcu-lab send --port /dev/ttyUSB0 --opcode 0x4011`
- `mcu-lab send --port /dev/ttyUSB0 --preset query-status`
- `mcu-lab control --port /dev/ttyUSB0 mist high`
- `mcu-lab control --port /dev/ttyUSB0 power on`
- `mcu-lab control --port /dev/ttyUSB0 auto --target 55 --automatic-stop on`
- `mcu-lab replay sessions/example.ndjson`
- `mcu-lab decode --hex "a5 ..."`

The TUI is the main experience.

The CLI helpers matter because:

- they make quick protocol checks faster than opening the TUI
- they make scripted active-control experiments possible
- they are easier to script for repeatable validation
- they are easier to test

## Package Layout

```text
tools/mcu_uart_lab/
├── pyproject.toml
├── README.md
├── src/levoit_mcu_lab/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── app.py
│   ├── config.py
│   ├── protocol/
│   │   ├── transport.py
│   │   ├── app.py
│   │   ├── commands.py
│   │   ├── status.py
│   │   └── pretty.py
│   ├── engine/
│   │   ├── session.py
│   │   ├── events.py
│   │   └── policies.py
│   ├── transport/
│   │   ├── serial_port.py
│   │   ├── mock_port.py
│   │   └── proxy.py
│   ├── capture/
│   │   ├── session_log.py
│   │   └── replay.py
│   └── ui/
│       ├── widgets.py
│       └── screens.py
└── tests/
    ├── test_transport_codec.py
    ├── test_app_codec.py
    ├── test_status_blob.py
    ├── test_session_engine.py
    └── fixtures/
```

## `uv`, `ruff`, And `ty` Plan

Inside `tools/mcu_uart_lab/`:

```bash
uv init --package
uv add textual pyserial
uv add --dev pytest ruff ty
```

Suggested `pyproject.toml` shape:

- pin the project to the local RE workflow, not generic packaging defaults
- configure `ruff` in the project file
- configure `ty` to check `src/` and `tests/`

Suggested workflow:

```bash
cd tools/mcu_uart_lab
uv sync
uv run ruff check --fix .
uv run ruff format .
uv run ty check
uv run pytest
uv run mcu-lab tui --port /dev/ttyUSB0 --baud 9600
```

## Validation Plan

### Phase 1: Offline Codec Proof

Before touching hardware:

- add golden fixtures for:
  - `0x4011` query frame
  - `0x4010` auto-mode frame
  - a 15-byte status payload
  - ACK frames with success and error flags
- verify encode/decode round trips
- verify checksum behavior

### Phase 2: Safe Live Validation

On hardware, validate the least disruptive pieces first:

1. connect in `direct` mode with send locked
2. verify idle-line behavior and any unsolicited traffic
3. unlock send
4. send `0x4011`
5. confirm:
   - the MCU accepts the frame structure
   - the response shape matches the current status model
   - ACK sequence handling matches the RE notes

Then try low-risk commands:

- display toggle
- Wi-Fi LED control
- manual mist level control

The tool is not done at the end of passive validation. It must be able to issue
normal operational commands reliably enough to drive the device.

### Phase 3: Behavior Validation

Once the transport is proven:

- test power
- test target humidity
- test manual mist level
- test auto mode `0x4010`

This is where we confirm whether the static `0x09 0x05 0x01` assumption is
actually correct.

### Phase 4: Proxy Validation

Once single-port `direct` mode works:

- add dual-port proxy mode
- record real ESP32<->MCU traffic
- compare the tool's transmitted frames against real firmware traffic

This is the cleanest way to settle the remaining uncertainties like:

- `0xa003`
- `fog_status`
- `0xd102` vs `0xd103`

## Implementation Order

Build in this order:

1. transport codec
2. app codec
3. status parser
4. typed command builders for power, display, mist, target humidity, and auto
   mode
5. CLI `decode`, `send`, and `control`
6. session engine with ACK tracking
7. single-port TUI
8. capture/replay
9. dual-port proxy mode

Do not start with the TUI.

If the codec and engine are wrong, the TUI will only hide the problem behind
widgets.

## MVP Definition

The first version is good enough when it can:

- connect to a chosen serial port
- decode live traffic into transport and app layers
- send `0x4011`
- issue typed control commands including at least:
  - power on/off
  - display on/off
  - mist low/medium/high
  - target humidity set
- auto-increment sequence numbers
- optionally auto-ACK inbound frames
- parse and display the 15-byte status blob
- log the session to NDJSON
- show both raw hex and decoded interpretations in the TUI

If that works, the tool is already useful enough to confirm or break the
current RE model.
