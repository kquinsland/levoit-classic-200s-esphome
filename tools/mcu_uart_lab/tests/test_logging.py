from datetime import datetime

from levoit_mcu_lab.capture.session_log import SessionLogWriter
from levoit_mcu_lab.config import default_uart_log_path
from levoit_mcu_lab.engine.events import Direction, EngineEvent, EventKind
from levoit_mcu_lab.protocol.app import AppPacket
from levoit_mcu_lab.protocol.pretty import (
    event_display_signature,
    event_has_unknown_decode,
    format_event_line,
    format_hex,
    format_timestamp,
)
from levoit_mcu_lab.protocol.transport import TransportFrame


def test_format_event_line_includes_timestamp_direction_hex_and_decode() -> None:
    frame = TransportFrame(flags=0x22, sequence=0x01, payload=b"\x01\x11\x40\x00")
    event = EngineEvent(
        timestamp=1_713_486_896.123456,
        direction=Direction.RX,
        kind=EventKind.FRAME,
        raw_bytes=frame.to_bytes(),
        transport_frame=frame,
        app_packet=AppPacket(opcode=0x4011, status=0, body=b""),
        message="ACK for query status",
    )

    line = format_event_line(event)

    assert line.startswith(f"{format_timestamp(event.timestamp)} | RX |")
    assert format_hex(frame.to_bytes()) in line
    assert "opcode=0x4011 status=0x00 meaning=query status" in line
    assert "ACK for query status" in line


def test_format_event_line_can_hide_raw_bytes() -> None:
    frame = TransportFrame(flags=0x22, sequence=0x01, payload=b"\x01\x11\x40\x00")
    event = EngineEvent(
        timestamp=1_713_486_896.123456,
        direction=Direction.RX,
        kind=EventKind.FRAME,
        raw_bytes=frame.to_bytes(),
        transport_frame=frame,
        app_packet=AppPacket(opcode=0x4011, status=0, body=b""),
    )

    line = format_event_line(event, include_raw=False)

    assert line.startswith(f"{format_timestamp(event.timestamp)} | RX | FRAME |")
    assert format_hex(frame.to_bytes()) not in line


def test_format_event_line_marks_unknown_frame() -> None:
    frame = TransportFrame(flags=0x22, sequence=0x10, payload=b"\xff\x00")
    event = EngineEvent(
        timestamp=1_713_486_896.0,
        direction=Direction.RX,
        kind=EventKind.FRAME,
        raw_bytes=frame.to_bytes(),
        transport_frame=frame,
    )

    line = format_event_line(event)

    assert "unknown-frame-or-action" in line
    assert format_hex(frame.to_bytes()) in line


def test_event_unknown_decode_and_signature_helpers() -> None:
    known = EngineEvent(
        timestamp=1.0,
        direction=Direction.RX,
        kind=EventKind.FRAME,
        transport_frame=TransportFrame(
            flags=0x22,
            sequence=0x01,
            payload=b"\x01\x11\x40\x00",
        ),
        app_packet=AppPacket(opcode=0x4011, status=0, body=b""),
    )
    unknown = EngineEvent(
        timestamp=2.0,
        direction=Direction.RX,
        kind=EventKind.FRAME,
        transport_frame=TransportFrame(flags=0x22, sequence=0x02, payload=b"\xff\x00"),
    )

    assert event_has_unknown_decode(known) is False
    assert event_has_unknown_decode(unknown) is True
    assert event_display_signature(known) == (
        "rx",
        "frame",
        0x22,
        False,
        0x4011,
        0,
        0,
    )


def test_default_uart_log_path_uses_expected_filename_format() -> None:
    path = default_uart_log_path(now=datetime(2026, 4, 16, 18, 45))

    assert path.name == "uart_log_2026-04-16_1845.log"


def test_session_log_writer_writes_formatted_lines(tmp_path) -> None:
    path = tmp_path / "session.log"
    writer = SessionLogWriter(path)
    try:
        writer.write_event(
            EngineEvent(
                timestamp=1_713_486_896.5,
                direction=Direction.INFO,
                kind=EventKind.MARKER,
                message="starting to hold WiFi button",
            )
        )
    finally:
        writer.close()

    contents = path.read_text(encoding="utf-8")
    expected = (
        f"{format_timestamp(1_713_486_896.5)} | INF | - | MARKER | "
        "starting to hold WiFi button"
    )
    assert expected in contents
