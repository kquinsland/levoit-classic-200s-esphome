The ultimate goal is to come up with an ESPHome based firmware that can replace the factory firmware running on the ESP32 in this humidifier.

The device features:

A humidity and temperature sensor and a binary water level sensor
An atomizer and a fan.
Two buttons on the front, each with a LED backlight. (LED is multi-color in one case)

The LEDs can be turned on and off (so the device emits no light in a dark room); this is the "display" mode (on/off).
The device can operate in a manual mode where the user sets a desired level of humidity and the device runs until either power is cut or the water runs out.
The device also has an automatic mode where the user sets a desired level of humidity and the device maintains that level by turning on and off as needed.
The device also has an "auto-off" feature where it will turn itself off after reaching the desired humidity level in auto mode.

For details on the product functionality, please see the following documents:

- docs/LEVOIT_Classic_200S_USER_MANUAL.pdf

So the ESPHome firmware needs to report the

- current humidity and temperature
- current water level (binary)
- current mode (manual/auto)
- Display mode (on/off)

And it needs to be able to control the device by:

- setting the mode (manual/auto)
- setting the desired humidity level
- setting the display mode (on/off)

Be aware that the user can change the state of the device through the front buttons / display; the ESPHome firmware needs to be able to read the current state of the device and report it correctly, even if the state was changed through the front buttons.


The task is two fold:

- Create a component in the `esphome/components` directory
- Create a basic proof of concept ESPHome configuration in `esphome/example.yaml` that uses the component. This proof of concept should contain the bare minimum required to get ESPHome to compile but still fully feature/demonstrate the custom component's functionality. The intent is to show how to use the custom component in a real ESPHome configuration where the end user will know/infer that they need to extend it with their own WiFi and MQTT and HomeAssitant ... etc configurations.

For background and context:

Information about how the main ESP32 communicates with the house keeping MCU can be found in the following documents:

- docs/codex-notes.md
- docs/protocol.md

And a tool that implements the protocol correctly can be found here:

- tools/mcu_uart_lab

If - somehow - all of that is insufficient, the factory firmware is still loaded in Ghidra which can be accessed via MCP server.

Information about how to create an ESPHome component can be found in the following documents:
https://esphome.io/components/external_components/#external-components_git
https://esphome.io/components/uart/

There are also several examples of how to create a UART based component in the ESPHome codebase and via google/git-hub.

Before starting, please read the above documents and do any research you feel is necessary. Then, in the `clarifying questions` section below, ask any questions you have about the task or the background information.
I will answer / clarify as needed.
Once that's done, present a plan for how you will implement the component and the example configuration, and then implement it.

To aid you in development and testing the following environment has been set up:

- The python aspect of ESPHome code can be formatted and linted and typed checked with `ruff` and `ty`.
- The YAML aspect of ESPHome code can be linted with `yamllint`.
- The C++ aspects of ESPHome can be formatted with `clang-format` and `clang-tidy`.
- A dev ESP32 device has been connected to the computer and can be flashed with the ESPHome firmware for testing. You can use the `esphome` command line tool to flash the firmware to the device and monitor the logs, specifically with this command: `uvx --with=fatfs-ng --with=littlefs-python --with=pip esphome@2026.04 run esphome/example.yaml --device=/dev/ttyUSB1`

## Clarifying Questions


1. `or should I force it into the simpler manual/auto + desired humidity abstraction from PROBLEM.md?`

Good catch! In ESPHome, this should be a drop-down select component to pick between the mode. Unfortunately ESPHome doesn't really have a way to communicate to home-assistant that the input from one control (like, say, the 1-9 intensity level) is only relevant when another control (the mode) is set to a specific value (manual). So, the best we can do is have the mode be a drop-down select with options like "off", "manual", "auto", and then have the desired humidity level be a separate input that is always visible but only has an effect when the mode is set to "auto" and a 1-9 slider that only applies when the device is in manual mode.
    We can also add some documentation in the ESPHome component to explain this to the user and emit WARN/INFO level logs when the user tries to set the desired humidity level while in manual mode or tries to set the intensity level while in auto mode, just to make it clear that those inputs won't have any effect in those modes.

2. `For the reported "current mode" should I normalize everything`. The OEM app always shows the current temperature and humidity. If the device is in manual mode, the app shows a slider with a 1-9 level for the intensity of the atomizer/fan. If the device is in auto mode, the app shows a slider with a 30-80% level for the desired humidity and shows the user an auto-mode toggle (to enable or disable the power down when target hit mode). The app also has a toggle that allows for turning the display on and off as well as the unit on/off. The ESPHome component should mimic this as closely as possible.

3. `For the proof-of-concept YAML...`

The proof of concept should exercise every feature of the component. This is to fully document the capabilities as well as provide as a reference / compile check for the component.

Additionally, add some diagnostic entities that indicate the count of packet decode failures. The idea is that this counter should always be zero but if it ever jumps from $previousValue, the user can look through the logs around the same @timestamp to see what went wrong with the packet decoding.
