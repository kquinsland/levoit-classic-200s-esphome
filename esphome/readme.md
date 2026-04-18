# ESPHome Component

![Device in Home Assistant](../docs/pics/home-assistant01.webp)

## Flashing

Disassembling the unit is outside the scope of this document but is straight forward.

Once you can extract the ESP32/MCU board from the base, you can [connect to the ESP32 UART with the 7 pin header on the back of the PCB](../docs/pics/pic-notes.md)

**I would strongly suggest making a full backup of the original firmware before flashing the ESPHome firmware**.
I would actually suggest backing up the ESP32 twice and comparing the hashes to make sure you got a good dump before proceeding with flashing the ESPHome firmware.

This will allow you to restore the original firmware if something goes wrong or if you want to revert back to the original functionality for any reason.

Regardless, you can then flash the ESP32 on the PCB.
I would suggest testing things out before desoldering the wires and buttoning the device back up:

![device-under-test](../docs/pics/dut01.webp)

You can't see it in this picture, but the `EN` pin on the ESP32 is connected to `GND` so it's disabled.
I am using the little blue ESP32 module to run the ESPHome firmware during development/testing.

Desolder the wires and button the device back up and you should be good to go.

## Using

See a "ready to go" example configuration in [`example.yaml`](example.yaml) that demonstrates how to use the component in a real ESPHome configuration.
You can use this as a starting point for your own configuration, but be sure to add your own WiFi, MQTT, and Home Assistant configurations as needed.

Other than that, the component is pretty easy to configure.
Very sane defaults were chosen for the various sensors and entities so a functional configuration is as simple as:

```yaml
uart:
    id: mcu_uart
    # The MCU expects 9600/8n1
    # It will expect the ESP to transmit out of GPIO17 so make sure you get this right!
    tx_pin: GPIO17
    rx_pin: GPIO16
    baud_rate: 9600
    rx_buffer_size: 512

levoit_humidifier:
    id: humidifier
    uart_id: mcu_uart
    update_interval: 5s

    # The MCU sends a packet to the ESP32 when the WiFi button is pressed and held for different intervals.
    # A brief tap of the WiFi button toggles the display on and off and does not send a button event packet to the ESP32.
    # After 5 seconds, the MCU sends - in **quick** succession - a button event packet with code 2, then when you lift your
    #   finger off the button, it sends event packet with code 3.
    # The OEM firmware did not differentiate between code 2 and 3; either would send it into WiFi config mode.
    # The MCU also sends an event at 15 seconds which was meant to trigger a factory reset. Shortly after this
    #    the MCU will power the mister/fan/display off; presumably because it's expecting the ESP32 to wipe the user data.
    # Fortunately, the MCU doesn't know/care about weather or not the ESP32 is provisioned!
    # This means that we can send a packet to the MCU and it will do the needful.
    on_button_event:
        then:
            - lambda: |-
                  switch (button_code) {
                    case 2:
                      ESP_LOGI("levoit_humidifier.demo",
                               "Handling first long-hold threshold button event");
                      break;
                    case 3:
                      ESP_LOGI("levoit_humidifier.demo",
                               "Handling Wi-Fi config / 5-second hold button event");
                      break;
                    case 4:
                      ESP_LOGI("levoit_humidifier.demo",
                               "Handling factory reset / 15-second hold button event");
                      break;
                    default:
                      ESP_LOGI("levoit_humidifier.demo",
                               "Handling unknown MCU button event code %u",
                               button_code);
                      break;
                  }

    # The unit has a basic temp/RH sensor just below the "essential oil" tray on the back of the base. The MCU uses this for the auto/target mode but
    #   it also reports the value to the ESP so we may as well expose it as sensors.
    current_humidity:
        name: "Current Humidity"

    temperature:
        name: "Current Temperature"

    # Diagnostic text sensor showing the housekeeping MCU firmware version.
    # I can only confirm that this works for me, on my machine with version 1.0.9 of the MCU firmware.
    mcu_firmware_version:
        name: "MCU Firmware Version"

    # The device has a single magnetic sensor that detects if a float is present. The float is attached to the tank, not tha basin so this is really a "everything is fine" OR "the tank is either empty or not properly seated" sensor.
    water_lacking:
        name: "Out Of Water"

    # This is the device mode toggle: off/manual/auto
    power:
        name: "Power"

    # Weather or not the two LEDs on the front of the device are on/off.
    display:
        name: "Display"

    # The MCU will turn the device off after reaching the target humidity level in auto mode if auto-off is enabled.
    auto_stop:
        name: "Auto Stop"

    # off/auto/manual
    mode:
        name: "Mode"

    # If in auto mode, the MCU will select an intensity level based on the current humidity and the target humidity.
    target_humidity:
        name: "Target Humidity"
        mode: slider

    # The front panel only allows you to toggle between auto and manual (level 1, 5, 9) modes.
    # The OEM app lets you select from 1-9 though.
    manual_intensity:
        name: "Manual Intensity"
        mode: slider

    # Useful for debugging / diagnostics. This counter should always be zero.
    packet_decode_failures:
        name: "Packet Decode Failures"
```

> [!NOTE]
> ESPHome [does not _yet_ have native `humidifier` class](https://github.com/esphome/esphome/pull/6678) components so this is implemented as a custom component that exposes a mix of `switch`, `sensor`, and `text_sensor` entities.

## Quirks

As far as I can tell, the ESP32 does not have a reliable way to explicitly inquire about the state of the unit.
Most of the state is only reported by the MCU when it changes or on a regular interval when the unit is powered on and running.
This means that you may observe some discrepancy between the actual state of the unit and what ESPHome things / Home Assistant shows.
This also means that the `update_interval` is mostly a backstop;' Lowering it is not the main way to improve responsiveness.

- If you use ESPHome to power the device and display off, then use ESPHome to power the device back on, the MCU will revert to auto mode / the display will turn back on, but the ESPHome component will not know about this until the next refresh cycle when it will command the display back to the mode it thinks the display has been in this entire time; off. You won't have this issue if you power on from the device, that immediately sends a packet to the ESP32 which includes the state of the display and the mode, so ESPHome will be in sync with the device.

- The state of the `water_lacking` flag is only sent to the ESP32 when the device is powered up. If the unit runs out of water, you power it off, refill it, and leave it off, ESPHome may continue to show `water_lacking` until the device is powered back on and reports a fresh status packet.

- The MCU only sends packets to the ESP when the WiFI button is pressed/held/released after fixed durations. As far as I can tell, you will only get notified when the button is pressed for 5s and again after you release it. You will also get a notification when the button is held for 15s.
- A 5-second Wi-Fi-button hold produces two events in quick succession: code

## Other things to consider

You _may_ want to hook into the ESPHome [`ota.on_begin` hook](https://esphome.io/components/ota/#configuration-variables) to send a command to the MCU to power down while the OTA is in progress.
As far as I can tell, there's no _risk_ to the ESP32 from the MCU while an OTA is in progress but it might be a good idea to tell the MCU to power the unit off and chill out until the OTA is done in case the ESP32 gets bricked during the update.
