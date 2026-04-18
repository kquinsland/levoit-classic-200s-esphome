# Codex RE Notes

## 2026-04-15: Initial Firmware Architecture Pass

Target in Ghidra is `ota_1.elf`, loaded from
`/home/karl/Projects/levoit-re/fw/split/ota_1.elf`.

### High-level shape

- The binary retains many useful log strings and some source file paths from the
  Vesync SDK, which makes subsystem identification much easier.
- There is a clear separation between:
  - cloud / MQTT logic
  - humidifier application logic
  - a UART transport layer that appears to mediate ESP32 <-> local MCU traffic

### Confirmed anchor functions

- `4017566c`: likely `humidifier_app_task`
  - waits on notification bits, dispatches several humidifier handlers, and logs
    `"humidifier_app_task"`.
- `40176508`: likely `humidifier_device_init`
  - creates the humidifier task, initializes multiple subsystems, then issues an
    immediate MCU status query via `humidifier_uart_query_mcu_status(4, 0)`.
- `4011af08`: likely `mqtt_event_handler`
  - handles connect/disconnect/subscribe/publish/data events.
- `4011ac98`: likely `vesync_handle_mqtt_data`
  - copies inbound MQTT payload, distinguishes bypass / offline / cloud data,
    then dispatches accordingly.

### UART / MCU path

- `401c4b38`: likely `vhal_uart_init`
  - validates UART index `< 3`, initializes the low-level UART, and creates a
    UART event task.
- `401836b4`: `vesync_uart_tl_init`
  - calls `vhal_uart_init(..., 1, ...)`, so the ESP32 <-> MCU link uses
    `UART1`.
  - registers the low-level RX callback, raw-send callback, ACK dispatcher, and
    data-frame dispatcher used by the framed transport layer.
- `401834e8`: `vesync_uart_rx_callback`
  - logs `"[TT] uart recv:"` and feeds raw bytes into the transport parser.
- `401839f8`: `vesync_uart_tl_data_input`
  - parses a byte stream into framed packets, verifies checksum, then dispatches
    either ACK or DATA frames.
- `4018393c`: `vesync_uart_tl_ack_send`
  - builds and transmits an ACK frame.
- `40183614`: `vesync_uart_tl_send_frame`
  - helper to build and send framed responses / ACK errors back to the MCU.
- `40183508`: `vesync_uart_send_raw_data`
  - logs `"[TT] uart send:"` and transmits via the low-level UART driver.
- `40183558`: `vesync_uart_send`
  - frame-encodes a payload, then sends it through `vesync_uart_send_raw_data`.
- `4017b4cc`: `humidifier_uart_msg_queue_init`
  - initializes the queued command state and spawns
    `humidifier_uart_msg_transfer_cb`.
- `4017b3e4`: `humidifier_uart_msg_transfer_cb`
  - drains queued humidifier UART commands and serializes them into transport
    frames for transmission.
- `4017b400`: `humidifier_uart_ack_dispatch`
  - receives transport ACK callbacks, invokes `humidifier_uart_ack_handle`, and
    clears the pending queued transaction state.

### Humidifier-specific MCU handlers

- `401794c8`: `humidifier_uart_data_handle`
  - handles inbound UART DATA frames.
  - Known behaviors:
    - dispatches one opcode to device-status parsing via
      `humidifier_update_dev_status`
    - dispatches another opcode to button handling via
      `humidifier_uart_btn_act`
    - emits ACKs when `(*frame & 0x20) != 0`
- `401793f8`: `humidifier_uart_ack_handle`
  - handles ACK frames.
  - Also routes one opcode to `humidifier_update_dev_status`, which suggests the
    MCU status payload may appear in both data and ack-style responses depending
    on transaction.
- `4017891c`: `humidifier_update_dev_status`
  - parses a 0x0f-byte status blob and updates internal state:
    version, enabled/power, container state, water-lack flag, auto-stop, display,
    fog status, target humidity, current humidity, current temperature, mode,
    mist level, and an `other_exception` byte.
- `40178bd4`: `humidifier_uart_btn_act`
  - handles button-originated events from the MCU.
  - Observed button states:
    - `2`: clears a local flag and restores Wi-Fi LED behavior `2`
    - `3`: enters config-network mode via `vesync_cfgnet_start()`
    - `4`: triggers `vesync_device_factory_reset(..., \"Device\")`
- `401792c4`: `humidifier_uart_query_mcu_status`
  - packages a queue message and sends it into the UART command path.
- `40178cf4`: `humidifier_uart_set_power`
  - allocates a 1-byte payload and queues a power-change command.
- `40178c4c`: `humidifier_uart_set_wifi_led`
- `401791bc`: `humidifier_uart_set_production_progress`
- `40179244`: `humidifier_uart_set_production_result`
- `4011bd58`: `vesync_production_enter_testmode`
  - entered from inbound UART opcode `0xd104`
  - flips the device into production/test mode and arms the production callback
    path
- `401836b4`: `vesync_uart_tl_init`
  - calls `vhal_uart_init(..., uart_num=1, ...)`, so the MCU link is on
    `UART1`
  - the three device-info values fed into this init path resolve to
    `0x14 -> GPIO16`, `0x13 -> GPIO17`, and `0x15 -> 9600`
  - after tracing `vhal_uart_init()`, the argument order is now clear:
    `GPIO16` is `UART1 RX`, `GPIO17` is `UART1 TX`, and the link runs at
    `9600 baud`
- `401765b4`: humidifier MCU-link init helper
  - pulls the RX/TX/baud values above from `vesync_device_info_get_int()`
  - registers `humidifier_uart_data_handle` and `humidifier_uart_ack_dispatch`
    with the framed UART transport
- `40117d64`: `vesync_cfgnet_start`
- `4011c554`: `vesync_wifi_single_led_set_behavior`
- `40176180`: `humidifier_mode_to_string`

### Protocol hints

- The raw UART transport frame is now recovered:
  - byte `0`: sync `0xa5`
  - byte `1`: transport flags
  - byte `2`: transport sequence
  - bytes `3..4`: payload length, little-endian
  - byte `5`: checksum
  - bytes `6..`: application payload
- `vesync_uart_frame_encode()` builds that raw frame from an in-memory transport
  header/payload struct.
- `401c635c` verifies a frame checksum by summing the sync byte, flags, seq,
  payload length, checksum byte, and payload bytes and expecting the low byte of
  the sum to equal `0xff`.
- The application payload carried inside the transport frame is also recovered:
  - byte `0`: app version/type, currently always `1`
  - bytes `1..2`: application opcode, little-endian
  - byte `3`: app status / subcommand field
  - bytes `4..`: opcode-specific body
- `vesync_uart_app_payload_build()` constructs that application payload and sets
  its length to `body_len + 4`.
- In `vesync_uart_tl_data_input()`, the low nibble of the transport flag byte
  must equal `2`.
- Transport flag byte meanings:
  - base data frame: `0x02`
  - data frame requesting transport ACK: `0x22`
  - ACK-class frame: `0x12`
  - ACK-class error frame: `0x52`
- Inbound humidifier data frames with bit `0x20` set request an ACK from the
  ESP32, and the ESP32 replies through `vesync_uart_tl_send_frame()`.
- Successful application-level ACKs sent by the ESP32 use an app payload of
  `[0x01, opcode_lo, opcode_hi, 0x00]`.
- Error ACKs emitted from `humidifier_uart_data_handle()` use the same app
  payload shape but set the byte-3 status field to an error code such as
  `0x34` or `0x1f`.
- `vesync_uart_tl_data_dispatch()` uses a simple opcode split:
  - application opcodes `< 4` go to an optional low-opcode callback slot
  - application opcodes `>= 4` go to the normal humidifier data handler slot
  - the normal humidifier init path explicitly installs only the `>= 4` handler,
    so the low-opcode slot currently looks like unused scaffolding or an
    alternate subsystem not reached during normal humidifier startup
- No writer has been found for the low-opcode callback slot or the secondary
  ACK-observer slot behind `vesync_uart_tl_ack_dispatch()`.
  - Current working conclusion: this firmware does not appear to require any
    hidden low-opcode/session callback path beyond the normal framed UART +
    ACK transport.
- The startup path also supports that conclusion:
  - `humidifier_device_init()` registers the UART handlers and then immediately
    queues opcode `0x4011` to fetch MCU status.
  - No separate session/open/auth negotiation has been identified before normal
    command traffic starts.

### TX / ACK model

- The humidifier command queue is a ring buffer of `0x14`-byte records with
  capacity `0x1e` (`30`) entries.
- `humidifier_uart_msg_send_next()` dequeues one record, sends it through
  `vesync_uart_send(ack_requested=1, ...)`, copies it into a pending-command
  slot, and removes it from the queue.
- High-confidence queued record fields:
  - `+0x04`: application opcode
  - `+0x0c`: payload pointer
  - `+0x10`: payload length
  - `+0x00` and `+0x08`: completion / callback metadata used after ACK arrival
- The transport only allows one outstanding TX frame at a time.
- `vesync_uart_transport_send()`:
  - increments the transport sequence number
  - encodes the frame
  - calls the raw UART send callback
  - if ACKs are requested, arms the resend timer
- `vesync_uart_transport_state_init()` creates the resend timer in the UART
  transport itself; `vesync_uart_resend_timer_arm()` uses a long profile for
  ACK-requested traffic, which is the only path exercised by normal queued
  humidifier commands.
- `vesync_uart_resend_timeout_cb()` retransmits the already encoded frame on
  timeout and appears to allow the initial send plus up to two retransmissions
  before reporting failure.
- Inbound transport ACKs are matched to the current outstanding TX solely by the
  transport sequence byte.
- After a matching transport ACK arrives, `humidifier_uart_ack_dispatch()` hands
  the embedded application payload to `humidifier_uart_ack_handle()` and then
  clears the pending-command slot.
- On the ESP32 side, only a small subset of ACK opcodes carry application-level
  meaning:
  - `0x4011` returns a status body
  - `0xa260` and `0xa2e8` complete pending cloud/control requests
  - `0xa003` appears in shared completion logic, but no normal transmit path
    for that opcode has been identified in this firmware
  - ACKs for power / display / Wi-Fi LED commands appear to be transport-level
    success only from the ESP32's perspective

### Recovered UART opcodes

- `0xa000`: `humidifier_uart_set_power`
- `0xa105`: `humidifier_uart_set_display`
- `0xa129`: `humidifier_uart_set_wifi_led`
- `0xa260`: `humidifier_uart_set_manual_mode_lvl`
- `0xa2e8`: `humidifier_uart_set_tgt_humidity`
- `0x4010`: `humidifier_uart_set_auto_mode`
- `0x4011`: `humidifier_uart_query_mcu_status`
  - ACK path for this opcode feeds `humidifier_update_dev_status()`.
- `0x4012`: asynchronous / data-frame status update into
  `humidifier_update_dev_status()`.
- `0xd004`: `humidifier_uart_set_production_progress`
- `0xd005`: `humidifier_uart_set_production_result`
- `0xd101`: `humidifier_uart_reboot_mcu`
- `0xd102` / `0xd103`: button-originated data opcodes that collapse into the
  same ESP32-side handler path; `humidifier_uart_data_handle()` ignores the
  opcode distinction and calls `humidifier_uart_btn_act(payload[4])`
  - observed button-state payloads:
    - `2`: clears a local flag and restores Wi-Fi LED behavior `2`
    - `3`: enters config-network mode via `vesync_cfgnet_start()`
    - `4`: triggers `vesync_device_factory_reset(1, "Device")`
- `0xd104`: enters `vesync_production_enter_testmode(1)`

### Recovered command payloads

- All normal queued humidifier commands use application payload byte `3 = 0x00`.
- `0x4011` status query:
  - no opcode-specific body
  - full application payload is `[0x01, 0x11, 0x40, 0x00]`
- `0xa000` power:
  - body length `1`
  - body `[0x00]` for off, `[0x01]` for on
- `0xa105` display:
  - body length `1`
  - body `[0x00]` for off, `[0x64]` for on
- `0xa2e8` target humidity:
  - body length `2`
  - body `[0x00, target_humidity]`
- `0xa260` manual mode level:
  - body length `3`
  - body `[0x00, 0x01, virtual_mist_level]`
- `0x4010` auto mode:
  - body length `6`
  - body is
    `[auto_target_humidity_cfg-3, auto_target_humidity_cfg+3, 0x09, 0x05,
    0x01, automatic_stop]`
  - the first two bytes are derived thresholds around the persisted auto-mode
    target humidity config (`target - 3`, `target + 3`)
  - the last byte is normalized to boolean from the persisted
    `automatic_stop` config byte
  - the middle bytes `0x09 0x05 0x01` are still fixed tuning constants with
    unknown MCU-side meaning
- `0xa129` Wi-Fi LED:
  - body length `6`
  - body is `[mode, param2_lo, param2_hi, param3_lo, param3_hi, param4]`
  - `mode` is normalized to `0`, `1`, or `2`
- `0xd004` production progress:
  - body length `3`
  - body `[b0, b1, b2]`
- `0xd005` production result:
  - body length `2`
  - body `[b0, b1]`
- `0xd101` MCU reboot:
  - body length `1`
  - body `[reason_or_mode_byte]`

### Status payload layout

- `humidifier_update_dev_status()` copies exactly `0x0f` bytes from the inbound
  status body, so the MCU status payload is effectively treated as a fixed
  15-byte structure.
- Current recovered byte layout:
  - byte `0`: version patch
  - byte `1`: version minor
  - byte `2`: version major
  - byte `3`: enabled / power
  - byte `4`: container status
  - byte `5`: water-lack flag
  - byte `6`: auto-stop status
  - byte `7`: display / indicator state
  - byte `8`: `fog_status`
  - byte `9`: target humidity
  - byte `10`: current humidity
  - byte `11`: mode
  - byte `12`: mist level
  - byte `13`: current temperature
  - byte `14`: `other_exception`
- The version log format is `major.minor.patch`, but the bytes are consumed from
  the payload in reverse order (`b2.b1.b0`).

### Reporting / cloud path

- `40176704`: `humidifier_report_humidifier_data`
  - Builds a `humidifierData` object array and uploads it via
    `uploadHumidifierData`.
- `40176880`: `humidifier_report_humidifier_err`
  - Builds and uploads `humidifierError`.
- `4017691c`: `humidifier_report_status_change`
  - Builds `changedStatus` / `unchangedStatus` plus `changeReason`.
- `401761c8`: `humidifier_monitor_running_status`
  - Compares a cached status snapshot against current state.
  - Emits status-change reports and several error reports.
  - Is called directly from `humidifier_update_dev_status()`.
- `40176180`: `humidifier_mode_to_string`
  - current recovered mapping is:
    - `0 -> auto`
    - `1 -> humidity`
    - `2` / `3 -> sleep`
    - `4 -> manual`

### State-model hints

- The status parser writes named local state through small accessor helpers now
  renamed in Ghidra:
  - `humidifier_set_enabled`
  - `humidifier_set_container_status`
  - `humidifier_set_water_lacking`
  - `humidifier_set_indicator_light_power`
  - `humidifier_set_fog_status`
  - `humidifier_set_auto_stop_status`
  - `humidifier_get_target_humidity`
  - `humidifier_get_current_humidity`
  - `humidifier_set_current_temp`
  - `humidifier_get_current_temp`
  - `humidifier_set_other_exception`
  - `humidifier_get_other_exception`
- The mist-level path appears to have two representations:
  - `humidifier_get_virtual_mist_level()` returns the raw stored level byte
  - `humidifier_get_mist_level()` converts that raw byte through
    `FUN_401c829c(1, raw_level)` before reporting it as `mistLevel`
  - this likely reflects an internal MCU level versus a cloud/UI-facing level
- `humidifier_report_analysis_data()` reports change-driven event payloads for
  enabled, mist level, current humidity, and target humidity changes
  - it does not consume `fog_status`

### `fog_status` findings

- The inbound status parser stores `fog_status`, but no ESP32-side behavior
  consumer has been identified yet.
- There is no recovered outbound UART opcode that directly sets `fog_status`.
  The control surface the ESP32 actually uses is:
  - power
  - work mode
  - mist level
  - target humidity
  - display / LEDs
- `humidifier_monitor_running_status()`, `humidifier_report_status_change()`,
  and `humidifier_report_analysis_data()` all derive cloud-visible state from
  enabled, mode, mist level, humidity, display, and error bytes without reading
  `fog_status`.
- Current working conclusion:
  - `fog_status` is likely an MCU-originated actuator/result bit, probably
    closer to “mist generation active” than to a desired state like power-on.
  - For writing replacement ESP32-side code, it should be parsed and logged, but
    it does not currently appear necessary for the ESP32 to keep a valid
    conversation with the MCU.
  - The remaining unknown is the physical meaning on the MCU side:
    atomizer-only, fan+atomizer together, or a broader run-state.

### `humidifier_app_task` notification bits

- `0x01`: calls `humidifier_upload_history_data`
- `0x02`: calls `humidifier_upload_real_data`
- `0x04`: calls `humidifier_upload_temp_data`
- `0x20` / `0x40`: both lead to `humidifier_report_status_change()`, with
  different bitmask arguments (`0x200` vs `0x000`)

### Workspace changes applied in Ghidra

- Renamed the major `FUN_*` anchors for:
  - humidifier app init / task / state update
  - MQTT event and payload handlers
  - UART transport RX / ACK / frame send helpers
  - humidifier UART command wrappers
  - humidifier reporting functions
  - production-mode entry and production callback helpers

### Current protocol conclusion

- From the ESP32 side, the MCU protocol now looks fully usable for a custom
  implementation:
  - UART1 on `GPIO16` RX / `GPIO17` TX at `9600 baud`
  - framed transport with sync `0xa5`, sequence byte, checksum-to-`0xff`, and
    ACK-by-sequence behavior
  - application payload format `[0x01, opcode_lo, opcode_hi, status, body...]`
  - boot-time conversation starts with `0x4011` status query rather than a
    separate session handshake
  - fixed command bodies recovered for power, display, target humidity, manual
    level, auto mode, Wi-Fi LED, production progress/result, and MCU reboot
  - fixed 15-byte status report layout recovered for inbound MCU state
- The remaining uncertainty is now mostly on the MCU side rather than the ESP32
  side:
  - the exact semantic meaning of the fixed `0x09 0x05 0x01` bytes in
    `0x4010`
  - whether opcode `0xa003` is used by another product variant or an
    unexercised path in this firmware
  - the physical meaning of `fog_status`
  - whether the MCU itself distinguishes `0xd102` from `0xd103` for any reason
    the ESP32 ignores
- A concrete implementation plan for a Python validation tool now lives in
  `docs/mcu-uart-tool-plan.md`.
  - The planned tool is a `uv`-managed TUI with separate protocol, session,
    transport, and capture layers so live testing can confirm or falsify the
    current static-analysis model cleanly.
- The first implementation now exists under `tools/mcu_uart_lab/`.
  - It includes a transport/app codec, typed control builders, a direct serial
    CLI, a minimal Textual TUI, NDJSON session logging, and tests covering the
    current protocol assumptions.
- Real-hardware validation is already showing that some early field-name guesses
  were close but not exact.
  - Example: the byte I labeled `container_present` is only supported by the log
    string `container: %d`, and live testing suggests `water_lacks` is the
    field that more directly tracks tank removal behavior.
  - Follow-up hardware test: the unit does not appear to use a separate
    container-detect sensor at all. Triggering the water-level detector inside
    the tank with a magnet toggles the `water_lacking` state, which strongly
    suggests the tank-presence / missing-tank behavior is inferred through that
    water-level mechanism.
  - Treat several current state-field names as provisional until more
    instrumented testing is complete.

## 2026-04-16: Wi-Fi Button / ESP32 Protocol Investigation

Sources correlated in this pass:

- direct-to-MCU log:
  `tools/mcu_uart_lab/uart_log_2026-04-16_1659.log`
- product manual:
  `docs/LEVOIT_Classic_200S_USER_MANUAL.pdf`
- ESP32 firmware in Ghidra:
  `fw/split/ota_1.elf`

### Important capture-model distinction

- `uart_log_2026-04-16_1659.log` is not a passive logic capture of the real
  ESP32<->MCU link.
- It is a live shared-bus experiment with the Python lab tool attached while
  the ESP32 module remained installed in the device.
- That means:
  - RX `0xd102` / `0xd103` frames in the log are still genuine MCU-originated
    button notifications.
  - TX ACKs in the log are coming from the Python tool, not necessarily from
    the real ESP32 firmware, because the tool was acting as an active bus
    participant.
  - The absence of observed outbound `0xa129` Wi-Fi LED commands in this log is
    weaker evidence than originally assumed. It means the tool did not observe
    such a frame during these experiments, not that the ESP32 was absent or
    incapable of sending it.

### Manual-level behavior

- The manual says a normal Wi-Fi configure action is a press-and-hold of the
  Wi-Fi button to configure the smart humidifier.
- The manual also says a 15-second hold resets the humidifier to defaults and
  disconnects it from the VeSync app.
- The manual's indicator table says:
  - white flashing: Wi-Fi pairing mode
  - white solid: paired with Wi-Fi
  - off: not connected to Wi-Fi

### Confirmed MCU -> ESP32 button packets

- The MCU uses app opcodes `0xd102` and `0xd103` for Wi-Fi/button-originated
  events.
- The ESP32-side handler is `humidifier_uart_data_handle()` at `0x401794c8`.
  It does not materially distinguish `0xd102` from `0xd103`; both go to
  `humidifier_uart_btn_act(payload[4])`.
- The packet body shape seen in the log is:
  - app payload `[0x01, opcode_lo, opcode_hi, 0x00, state_byte]`
- Concrete examples from the log:
  - `0xd102` with state `0x02`:
    `a5 22 00 05 00 5d 01 02 d1 00 02`
  - `0xd102` with state `0x03`:
    `a5 22 00 05 00 5c 01 02 d1 00 03`
  - `0xd103` with state `0x04`:
    `a5 22 00 05 00 5a 01 03 d1 00 04`
- When bit `0x20` is set in the transport flags, the receiver is expected to
  ACK. The real ESP32 does this via `vesync_uart_tl_send_frame()`. In the test
  log, the Python tool sent that ACK instead.

### What the ESP32 does with those state bytes

- `humidifier_uart_btn_act()` at `0x40178bd4` is the key decoder.
- Recovered behavior:
  - state `2`:
    - clears a small local Wi-Fi-button flag
    - calls `vesync_wifi_single_led_set_behavior(2)`
  - state `3`:
    - stores the current humidifier enabled/power state into that same local
      flag
    - calls `vesync_cfgnet_start()`
  - state `4`:
    - calls `vesync_device_factory_reset(1, "Device")`
- The log string in firmware says `"Power button state is %d"`, but this is
  misleading. Live testing plus the manual make it clear this handler is really
  serving the Wi-Fi/config/reset long-press path.

### Timing model from the direct MCU log

- Short/enter-config hold:
  - marker `wifi press 5s`
  - after about `5.59 s`: MCU sends state `2`
  - after about `6.26 s`: MCU sends state `3`
- Long/reset hold:
  - marker `press wifi 15s`
  - after about `5.51 s`: MCU sends state `2`
  - after about `15.54 s`: MCU sends state `4`
- Working conclusion:
  - the MCU is not sending raw button down/up edges
  - it is sending threshold/milestone events
  - best current model:
    - state `2`: first long-hold threshold reached
    - state `3`: enter Wi-Fi config / pairing mode
    - state `4`: factory-reset threshold reached
- The opcode split (`0xd102` vs `0xd103`) does not appear semantically
  important on the ESP32 side; the state byte is what drives behavior.

### Config-network state machine on the ESP32

- `vesync_cfgnet_start()` at `0x40117d64` is the ESP32 entry point for Wi-Fi
  pairing/config mode.
- Important actions in that function:
  - if the device is in normal connected mode, it forces device state `4`
  - if config mode is already active, it tries to kill the previous cfgnet task
  - it calls `vesync_wifi_single_led_set_behavior(2)`
  - it records a cfgnet mode value and spawns the `cfgnet` task
- `vesync_cfgnet_main()` at `0x40118050` is the larger state machine behind
  provisioning. It advances an internal cfgnet progress value through stages
  such as:
  - config data received
  - connected to Wi-Fi
  - got IP
  - DNS resolved
  - MQTT connected
  - subscribe success
- On config success it reports `CONFIG_NET_SUCCESS`, writes network config to
  flash, and sets Wi-Fi LED behavior `0xb`.
- On timeout/cancel it sets behavior `3`.
- On factory reset `vesync_device_factory_reset()` sets behavior `0xc`.

### Wi-Fi LED behavior path and outbound MCU command

- The ESP32 keeps its own internal Wi-Fi LED behavior state in
  `vesync_wifi_single_led_set_behavior()` at `0x4011c554`.
- On this product, `humidifier_mcu_uart_init()` calls `FUN_4017c42c()`, which
  initializes the Wi-Fi LED behavior table and installs the MCU-action callback
  pointer to `FUN_4017c3b4()`.
- `FUN_4017c3b4()` is the bridge from internal ESP32 Wi-Fi LED behavior to the
  MCU UART command `0xa129` via `humidifier_uart_set_wifi_led()`.
- `humidifier_uart_set_wifi_led()` normalizes the first parameter to a byte in
  `{0,1,2}` and builds a 6-byte MCU body:
  `[mode, arg2_lo, arg2_hi, arg3_lo, arg3_hi, arg4]`
- `FUN_4017c3b4()` computes `arg3` as `arg2 * count`, so the effective MCU
  body is:
  `[mode, period_lo, period_hi, total_lo, total_hi, extra]`
- The Wi-Fi LED behavior table is initialized in `FUN_4017c42c()` and currently
  decodes to these parameter tuples:
  - behavior `1` -> `(0, 75, 1, 0)`
  - behavior `2` -> `(2, 500, 1, 0)`
  - behavior `3` -> `(0, 125, 1, 0)`
  - behavior `4` -> `(2, 125, 1, 0)`
  - behavior `5` -> `(2, 200, 2, 0)`
  - behavior `6` -> `(0, 125, 1, 0)`
  - behavior `7` -> `(0, 125, 1, 0)`
  - behavior `8` -> `(0, 125, 1, 0)`
  - behavior `9` -> `(0, 125, 1, 0)`
  - behavior `10` -> `(0, 1000, 4, 0)`
  - behavior `11` -> `(1, 125, 1, 0)`
  - behavior `12` -> `(2, 125, 1, 10)`
  - behavior `13` -> `(0, 75, 1, 0)`
- High-confidence interpretations:
  - mode `2` behaves like a blinking/pulsing request
  - mode `1` behaves like a steady-on request
  - mode `0` behaves like an off/idle request
- That matches the manual well enough to make these working associations:
  - behavior `2`: pairing/config baseline (white flashing)
  - behavior `11`: connected/success baseline (white solid)
  - behaviors `3` / `13`: off or idle-not-connected baseline
  - behavior `12`: reset pattern
- Some behavior IDs in the table are still only partially interpreted because
  the exact visual semantics live in the MCU-side implementation of `0xa129`.

### Why the ESP32 stores the current power state during Wi-Fi button handling

- The helpers around `humidifier_uart_btn_act()` manipulate a small 3-byte RAM
  state block:
  - state `2` clears byte `0`
  - state `3` stores current `enabled` into byte `0`
  - a later status-update transition from `enabled=0 -> 1` sets byte `1`
- `FUN_4017c3b4()` consults those bytes plus current cfgnet state before
  deciding whether to emit `0xa129`.
- Working conclusion:
  - this is a guard/suppression mechanism so the ESP32 does not send redundant
    or visually wrong Wi-Fi LED commands during provisioning/power transitions,
    especially when the humidifier is off and then powers on mid-cfgnet.

### Current best end-to-end model

- The MCU owns the physical Wi-Fi button timing detection.
- At specific thresholds, the MCU emits `0xd102`/`0xd103` packets with a single
  state byte.
- The ESP32 ACKs those packets and interprets only the state byte:
  - `2`: first long-hold threshold reached
  - `3`: start config-network mode
  - `4`: factory reset
- When config mode or reset is entered, the ESP32 changes its internal network
  and cloud state machine, then usually drives the MCU's front-panel Wi-Fi
  indicator through outbound opcode `0xa129`.
- In direct-to-MCU lab captures, you will see the MCU-originated `0xd102` /
  `0xd103` frames, but not the ESP32-originated `0xa129` unless the real ESP32
  is also present on the bus or the tool begins emulating that behavior.

### 2026-04-16 follow-up: silent-mode 5-second Wi-Fi hold capture

Correlated files:

- shared-bus tool log:
  `tools/mcu_uart_lab/uart_log_2026-04-16_2028.log`
- ESP console log:
  `cutecom.log`

Key observations:

- With the tool in silent mode, a 5-second Wi-Fi hold now works normally.
- The shared-bus log shows:
  - marker `wifi hold 5` at `20:33:05.014764`
  - MCU button event `0xd102` state `2` at `20:33:10.263684`
  - MCU ACK for opcode `0xa129` at `20:33:10.344000`
  - MCU button event `0xd102` state `3` at `20:33:10.763338`
- The ESP console log shows the matching cfgnet entry:
  - `vesync_cfgnet_start: Enter config mode(3) interface.`
  - followed by repeated `Device is under config mode, return!`

Updated conclusions:

- The 5-second hold behavior in the manual is real and reproducible when the
  tool is not actively transmitting on the shared UART.
- State `3` is now very strongly confirmed as the cfgnet / pairing transition,
  not merely a pre-transition notice.
- The ACK for opcode `0xa129` immediately after state `2` is the first direct
  hardware evidence that the ESP32 responds to the Wi-Fi hold by sending a
  Wi-Fi LED command to the MCU.

Important topology note:

- The shared-bus adapter does not appear to be giving full-duplex visibility.
- In these captures we can clearly see MCU-originated frames and MCU ACKs for
  ESP32-originated commands, but not the corresponding ESP32 data frames
  themselves.
- Therefore:
  - the `0xa129` ACK at `20:33:10.344000` proves the ESP32 transmitted
    `0xa129`, even though the actual ESP32 TX frame is not visible on this tap
  - a second passive tap or a true duplex capture setup is still needed to
    recover the exact `0xa129` payload bytes

Further correlated behavior:

- Later in the same capture, after the unit is powered on during cfgnet, there
  is another MCU ACK for opcode `0xa129` at `20:33:36.095924`.
- This matches the static-analysis path in `humidifier_update_dev_status()`,
  where a power-state transition during cfgnet causes the ESP32 to refresh the
  Wi-Fi LED behavior.

### 2026-04-16 follow-up: swapped-pin ESP->MCU capture

The same log file (`tools/mcu_uart_lab/uart_log_2026-04-16_2028.log`) was later
extended with a swapped-pin capture that exposed actual ESP32 TX traffic.

This finally confirms the concrete `0xa129` Wi-Fi LED bodies:

- blinking / cfgnet command:
  - full frame:
    `a5 22 42 0a 00 35 01 29 a1 00 02 f4 01 f4 01 00`
  - app body:
    `[0x02, 0xf4, 0x01, 0xf4, 0x01, 0x00]`
  - decoded:
    `mode=2`, `param2=500`, `param3=500`, `param4=0`
- non-flashing baseline command:
  - full frame:
    `a5 22 40 0a 00 29 01 29 a1 00 00 7d 00 7d 00 00`
  - app body:
    `[0x00, 0x7d, 0x00, 0x7d, 0x00, 0x00]`
  - decoded:
    `mode=0`, `param2=125`, `param3=125`, `param4=0`

Correlated timing from that swapped-pin capture:

- `20:43:54.360025`: marker `pressing wifi for 5s now...`
- `20:44:00.292969`: ESP32 sends an ACK for incoming `0xd102`
- `20:44:00.294007`: ESP32 immediately sends
  `0xa129 body = [0x02, 0x01f4, 0x01f4, 0x00]`
- `20:44:05.319783`: marker `wifi flashing now`

Updated confidence:

- The earlier static-analysis mapping was correct:
  - behavior `2` really is the flashing cfgnet command and corresponds to
    `0xa129 body = [0x02, 0x01f4, 0x01f4, 0x00]`
  - one non-flashing idle/baseline behavior really does correspond to
    `0xa129 body = [0x00, 0x007d, 0x007d, 0x00]`
- This is no longer inference from the behavior table alone; it is now
  supported by live ESP32 TX capture.

### 2026-04-16 follow-up: review of marker-adjacent packet variants

Reviewed all saved `tools/mcu_uart_lab/uart_log_*.log` captures looking for
marker-adjacent traffic that is still not fully understood.

No truly unknown opcodes appear in these logs. The interesting remaining work
is on packet variants of already-known opcodes, especially `0xa129`.

Most useful unexplained/partially-explained `0xa129` Wi-Fi LED bodies seen in
`uart_log_2026-04-16_1955.log`:

- `00 4b 00 4b 00 00` at `19:57:58.114193`
  - appears right after boot / initial `0x4011`
  - likely a startup baseline/offline Wi-Fi LED pattern
- `02 7d 00 7d 00 00` at `20:00:26.874403`, `20:03:21.278945`,
  `20:04:35.590176`
  - a second blinking-style behavior distinct from cfgnet `02 f4 01 f4 01 00`
- `01 7d 00 7d 00 00` at `20:04:38.778694`
  - probably a steady or alternate Wi-Fi indicator state
- `01 00 00 00 00 00` at `20:10:47.000128`, `20:15:57.866661`,
  `20:16:01.161560`
  - seen around app-driven mode changes
  - likely another non-cfgnet Wi-Fi LED behavior

Marker-adjacent observations worth further physical testing:

- App set target humidity:
  - markers at `20:09:00` and `20:09:21` correlate cleanly with `0xa2e8`
    followed by `0x4011`
  - no hidden extra opcode appears there
- App/manual mist control:
  - markers at `20:10:46`, `20:11:01`, `20:11:18` correlate cleanly with
    `0xa260`
  - no hidden extra opcode appears there either
- App display toggles:
  - markers at `20:19:35` and `20:19:42` correlate with `0xa105` ACKs and a
    nearby `0xa129` ACK
  - this suggests display/app state transitions can indirectly trigger Wi-Fi
    LED refresh logic
- Physical display toggle on the unit:
  - markers at `20:20:50` and `20:21:03` show only `0x4012` state changes
  - no separate button-event opcode is visible for display toggles

Best next experiments from these logs:

- Passive boot capture of ESP32 TX only to map startup `0xa129`
  `00 4b 00 4b 00 00`
- Controlled network-state experiments to map:
  - `02 7d 00 7d 00 00`
  - `01 7d 00 7d 00 00`
  - `01 00 00 00 00 00`
- Repeat display/app-mode transitions while capturing ESP32 TX only, since
  those transitions appear to provoke Wi-Fi LED updates without new opcodes

### 2026-04-16 follow-up: factory-reset sequence in `uart_log_2026-04-16_2112.log`

This capture is an ESP32->MCU-direction view of a 15-second Wi-Fi-button hold
that culminates in a factory reset.

Observed sequence:

- `21:12:41.357916`: marker `powering unit up now`
- `21:12:48.038407`: ESP32 sends `0x4011` query status
- `21:12:48.142896`: ESP32 sends `0xa129 body = 00 4b 00 4b 00 00`
- `21:12:48.192774`: ESP32 sends `0xa129 body = 00 7d 00 7d 00 00`
- `21:13:26.883574`: while the unit is in standby / auto mode, ESP32 again
  sends `0xa129 body = 00 7d 00 7d 00 00`
- `21:13:43.756261`: marker `going to hold the wifi button for 15s`
- `21:13:49.822979`: ESP32 ACKs incoming `0xd102`
- `21:13:49.863760`: ESP32 sends cfgnet LED command
  `0xa129 body = 02 f4 01 f4 01 00`
- `21:13:59.903416`: ESP32 ACKs incoming `0xd103`
- `21:13:59.904346`: ESP32 sends
  `0xa129 body = 02 7d 00 7d 00 0a`
- `21:13:59.978770`: ESP32 sends `0xd101 body = 01`
- `21:14:03.102117`: ESP32 sends `0x4011` after reset/restart behavior
- `21:14:03.204682`: ESP32 again sends `0xa129 body = 00 4b 00 4b 00 00`

Key interpretation:

- `0xa129 body = 02 7d 00 7d 00 0a` is now strongly tied to factory reset.
- This matches the earlier Ghidra behavior-table inference for Wi-Fi LED
  behavior `12`, which was predicted to map to `(2, 125, 1, 10)`.
- The capture therefore supports:
  - `02 f4 01 f4 01 00` = cfgnet / pairing blink
  - `02 7d 00 7d 00 0a` = factory-reset LED behavior
- `0xd101 body = 01` appears immediately after the factory-reset LED command
  and before the post-reset startup sequence, so it is likely part of the
  reset / reboot path rather than normal cfgnet entry.

Open questions narrowed by this capture:

- `00 4b 00 4b 00 00` looks like a boot/startup Wi-Fi LED baseline
- `00 7d 00 7d 00 00` looks like a non-flashing standby/offline baseline
- the remaining unexplained `01 ...` Wi-Fi LED variants are likely unrelated
  to factory reset and should be investigated through app/network-state tests

### 2026-04-16 follow-up: temperature field confidence

Ambient conditions reported during reversing were approximately `20 C`.

The parsed MCU temperature field lines up well with that:

- early captures (`uart_log_2026-04-16_1659.log`,
  `uart_log_2026-04-16_1715.log`) consistently show `temp=19`
- mid-evening capture (`uart_log_2026-04-16_1955.log`) mostly shows
  `temp=18`, later rising to `temp=19`
- later capture (`uart_log_2026-04-16_2028.log`) shows a mix of `temp=19`
  and `temp=20`

Raw-byte consistency also supports the current parser:

- frames logged as `temp=18` carry byte `0x12` in status offset `13`
- frames logged as `temp=19` carry byte `0x13`
- frames logged as `temp=20` carry byte `0x14`

So the current interpretation of status byte `13` as an integer Celsius
temperature is now high confidence, though still not laboratory-validated.

### 2026-04-16 follow-up: humidity field correlation with app readings

`tools/mcu_uart_lab/uart_log_2026-04-16_2140.log` was later annotated with app
humidity readouts while the UART capture was taken from the opposite direction.

This strongly supports the current interpretation of status byte `10` as the
current humidity percentage:

- `21:45:51.469663`: MCU status shows `cur_hum=55`
- `21:45:51.484918`: marker says app reports `56%`

- `21:46:12.765061`: MCU query-status ACK shows `cur_hum=54`, `tgt_hum=80`
- `21:46:13.371486`: marker says app target was set to `80`

- `21:46:23.742532`: MCU status shows `cur_hum=56`
- `21:46:23.922035`: marker says app reports `54`

- `21:46:33.852725`: MCU status shows `cur_hum=60`
- `21:46:34.297537`: marker says app reports `56%`

- `21:46:41.998662`: MCU status shows `cur_hum=65`
- `21:46:42.467049`: marker says app reports `61%`

- `21:46:50.106006`: MCU status shows `cur_hum=69`
- `21:46:50.920100`: marker says app reports `66%`

- `21:46:58.223558`: MCU status shows `cur_hum=71`
- `21:47:00.455426`: marker says app reports `70`

- `21:47:06.301761` and `21:47:08.337662`: MCU status shows `cur_hum=73`
- `21:47:11.712779`: marker says app reports `73%`

Interpretation:

- The app humidity value tracks the MCU `cur_hum` field closely enough to make
  the byte-level mapping high confidence.
- The app is not perfectly synchronized to the latest MCU status update:
  - sometimes it is ahead or behind by about `1%`
  - during rapid humidity rise it can lag by several percent for a short time
- That behavior is more consistent with UI/cloud update latency or smoothing
  than with the parser using the wrong byte or wrong units.

So status byte `10` should now be treated as high-confidence current humidity in
percent, similar to the confidence level of the temperature byte.

### 2026-04-16 follow-up: provisioning-success Wi-Fi LED sequence

`tools/mcu_uart_lab/uart_log_2026-04-16_2140.log` captures the end of a normal
Wi-Fi provisioning flow, including the brief rapid-blink phase before the LED
becomes stable.

Observed sequence:

- `21:42:14.529899`: after ESP32 ACKs incoming `0xd102`, it sends
  `0xa129 body = 02 f4 01 f4 01 00`
  - same cfgnet/pairing blink command already seen in earlier captures
- `21:42:56.549320`: ESP32 sends
  `0xa129 body = 02 7d 00 7d 00 00`
  - this matches the Ghidra behavior-table tuple `(2, 125, 1, 0)`
- `21:43:06.000806`: ESP32 sends
  `0xa129 body = 01 7d 00 7d 00 00`
  - this matches the Ghidra behavior-table tuple `(1, 125, 1, 0)`
- `21:43:06.980547`: marker `wifi blink fast`
- `21:43:11.112709`: marker `wifi now stable`

Best interpretation:

- `02 f4 01 f4 01 00` remains the baseline pairing/config blink.
- `02 7d 00 7d 00 00` is the rapid-blink / final-provisioning phase.
- `01 7d 00 7d 00 00` is the stable provisioning-success / connected state.

This substantially resolves the previously open `0xa129` bodies:

- `02 7d 00 7d 00 00` now maps well to behavior `4`
- `01 7d 00 7d 00 00` now maps well to behavior `11`
- that in turn supports the earlier static-analysis inference that behavior
  `11` is the connected/success baseline

Immediately after the LED stabilizes, the ESP32 sends app/state-sync commands:

- `0xa105 body = [0x64]` (display on)
- `0xa2e8 body = [0x00, 0x2d]` (target humidity `45`)
- `0x4010 body = [0x2a, 0x30, 0x09, 0x05, 0x01, 0x00]`
  - auto target humidity `45`
  - auto-stop disabled
- `0xa000 body = [0x00]` (power off)

That suggests provisioning success is followed by a profile/state sync from the
ESP32/app side rather than only a Wi-Fi LED state change.

### 2026-04-16 follow-up: front-panel color versus manual mist level

Later in `tools/mcu_uart_lab/uart_log_2026-04-16_2140.log`, after the marker
`swap uart pins around again...`, the capture is again from the ESP32->MCU
direction and includes app actions annotated with observed front-panel colors.

Relevant sequence:

- `21:51:25.151500`: `0xa000 body = [0x01]` (power on)
- `21:51:33.655530`: `0xa260 body = [0x00, 0x01, 0x09]`
  - marker shortly after says front LED is blue
- `21:51:51.453551`: `0xa260 body = [0x00, 0x01, 0x04]`
  - marker shortly after says front LED is cyan
- `21:52:07.213769`: `0xa260 body = [0x00, 0x01, 0x01]`
  - marker shortly after says front LED is green
- `21:52:24.127005`: `0xa129 body = [0x01, 0x00, 0x00, 0x00, 0x00, 0x00]`
- `21:52:24.177679`: `0x4010 body = [0x4d, 0x53, 0x09, 0x05, 0x01, 0x00]`
  (auto mode)

Interpretation:

- The front-panel color changes track `0xa260` manual mist-level commands very
  closely.
- There is no separate outbound opcode here that looks like an explicit
  front-panel color command.
- That strongly suggests the MCU derives the front-panel green/cyan/blue
  indication locally from the commanded manual mist level.
- The observed mapping in this run is:
  - manual level `1` -> green
  - manual level `4` -> cyan
  - manual level `9` -> blue

This also supports the earlier conclusion that `0xa260` uses the raw/virtual
mist level representation directly rather than only a 3-level UI enum.

The `0xa129` frame seen when switching back to auto mode should still be
treated as Wi-Fi LED behavior, not as the front-panel color control path.

### 2026-04-16 follow-up: front-panel button path

In `tools/mcu_uart_lab/uart_log_2026-04-16_2140.log`, after the marker
`swap pins back again`, the capture is back on the MCU->ESP direction while the
front-panel power/mode button is pressed repeatedly.

Important result:

- There are no `0xd102` / `0xd103` button-event packets in this sequence.
- The MCU appears to handle the normal front-panel mode/power button locally and
  then informs the ESP32 only through asynchronous `0x4012` state updates.

Observed sequence:

- `21:55:20.524816`: marker `turn unit on from the front`
- `21:55:21.828819`: `0x4012` shows `enabled=1 mode=auto mist=1`

- `21:55:36.272750`: marker `press power once`
- `21:55:37.210772`: `0x4012` shows `enabled=1 mode=humidity mist=1`
- `21:55:40.828760`: marker says LED is green

- `21:55:53.570253`: marker `press power button again`
- `21:55:54.253521`: `0x4012` shows `enabled=1 mode=humidity mist=5`
- `21:55:58.524593`: marker says LED is cyan
- `21:56:16.567294`: marker says app has updated to show mist level `5`

- `21:56:24.206797`: marker `press power again`
- `21:56:23.950738` / `21:56:26.535272`: surrounding `0x4012` frames show
  `enabled=1 mode=humidity mist=9`
- `21:56:28.694189`: marker says LED is blue
- `21:56:35.356848`: marker says app reflects max level `9`

- `21:56:42.522964`: marker `power again`
- `21:56:39.257668` and later `0x4012` frames show `enabled=0`
- `21:56:48.559846`: marker says app reflects device is off

Interpretation:

- For normal user power/mist cycling, the state propagation path is:
  - user presses MCU-local button
  - MCU changes local state and front-panel color immediately
  - MCU emits `0x4012` state update(s)
  - ESP32 learns the new state from `0x4012`
  - app/cloud catches up later
- The Wi-Fi button path is different and does use dedicated `0xd102` / `0xd103`
  threshold/event packets.

## 2026-04-18: MCU Firmware Update Path Findings

Target in Ghidra remained `ota_1.elf` at
`/home/karl/Projects/levoit-re/fw/split/ota_1.elf`.

### Separate MCU firmware inventory exists

- `4011a224`: `vesync_device_info_init`
  - initializes two OTA inventory records in RAM.
  - the first record is plugin name `mcuFw` with OTA type `0x10`.
  - the second record is plugin name `mainFw` with OTA type `1`.
- `40119f80`: `vesync_device_get_fw_info_by_idx`
  - reads those 0x28-byte firmware-info records back out for reporting.
- `4011be5c`: `vesync_production_report_to_server`
- `401149cc`: `vesync_update_dev_info`
  - both include the `firmwareInfos` array and expose `pluginName`,
    `version`, `priority`, and `isMainFw` to the cloud/backend.
- `40114734`: `vesync_report_firm_up`
  - upgrade status reports also key off the same OTA record layout.

### MCU version source

- `4017891c`: `humidifier_update_dev_status`
  - still parses the fixed 15-byte MCU status blob.
  - on the first valid status frame, bytes `2.1.0` are formatted as the MCU
    version string `major.minor.patch`.
  - that version is stored with `vesync_device_update_fw_ver(0x10, ...)`, so
    OTA type `0x10` is definitively the MCU firmware slot.

### Cloud-triggered `upFirmware` path is main-firmware-only

- `401828f8`: `HandleBypassUpFirmware`
  - handles bypass method `upFirmware`.
  - compares the inbound `pluginName` against `FUN_40119f34(1)`, which resolves
    to the `mainFw` record, not `mcuFw`.
  - calls `FUN_4011a014(1, ...)`, again selecting OTA type `1`.
- Current conclusion:
  - the reachable cloud-triggered upgrade launcher in this firmware is wired to
    `mainFw`.
  - no equivalent recovered launcher for OTA type `0x10` / `mcuFw` was found in
    this pass.

### OTA worker has two branches

- `4011b7ec`: `ProcessMainFirmwareUpgrade`
  - this is the OTA task entry created by `vesync_ota_init()`.
  - branch 1:
    - calls `4017cbe4` when the selected OTA record's mode byte equals `1`.
    - that path is standard ESP32 self-OTA:
      - validates the Vesync 0x80-byte image header
      - `esp_ota_begin`
      - `esp_ota_write`
      - `esp_ota_end`
      - `esp_ota_set_boot_partition`
  - branch 2:
    - calls `4011d104` with `param_5 == 1` when the mode byte is not `1`.
    - that path downloads the image over HTTP and stages it into a partition
      named `storage`.
- `4017d184`: `vhal_ota_save_bin_file`
  - erases the `storage` partition on the first write and then appends
    downloaded chunks into flash.

### What was not found

- No recovered caller was found that launches the OTA task for firmware type
  `0x10` / `mcuFw`.
- No recovered routine was found that:
  - reads the staged image back out of the `storage` partition
  - packetizes it into a bulk UART bootloader/update protocol
  - streams it to the external humidifier MCU
- The recovered humidifier UART layer still only shows:
  - small control commands
  - status query / status update
  - production/testmode commands
  - MCU reboot
- No chunked raw-UART flashing path or MCU bootloader handshake has been
  identified yet.

### Current working conclusion

- This firmware definitely models the MCU firmware as a separate OTA target and
  reports its version independently.
- The firmware also contains a non-main OTA branch that downloads an image into
  a dedicated `storage` partition instead of writing directly into the ESP32 OTA
  partition.
- But the final ESP32 -> MCU flashing stage was not recovered in this image.
- Best current hypothesis:
  - either the MCU-update handoff is implemented elsewhere / indirectly and has
    not been resolved yet,
  - or this build contains only the staging/reporting pieces for MCU firmware
    update and not the final UART transfer logic.
