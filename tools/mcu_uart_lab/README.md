# Levoit MCU Lab

Python lab tool for talking directly to the humidifier MCU over UART.

## Purpose

This tool exists to validate the recovered ESP32<->MCU protocol against real
hardware. It can:

- decode live traffic
- send typed control commands
- display parsed status updates
- log all traffic to a text file with timestamps, directions, raw bytes, and
  decoded meaning
- run as a Textual TUI or as a simple CLI

## Quick Start

```bash
cd tools/mcu_uart_lab
uv sync
uv run mcu-lab tui --port /dev/ttyUSB0 --baud 9600 --poll-seconds 1
```

## Examples

```bash
uv run mcu-lab control --port /dev/ttyUSB0 --poll-seconds 1 query-status
uv run mcu-lab control --port /dev/ttyUSB0 --poll-seconds 1 power on
uv run mcu-lab control --port /dev/ttyUSB0 --poll-seconds 1 display off
uv run mcu-lab control --port /dev/ttyUSB0 --poll-seconds 1 mist high
uv run mcu-lab control --port /dev/ttyUSB0 --poll-seconds 1 target 55
uv run mcu-lab control --port /dev/ttyUSB0 --poll-seconds 1 auto 55 on
uv run mcu-lab send --port /dev/ttyUSB0 --opcode 0x4011
uv run mcu-lab decode --hex "a5 22 01 04 00 e1 01 11 40 00"
uv run mcu-lab tui --port /dev/ttyUSB0 --poll-seconds 0
```

## Notes

- The current protocol model assumes `9600 baud`.
- Live serial modes poll `0x4011` every `1.0` second by default.
  Use `--poll-seconds 0` to disable periodic polling.
- If a poll or command never receives its ACK, the tool now expires that
  pending transaction after about `2.5` seconds so polling does not wedge
  permanently.
- Live serial modes write a text log by default to
  `tools/mcu_uart_lab/uart_log_YYYY-MM-DD_HHMM.log`.
  Use `--log-file path/to/custom.log` to override it.
- Each log line includes a precise timestamp, direction, raw packet bytes in
  hex, and any available decode summary.
- In the TUI:
  - press `p` to toggle polling on or off
  - press `r` to cycle raw byte display between `auto`, `always`, and `never`
  - press `s` to toggle silent listen-only mode
  - press `t` to insert a manual log marker
  - use the `poll-seconds` input to change the interval live
  - enter `0` in that input to disable polling
- TUI raw byte display defaults to `auto`, which shows full packet hex only for
  first-seen packet shapes and unknown traffic. The text log always includes
  the full raw packet bytes.
- TUI silent mode is true listen-only operation: no periodic polling, no manual
  commands, and no auto-ACK frames are transmitted while it is enabled.
- Typed mist control currently maps `low|medium|high` to direct levels
  `1|2|3`, which should be treated as a best current hypothesis until the real
  hardware confirms it.
