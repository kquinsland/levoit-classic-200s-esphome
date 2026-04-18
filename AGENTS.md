# Repository Guidelines

## Project Structure & Module Organization

`fw/` holds the primary artifacts: the vendor OTA image, the raw SPI flash
dump, checksum files, extracted strings, and the reconstructed
`fw/split/ota_1.elf`. Treat the original `.bin` files as immutable evidence.
`ghidra/project/` contains the active reverse-engineering workspace, while
`ghidra/plugins/` and `ghidra/ghidra-xtensa/` hold the ESP32 loader, MCP
bridge, and Xtensa tooling used to analyze it. `docs/notes.md` is the running
lab notebook. `humid.pcap` is the captured device traffic and should be used
alongside the firmware when tracing ESP32-to-cloud and ESP32-to-MCU behavior.

## Build, Analysis, and Development Commands

Run `mise install` first to provision the pinned local tools from
`mise.toml`. Start the Ghidra MCP bridge with
`uv run ghidra/plugins/mcp/bridge_mcp_ghidra.py`. Common ESP32 artifact
workflows live in `ghidra/ghidra-xtensa/esp-tools/esp32_image_parser/`:

```bash
python3 \
  ghidra/ghidra-xtensa/esp-tools/esp32_image_parser/esp32_image_parser.py \
  show_partitions fw/oem_dump.bin
python3 \
  ghidra/ghidra-xtensa/esp-tools/esp32_image_parser/esp32_image_parser.py \
  create_elf fw/oem_dump.bin -partition ota_1 -output fw/split/ota_1.elf
python3 \
  ghidra/ghidra-xtensa/esp-tools/esp32_image_parser/esp32_image_parser.py \
  dump_nvs fw/oem_dump.bin -partition nvs -nvs_output_type json
```

For ESPHome work, keep `esphome/example.yaml` as the published git-based
example. For local compile/run testing, render `esphome/testing.yaml` with
`mise run render-test` and use that generated file for validation so the local
component sources are tested instead of the GitHub checkout.

Run `mise exec -- markdownlint-cli2 AGENTS.md` after changing this guide or any
new Markdown files you add.

## Coding Style & Naming Conventions

For Python helpers, use 4-space indentation, keep functions small, and prefer
explicit names tied to the hardware domain (`uart_bridge`, `fan_pwm`,
`atomizer_enable`) over generic RE placeholders. Preserve vendor filenames for
source artifacts, and use suffixes for derived outputs: `.strings`, `.sha256`,
`_out.bin`, `.elf`. Add short comments only where an address, register map, or
packet field would otherwise be ambiguous.

## Validation Guidelines

There is no formal test suite. Validate changes by rerunning the exact
extraction or parsing command that produced the artifact you touched, then
inspect the output for deterministic paths, partition names, and sizes. If you
edit Python, run `python -m py_compile <file>` before finishing.

## Security, Evidence, and Contribution Expectations

`fw/nvs_oem.json` and `humid.pcap` may contain credentials, MAC addresses, MQTT
hosts, and device identifiers; redact before sharing externally. This workspace
currently has no `.git` metadata, so follow concise imperative commit style if
it is later imported into a repository, and include proof in reviews: Ghidra
addresses, strings, packet offsets, screenshots, or command transcripts that
support the conclusion.
