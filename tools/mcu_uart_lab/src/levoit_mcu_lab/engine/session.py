"""Session engine that sits between serial I/O and the UI/CLI."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from levoit_mcu_lab.capture.session_log import SessionLogWriter
from levoit_mcu_lab.engine.events import Direction, EngineEvent, EventKind
from levoit_mcu_lab.engine.policies import AckPolicy, SessionMode
from levoit_mcu_lab.protocol.app import AppPacket, build_success_ack
from levoit_mcu_lab.protocol.commands import CommandSpec, Opcode
from levoit_mcu_lab.protocol.status import StatusBlob
from levoit_mcu_lab.protocol.transport import (
    TransportDecodeError,
    TransportFlag,
    TransportFrame,
    TransportStreamDecoder,
)

WriteBytes = Callable[[bytes], None]
EventSink = Callable[[EngineEvent], None]


@dataclass(slots=True)
class PendingTx:
    sequence: int
    description: str
    packet: AppPacket
    sent_at: float


class SessionEngine:
    """Encode outgoing packets, decode incoming frames, and track ACK state."""

    def __init__(
        self,
        *,
        mode: SessionMode = SessionMode.DIRECT,
        ack_policy: AckPolicy = AckPolicy.AUTO_SUCCESS,
        write_bytes: WriteBytes | None = None,
        event_sink: EventSink | None = None,
        capture_writer: SessionLogWriter | None = None,
    ) -> None:
        self._mode = mode
        self._ack_policy = ack_policy
        self._silent_mode = False
        self._write_bytes = write_bytes
        self._event_sink = event_sink
        self._capture_writer = capture_writer
        self._decoder = TransportStreamDecoder()
        self._next_sequence = 0
        self._pending: dict[int, PendingTx] = {}
        self.latest_status: StatusBlob | None = None

    def _emit(self, event: EngineEvent) -> EngineEvent:
        if self._capture_writer is not None:
            self._capture_writer.write_event(event)
        if self._event_sink is not None:
            self._event_sink(event)
        return event

    def set_write_bytes(self, write_bytes: WriteBytes) -> None:
        self._write_bytes = write_bytes

    @property
    def has_pending_tx(self) -> bool:
        return bool(self._pending)

    @property
    def is_silent(self) -> bool:
        return self._silent_mode

    def set_silent(self, silent: bool) -> None:
        self._silent_mode = silent

    def expire_stale_pending(self, *, max_age: float) -> list[EngineEvent]:
        if max_age <= 0:
            return []

        now = time.time()
        expired: list[PendingTx] = []
        for sequence, pending in list(self._pending.items()):
            if now - pending.sent_at <= max_age:
                continue
            expired.append(self._pending.pop(sequence))

        events: list[EngineEvent] = []
        for pending in expired:
            events.append(
                self._emit(
                    EngineEvent(
                        timestamp=now,
                        direction=Direction.ERROR,
                        kind=EventKind.SERIAL,
                        message=(
                            "tx timeout waiting for ACK: "
                            f"{pending.description} seq=0x{pending.sequence:02x}"
                        ),
                    )
                )
            )
        return events

    def send_command(self, spec: CommandSpec) -> list[EngineEvent]:
        return self.send_app_packet(
            spec.packet,
            ack_requested=spec.ack_requested,
            description=spec.description,
        )

    def send_app_packet(
        self,
        packet: AppPacket,
        *,
        ack_requested: bool = True,
        description: str | None = None,
    ) -> list[EngineEvent]:
        if self._silent_mode:
            return []

        sequence = self._next_sequence
        self._next_sequence = (self._next_sequence + 1) & 0xFF
        flags = int(TransportFlag.DATA_KIND)
        if ack_requested:
            flags |= int(TransportFlag.ACK_REQUESTED)
        frame = TransportFrame(
            flags=flags,
            sequence=sequence,
            payload=packet.to_bytes(),
        )
        raw = frame.to_bytes()
        if self._write_bytes is None:
            raise RuntimeError("no transport writer configured")
        self._write_bytes(raw)
        if ack_requested:
            self._pending[sequence] = PendingTx(
                sequence=sequence,
                description=description or f"opcode 0x{packet.opcode:04x}",
                packet=packet,
                sent_at=time.time(),
            )
        event = EngineEvent(
            timestamp=time.time(),
            direction=Direction.TX,
            kind=EventKind.ACTION,
            message=description or f"sent opcode 0x{packet.opcode:04x}",
            raw_bytes=raw,
            transport_frame=frame,
            app_packet=packet,
        )
        return [self._emit(event)]

    def process_incoming_bytes(self, data: bytes) -> list[EngineEvent]:
        events: list[EngineEvent] = []
        for result in self._decoder.feed(data):
            if isinstance(result, TransportDecodeError):
                events.append(
                    self._emit(
                        EngineEvent(
                            timestamp=time.time(),
                            direction=Direction.ERROR,
                            kind=EventKind.PARSE_ERROR,
                            message=result.message,
                            raw_bytes=result.raw_bytes,
                        )
                    )
                )
                continue

            frame = result
            app_packet: AppPacket | None = None
            status_blob: StatusBlob | None = None
            message = ""

            try:
                app_packet = AppPacket.from_bytes(frame.payload)
            except ValueError as exc:
                message = str(exc)

            if frame.is_ack_frame:
                pending = self._pending.pop(frame.sequence, None)
                if pending is None:
                    message = "ACK for unknown sequence"
                else:
                    message = f"ACK for {pending.description}"

            if (
                app_packet is not None
                and app_packet.opcode
                in {
                    Opcode.QUERY_STATUS,
                    0x4012,
                }
                and len(app_packet.body) >= 15
            ):
                try:
                    status_blob = StatusBlob.from_bytes(app_packet.body)
                except ValueError:
                    status_blob = None
                else:
                    self.latest_status = status_blob

            event = EngineEvent(
                timestamp=time.time(),
                direction=Direction.RX,
                kind=EventKind.STATE if status_blob is not None else EventKind.FRAME,
                message=message,
                raw_bytes=frame.to_bytes(),
                transport_frame=frame,
                app_packet=app_packet,
                status_blob=status_blob,
            )
            events.append(self._emit(event))

            auto_ack_event = self._maybe_auto_ack(frame, app_packet)
            if auto_ack_event is not None:
                events.append(auto_ack_event)

        return events

    def _maybe_auto_ack(
        self, frame: TransportFrame, app_packet: AppPacket | None
    ) -> EngineEvent | None:
        if self._silent_mode:
            return None
        if self._mode is not SessionMode.DIRECT:
            return None
        if self._ack_policy is not AckPolicy.AUTO_SUCCESS:
            return None
        if frame.is_ack_frame or not frame.ack_requested:
            return None
        if app_packet is None:
            return None
        if self._write_bytes is None:
            return None

        ack_payload = build_success_ack(app_packet.opcode).to_bytes()
        ack_flags = int(TransportFlag.DATA_KIND | TransportFlag.ACK_FRAME)
        ack_frame = TransportFrame(
            flags=ack_flags,
            sequence=frame.sequence,
            payload=ack_payload,
        )
        raw = ack_frame.to_bytes()
        self._write_bytes(raw)
        return self._emit(
            EngineEvent(
                timestamp=time.time(),
                direction=Direction.TX,
                kind=EventKind.ACTION,
                message=f"auto-ack opcode 0x{app_packet.opcode:04x}",
                raw_bytes=raw,
                transport_frame=ack_frame,
                app_packet=build_success_ack(app_packet.opcode),
            )
        )
