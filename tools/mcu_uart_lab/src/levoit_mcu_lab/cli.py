"""Command-line entry points for the MCU lab tool."""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence
from pathlib import Path

from levoit_mcu_lab.app import McuLabApp
from levoit_mcu_lab.capture.session_log import SessionLogWriter
from levoit_mcu_lab.config import (
    DEFAULT_BAUD_RATE,
    DEFAULT_PENDING_ACK_TIMEOUT_SECONDS,
    DEFAULT_READ_SECONDS,
)
from levoit_mcu_lab.control import (
    ControlParseError,
    parse_control_tokens,
    raw_app_packet,
)
from levoit_mcu_lab.engine.events import Direction, EngineEvent, EventKind
from levoit_mcu_lab.engine.policies import AckPolicy, SessionMode
from levoit_mcu_lab.engine.session import SessionEngine
from levoit_mcu_lab.protocol.app import AppPacket
from levoit_mcu_lab.protocol.commands import CommandSpec, build_query_status
from levoit_mcu_lab.protocol.pretty import (
    format_event_detail,
    format_event_line,
    format_hex,
)
from levoit_mcu_lab.protocol.transport import (
    TransportDecodeError,
    TransportStreamDecoder,
)
from levoit_mcu_lab.transport.serial_port import (
    SerialPortConfig,
    SerialPortEndpoint,
    list_serial_ports,
)


def parse_hex_bytes(value: str) -> bytes:
    normalized = value.replace(" ", "").replace(":", "")
    if normalized.startswith("0x"):
        normalized = normalized[2:]
    if len(normalized) % 2 != 0:
        raise argparse.ArgumentTypeError(
            "hex byte strings must contain an even number of digits"
        )
    try:
        return bytes.fromhex(normalized)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcu-lab")
    subparsers = parser.add_subparsers(dest="command", required=True)

    decode_parser = subparsers.add_parser("decode", help="decode hex bytes")
    decode_parser.add_argument("--hex", required=True, dest="hex_bytes")

    send_parser = subparsers.add_parser("send", help="send a raw app packet")
    _add_serial_args(send_parser)
    send_parser.add_argument("--opcode", required=True)
    send_parser.add_argument("--status", default="0")
    send_parser.add_argument("--body-hex", default="")
    send_parser.add_argument("--no-ack-request", action="store_true")
    send_parser.add_argument("--read-seconds", type=float, default=DEFAULT_READ_SECONDS)
    send_parser.add_argument("--poll-seconds", type=float, default=1.0)
    send_parser.add_argument("--log-file", "--capture", dest="capture", type=Path)

    control_parser = subparsers.add_parser(
        "control",
        help="send a typed control command",
    )
    _add_serial_args(control_parser)
    control_parser.add_argument("tokens", nargs=argparse.REMAINDER)
    control_parser.add_argument(
        "--read-seconds",
        type=float,
        default=DEFAULT_READ_SECONDS,
    )
    control_parser.add_argument("--poll-seconds", type=float, default=1.0)
    control_parser.add_argument("--log-file", "--capture", dest="capture", type=Path)
    control_parser.add_argument("--no-auto-ack", action="store_true")

    tui_parser = subparsers.add_parser("tui", help="launch the Textual TUI")
    _add_serial_args(tui_parser)
    tui_parser.add_argument("--poll-seconds", type=float, default=1.0)
    tui_parser.add_argument("--log-file", "--capture", dest="capture", type=Path)
    tui_parser.add_argument("--no-auto-ack", action="store_true")

    ports_parser = subparsers.add_parser("ports", help="list serial ports")
    ports_parser.set_defaults(command="ports")

    return parser


def _add_serial_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", required=True)
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD_RATE)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "ports":
        for port in list_serial_ports():
            print(port)
        return 0

    if args.command == "decode":
        return decode_command(args.hex_bytes)

    if args.command == "tui":
        app = McuLabApp(
            port=args.port,
            baud_rate=args.baud,
            capture_path=args.capture,
            auto_ack=not args.no_auto_ack,
            poll_seconds=args.poll_seconds,
        )
        app.run()
        return 0

    if args.command == "send":
        packet = AppPacket(
            opcode=int(args.opcode, 0),
            status=int(args.status, 0),
            body=parse_hex_bytes(args.body_hex) if args.body_hex else b"",
        )
        return run_live_command(
            port=args.port,
            baud=args.baud,
            spec=raw_app_packet(
                packet.opcode,
                status=packet.status,
                body=packet.body,
            ),
            auto_ack=True,
            read_seconds=args.read_seconds,
            poll_seconds=args.poll_seconds,
            capture_path=args.capture,
            ack_requested=not args.no_ack_request,
        )

    if args.command == "control":
        if not args.tokens:
            parser.error("control requires tokens such as: mist high")
        try:
            parsed = parse_control_tokens(args.tokens)
        except (ControlParseError, ValueError) as exc:
            parser.error(str(exc))
        return run_live_command(
            port=args.port,
            baud=args.baud,
            spec=parsed.spec,
            auto_ack=not args.no_auto_ack,
            read_seconds=args.read_seconds,
            poll_seconds=args.poll_seconds,
            capture_path=args.capture,
        )

    return 1


def decode_command(hex_bytes: str) -> int:
    data = parse_hex_bytes(hex_bytes)
    if data[:1] == b"\xa5":
        decoder = TransportStreamDecoder()
        for result in decoder.feed(data):
            if isinstance(result, TransportDecodeError):
                print(f"parse error: {result.message}")
                print(format_hex(result.raw_bytes))
            else:
                print(
                    f"transport: flags=0x{result.flags:02x} "
                    f"seq=0x{result.sequence:02x} "
                    f"payload={format_hex(result.payload)}"
                )
                try:
                    packet = AppPacket.from_bytes(result.payload)
                except ValueError as exc:
                    print(f"app error: {exc}")
                else:
                    print(
                        f"app: version=0x{packet.version:02x} "
                        f"opcode=0x{packet.opcode:04x} "
                        f"status=0x{packet.status:02x} body={format_hex(packet.body)}"
                    )
        return 0

    packet = AppPacket.from_bytes(data)
    print(
        f"app: version=0x{packet.version:02x} opcode=0x{packet.opcode:04x} "
        f"status=0x{packet.status:02x} body={format_hex(packet.body)}"
    )
    return 0


def run_live_command(
    *,
    port: str,
    baud: int,
    spec: CommandSpec,
    auto_ack: bool,
    read_seconds: float,
    poll_seconds: float,
    capture_path: Path | None,
    ack_requested: bool | None = None,
) -> int:
    capture_writer = SessionLogWriter(capture_path)
    try:
        events: list[EngineEvent] = []

        def event_sink(event: EngineEvent) -> None:
            events.append(event)
            print(format_event_line(event))
            if event.status_blob is not None:
                print(format_event_detail(event))

        def record_external_event(event: EngineEvent) -> None:
            capture_writer.write_event(event)
            print(format_event_line(event))
            if event.status_blob is not None:
                print(format_event_detail(event))

        engine = SessionEngine(
            mode=SessionMode.DIRECT,
            ack_policy=AckPolicy.AUTO_SUCCESS if auto_ack else AckPolicy.OFF,
            event_sink=event_sink,
            capture_writer=capture_writer,
        )

        def consume_incoming_bytes(data: bytes) -> None:
            engine.process_incoming_bytes(data)

        endpoint = SerialPortEndpoint(
            SerialPortConfig(port=port, baud_rate=baud),
            on_bytes=consume_incoming_bytes,
            on_error=lambda exc: record_external_event(
                EngineEvent(
                    timestamp=time.time(),
                    direction=Direction.ERROR,
                    kind=EventKind.SERIAL,
                    message=str(exc),
                )
            ),
        )
        engine.set_write_bytes(endpoint.write)
        endpoint.open()
        try:
            record_external_event(
                EngineEvent(
                    timestamp=time.time(),
                    direction=Direction.INFO,
                    kind=EventKind.SERIAL,
                    message=(
                        f"port={port} baud={baud} auto_ack={auto_ack} "
                        f"poll_seconds={poll_seconds} log={capture_writer.path}"
                    ),
                )
            )
            if ack_requested is None:
                engine.send_command(spec)
            else:
                engine.send_app_packet(
                    spec.packet,
                    ack_requested=ack_requested,
                    description=spec.description,
                )
            deadline = time.monotonic() + read_seconds
            next_poll_at = time.monotonic() + max(0.0, poll_seconds)
            while time.monotonic() < deadline:
                now = time.monotonic()
                engine.expire_stale_pending(max_age=DEFAULT_PENDING_ACK_TIMEOUT_SECONDS)
                if poll_seconds > 0 and now >= next_poll_at:
                    if engine.has_pending_tx:
                        next_poll_at = now + min(0.1, poll_seconds)
                    else:
                        engine.send_command(build_query_status())
                        next_poll_at = now + poll_seconds
                time.sleep(0.05)
        finally:
            endpoint.close()
    finally:
        capture_writer.close()
    return 0
