# First impressions

FCC Docs to [confirm](https://fccid.io/2ARBY-CLASSIC-200S/Internal-Photos/09-Classic-200S-IntPho-4884343) that it features an ESP32.

Before risking damage by opening, check network and hopefully an OTA update URL in the pcap.

From `artifacts/humid.pcap`:

- Standard DHCP discovery, identifies as `Levoit-Humidifier`
- Seems to have at least _some_ IPv6 support
  - router/neighbor solicitations; not supported on my lab network at this point in time
- Does basic DNS for:
  - `vdmpmqtt.vesync.com: type A, class IN`
  - `fw.vesync.com: type A, class IN`
  - `ntp.vesync.com: type A, class IN`
- MQTT, using TLS
  - Does not appear to be mutual, the MQTT broker offers a certificate with `*.vesync.com` for the SAN.
- A firmware update, done over plain-text http!

```text
GET /WiFiBTOnboardingNotify_AirHumidifier_Classic200S_US/v1.2.10/classic200s_US_ota_v1.2.10.rel.bin HTTP/1.1
User-Agent: ESP32 HTTP Client/1.0
Host: fw.vesync.com
Content-Length: 0
```

Preserve the fw and _initial_ peek inside:

```shell
❯ shasum -a 256 classic200s_US_ota_v1.2.10.rel.bin
9e5c3b1004c4e445c4c965688100d1e722ca155f713df1e33ec28194ff91a0c7  classic200s_US_ota_v1.2.10.rel.bin
❯ strings classic200s_US_ota_v1.2.10.rel.bin > classic200s_US_ota_v1.2.10.rel.bin.strings
```

And it looks like there's a lot of debug/log strings. Function names may have been stripped.

## Dump the flash

Turns out, the vcc rail on the PCB is for 3v3 and not 5v. That ESP32 is toast but the flash chip is still readable.

```shell
❯ sudo flashrom --chip W25Q64.W --verbose --programmer ch341a_spi --read oem_dump.bin --force
# <...>
Device revision is 3.0.4
The following protocols are supported: SPI.
Probing for Winbond W25Q64.W, 8192 kB: probe_spi_rdid_generic: id1 0x20, id2 0x4016
No EEPROM/flash device found.
Force read (-f -r -c) requested, pretending the chip is there:
Probing for Winbond W25Q64.W, 8192 kB: Assuming Winbond flash chip "W25Q64.W" (8192 kB, SPI) on ch341a_spi.
Please note that forced reads most likely contain garbage.
Reading flash... done.
```

The chip is not [_officially_ supported but it looks like a clone of a chip](https://ticket.coreboot.org/issues/371?tab=history) that is supported.
In any case `--force` appears to have worked:

```shell
❯ wc -l oem_dump.bin.strings
63032 oem_dump.bin.strings
❯ wc -l classic200s_US_ota_v1.2.10.rel.bin.strings
16166 classic200s_US_ota_v1.2.10.rel.bin.strings
```

## Next Steps

Ghidra still has _limited_ support for ESP32 blobs, there are some resources, though:

- <https://olof-astrand.medium.com/reverse-engineering-of-esp32-flash-dumps-with-ghidra-or-ida-pro-8c7c58871e68>

- <https://github.com/Ebiroll/ghidra-xtensa>

- <https://flaviutamas.com/2021/reversing-emporia-vue-2>
