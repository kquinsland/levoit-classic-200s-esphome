"""Typed command builders for known humidifier opcodes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum

from levoit_mcu_lab.protocol.app import AppPacket

MIN_TARGET_HUMIDITY = 30
MAX_TARGET_HUMIDITY = 80
MIN_MIST_LEVEL = 1
MAX_MIST_LEVEL = 9


class Opcode(IntEnum):
    QUERY_STATUS = 0x4011
    SET_AUTO_MODE = 0x4010
    SET_POWER = 0xA000
    SET_DISPLAY = 0xA105
    SET_WIFI_LED = 0xA129
    SET_MANUAL_LEVEL = 0xA260
    SET_TARGET_HUMIDITY = 0xA2E8
    PRODUCTION_PROGRESS = 0xD004
    PRODUCTION_RESULT = 0xD005
    REBOOT_MCU = 0xD101


class MistPreset(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def level(self) -> int:
        return {
            MistPreset.LOW: 1,
            MistPreset.MEDIUM: 2,
            MistPreset.HIGH: 3,
        }[self]


@dataclass(slots=True, frozen=True)
class CommandSpec:
    """A named packet ready to send."""

    description: str
    packet: AppPacket
    ack_requested: bool = True


def ensure_target_humidity(target: int) -> int:
    if not (MIN_TARGET_HUMIDITY <= target <= MAX_TARGET_HUMIDITY):
        raise ValueError(
            "target humidity must be between "
            f"{MIN_TARGET_HUMIDITY} and {MAX_TARGET_HUMIDITY}"
        )
    return target


def ensure_mist_level(level: int) -> int:
    if not (MIN_MIST_LEVEL <= level <= MAX_MIST_LEVEL):
        raise ValueError(
            f"mist level must be between {MIN_MIST_LEVEL} and {MAX_MIST_LEVEL}"
        )
    return level


def build_query_status() -> CommandSpec:
    return CommandSpec("query status", AppPacket(opcode=Opcode.QUERY_STATUS))


def build_set_power(enabled: bool) -> CommandSpec:
    return CommandSpec(
        f"power {'on' if enabled else 'off'}",
        AppPacket(opcode=Opcode.SET_POWER, body=bytes([int(enabled)])),
    )


def build_set_display(enabled: bool) -> CommandSpec:
    return CommandSpec(
        f"display {'on' if enabled else 'off'}",
        AppPacket(opcode=Opcode.SET_DISPLAY, body=bytes([0x64 if enabled else 0x00])),
    )


def build_set_target_humidity(target: int) -> CommandSpec:
    normalized = ensure_target_humidity(target)
    return CommandSpec(
        f"set target humidity {normalized}",
        AppPacket(opcode=Opcode.SET_TARGET_HUMIDITY, body=bytes([0x00, normalized])),
    )


def build_set_manual_level(level: int) -> CommandSpec:
    normalized = ensure_mist_level(level)
    return CommandSpec(
        f"set manual mist level {normalized}",
        AppPacket(opcode=Opcode.SET_MANUAL_LEVEL, body=bytes([0x00, 0x01, normalized])),
    )


def build_set_mist_preset(preset: MistPreset) -> CommandSpec:
    return build_set_manual_level(preset.level)


def build_set_auto_mode(target: int, automatic_stop: bool) -> CommandSpec:
    normalized = ensure_target_humidity(target)
    body = bytes(
        [
            (normalized - 3) & 0xFF,
            (normalized + 3) & 0xFF,
            0x09,
            0x05,
            0x01,
            int(automatic_stop),
        ]
    )
    return CommandSpec(
        "set auto mode target "
        f"{normalized} automatic-stop {'on' if automatic_stop else 'off'}",
        AppPacket(opcode=Opcode.SET_AUTO_MODE, body=body),
    )


def build_set_wifi_led(mode: int, param2: int, param3: int, param4: int) -> CommandSpec:
    if mode not in {0, 1, 2}:
        raise ValueError("wifi LED mode must be 0, 1, or 2")
    body = bytes(
        [
            mode,
            param2 & 0xFF,
            (param2 >> 8) & 0xFF,
            param3 & 0xFF,
            (param3 >> 8) & 0xFF,
            param4 & 0xFF,
        ]
    )
    return CommandSpec(
        f"set wifi led mode {mode}",
        AppPacket(opcode=Opcode.SET_WIFI_LED, body=body),
    )


def build_reboot_mcu(reason: int = 0) -> CommandSpec:
    return CommandSpec(
        f"reboot MCU (reason=0x{reason & 0xFF:02x})",
        AppPacket(opcode=Opcode.REBOOT_MCU, body=bytes([reason & 0xFF])),
    )
