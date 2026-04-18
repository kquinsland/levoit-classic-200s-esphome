# Notes on pictures

There are two UARTs on the ESP32 PCB; one is broken out onto a 7 pin programming header and the other is the UART used to talk directly to the MCU.

The underside of the ESP32 PCB with the programming header:

![esp-32-pcb-backside](./pcb_dbg01.webp)

| Silk Label | Wire Color | Function                |
| ---------- | ---------- | ----------------------- |
| GND        | BLACK      | Ground                  |
| BOOT       | YELLOW     | GPIO0/Boot-Select       |
| `TSR` (?)  | WHITE      | ESP_EN                  |
| G          | PURPLE     | Ground                  |
| RX         | BLUE       | UART RX  (USB UART TXD) |
| TX         | GREEN      | UART TX (USB UART RXD)  |
| V          | ORANGE     | 3v3                     |

And directly on the ESP32 module, tapping into the MCU UART, we have:

![esp32-module-uart-tap](./pcb_dbg02.webp)

| ESP Module Pin | Wire Color | Function       |
| -------------- | ---------- | -------------- |
| GPIO17         | GREEN      | UART  (ESP_RX) |
| GPIO16         | WHITE      | UART  (ESP_TX) |

> [Note]
> The green and white wires used for the second UART are different from the green and white wires attached to the 7 pin header.
> I didn't have 9 distinct colors of wire...

## Confirming ESP32 UART

Wiring up the BLACK wire to the USB UART GND, the BLUE wire to the USB UART TXD, and the GREEN wire to the USB UART RXD and shorting the yellow and purple wires, I can confirm that I am able to talk to the ESP32 over the programming header UART.

For whatever reason, the bootloader doesn't stay active for very long.
I was only able to successfully talk to it if plugged the device in almost immediately after starting the `esptool` command.
Waiting for more than a second or two after power was applied and I could not reliably get the bootloader to respond.

```shell
❯ esptool --port /dev/ttyUSB1 --after no-reset-stub --verbose chip-id
esptool v5.1.0
Serial port /dev/ttyUSB1:
Connecting..............
Detecting chip type... ESP32
Connected to ESP32 on /dev/ttyUSB1:
Chip type:          ESP32-S0WD (revision v1.0)
Features:           Wi-Fi, BT, Single Core + LP Core, Vref calibration in eFuse, Coding Scheme None
Crystal frequency:  40MHz
MAC:                DE:AD:BE:EF:CA:FE

Uploading stub flasher...
Running stub flasher...
Stub flasher running.

Warning: ESP32 has no chip ID. Reading MAC address instead.
MAC:                DE:AD:BE:EF:CA:FE

Staying in flasher stub.
```
