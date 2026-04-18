"""Operator-friendly command parsing shared by the CLI and TUI."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from levoit_mcu_lab.protocol.app import AppPacket
from levoit_mcu_lab.protocol.commands import (
    CommandSpec,
    MistPreset,
    build_query_status,
    build_reboot_mcu,
    build_set_auto_mode,
    build_set_display,
    build_set_manual_level,
    build_set_mist_preset,
    build_set_power,
    build_set_target_humidity,
    build_set_wifi_led,
)


@dataclass(slots=True, frozen=True)
class ParsedControlAction:
    """A parsed control action."""

    spec: CommandSpec


class ControlParseError(ValueError):
    """Raised when operator input cannot be turned into a command."""


def parse_bool_token(token: str) -> bool:
    normalized = token.lower()
    if normalized in {"on", "true", "1", "yes"}:
        return True
    if normalized in {"off", "false", "0", "no"}:
        return False
    raise ControlParseError(f"expected on/off, got {token!r}")


def parse_control_tokens(tokens: Sequence[str]) -> ParsedControlAction:
    if not tokens:
        raise ControlParseError("no control command given")

    head = tokens[0].lower()

    if head in {"query-status", "query", "status"}:
        return ParsedControlAction(build_query_status())

    if head == "power":
        if len(tokens) != 2:
            raise ControlParseError("usage: power on|off")
        return ParsedControlAction(build_set_power(parse_bool_token(tokens[1])))

    if head == "display":
        if len(tokens) != 2:
            raise ControlParseError("usage: display on|off")
        return ParsedControlAction(build_set_display(parse_bool_token(tokens[1])))

    if head == "mist":
        if len(tokens) != 2:
            raise ControlParseError("usage: mist low|medium|high")
        preset = MistPreset(tokens[1].lower())
        return ParsedControlAction(build_set_mist_preset(preset))

    if head == "manual-level":
        if len(tokens) != 2:
            raise ControlParseError("usage: manual-level <1..9>")
        return ParsedControlAction(build_set_manual_level(int(tokens[1], 0)))

    if head == "target":
        if len(tokens) != 2:
            raise ControlParseError("usage: target <30..80>")
        return ParsedControlAction(build_set_target_humidity(int(tokens[1], 0)))

    if head == "auto":
        if len(tokens) != 3:
            raise ControlParseError("usage: auto <30..80> on|off")
        return ParsedControlAction(
            build_set_auto_mode(int(tokens[1], 0), parse_bool_token(tokens[2]))
        )

    if head == "wifi-led":
        if len(tokens) != 5:
            raise ControlParseError("usage: wifi-led <mode> <param2> <param3> <param4>")
        return ParsedControlAction(
            build_set_wifi_led(
                int(tokens[1], 0),
                int(tokens[2], 0),
                int(tokens[3], 0),
                int(tokens[4], 0),
            )
        )

    if head == "reboot":
        reason = int(tokens[1], 0) if len(tokens) == 2 else 0
        return ParsedControlAction(build_reboot_mcu(reason))

    raise ControlParseError(f"unknown control command: {head}")


def raw_app_packet(opcode: int, *, status: int = 0, body: bytes = b"") -> CommandSpec:
    return CommandSpec(
        description=f"raw opcode 0x{opcode:04x}",
        packet=AppPacket(opcode=opcode, status=status, body=body),
    )
