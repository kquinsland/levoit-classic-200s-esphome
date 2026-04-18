"""Formatting helpers for CLI and TUI output."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from levoit_mcu_lab.engine.events import Direction, EngineEvent, EventKind
from levoit_mcu_lab.protocol.status import StatusBlob
from levoit_mcu_lab.protocol.transport import TransportFrame

KNOWN_OPCODE_MEANINGS = {
    0x4010: "set auto mode",
    0x4011: "query status",
    0x4012: "status update",
    0xA000: "set power",
    0xA105: "set display",
    0xA129: "set wifi led",
    0xA260: "set manual mist level",
    0xA2E8: "set target humidity",
    0xD004: "production progress",
    0xD005: "production result",
    0xD101: "reboot MCU",
    0xD102: "button event",
    0xD103: "button event",
    0xD104: "enter production test mode",
}


def format_hex(data: bytes) -> str:
    return " ".join(f"{byte:02x}" for byte in data)


def format_timestamp(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S.%f")


def format_direction(direction: Direction) -> str:
    return {
        Direction.RX: "RX",
        Direction.TX: "TX",
        Direction.INFO: "INF",
        Direction.ERROR: "ERR",
    }[direction]


def format_frame_summary(frame: TransportFrame) -> str:
    frame_type = "ACK" if frame.is_ack_frame else "DATA"
    return (
        f"{frame_type} flags=0x{frame.flags:02x} seq=0x{frame.sequence:02x} "
        f"len={frame.payload_length}"
    )


def format_status_blob_summary(status: StatusBlob) -> str:
    return (
        "state "
        f"enabled={int(status.enabled)} "
        f"water_lacking={int(status.water_lacking)} "
        f"mode={status.mode_name} "
        f"mist={status.mist_level} "
        f"cur_hum={status.current_humidity} "
        f"tgt_hum={status.target_humidity} "
        f"temp={status.current_temperature}"
    )


def describe_opcode(opcode: int) -> str:
    return KNOWN_OPCODE_MEANINGS.get(opcode, "unknown-opcode")


def event_has_unknown_decode(event: EngineEvent) -> bool:
    if event.kind is EventKind.PARSE_ERROR or event.direction is Direction.ERROR:
        return True
    if event.app_packet is None:
        return event.kind in {EventKind.FRAME, EventKind.ACTION}
    return describe_opcode(event.app_packet.opcode) == "unknown-opcode"


def event_display_signature(event: EngineEvent) -> tuple[Any, ...]:
    if event.app_packet is not None:
        return (
            event.direction.value,
            event.kind.value,
            event.transport_frame.flags if event.transport_frame is not None else None,
            event.transport_frame.is_ack_frame
            if event.transport_frame is not None
            else None,
            event.app_packet.opcode,
            event.app_packet.status,
            len(event.app_packet.body),
        )
    if event.transport_frame is not None:
        return (
            event.direction.value,
            event.kind.value,
            event.transport_frame.flags,
            event.transport_frame.is_ack_frame,
            event.transport_frame.payload_length,
        )
    return (
        event.direction.value,
        event.kind.value,
        bool(event.status_blob),
        event.message,
    )


def format_event_line(event: EngineEvent, *, include_raw: bool = True) -> str:
    parts = [format_timestamp(event.timestamp), format_direction(event.direction)]
    if include_raw:
        parts.append(format_hex(event.raw_bytes) if event.raw_bytes else "-")
    parts.append(event.kind.value.upper())
    if event.transport_frame is not None:
        parts.append(format_frame_summary(event.transport_frame))
    if event.app_packet is not None:
        parts.append(
            f"opcode=0x{event.app_packet.opcode:04x} "
            f"status=0x{event.app_packet.status:02x} "
            f"meaning={describe_opcode(event.app_packet.opcode)}"
        )
    elif event.kind in {EventKind.FRAME, EventKind.ACTION}:
        parts.append("unknown-frame-or-action")
    if event.status_blob is not None:
        parts.append(format_status_blob_summary(event.status_blob))
    if event.message:
        parts.append(event.message)
    return " | ".join(parts)


def format_event_detail(event: EngineEvent, *, include_raw: bool = True) -> str:
    lines = [format_event_line(event, include_raw=include_raw)]
    if event.app_packet is not None and event.app_packet.body:
        lines.append(f"body: {format_hex(event.app_packet.body)}")
    if event.status_blob is not None:
        lines.append(format_status_blob(event.status_blob))
    return "\n".join(lines)


def format_status_blob(status: StatusBlob) -> str:
    return "\n".join(
        [
            f"version: {status.version_string}",
            f"enabled: {status.enabled}",
            f"container_present: {status.container_present}",
            f"water_lacking: {status.water_lacking}",
            f"auto_stop_status: {status.auto_stop_status}",
            f"display_enabled: {status.display_enabled}",
            f"fog_status: {status.fog_status}",
            f"target_humidity: {status.target_humidity}",
            f"current_humidity: {status.current_humidity}",
            f"mode: {status.mode_name}",
            f"mist_level: {status.mist_level}",
            f"current_temperature: {status.current_temperature}",
            f"other_exception: 0x{status.other_exception:02x}",
        ]
    )


def is_error_event(event: EngineEvent) -> bool:
    return event.direction is Direction.ERROR or event.kind is EventKind.PARSE_ERROR
