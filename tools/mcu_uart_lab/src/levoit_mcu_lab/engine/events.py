"""Event types emitted by the session engine."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from levoit_mcu_lab.protocol.app import AppPacket
from levoit_mcu_lab.protocol.status import StatusBlob
from levoit_mcu_lab.protocol.transport import TransportFrame


class Direction(Enum):
    RX = "rx"
    TX = "tx"
    INFO = "info"
    ERROR = "error"


class EventKind(Enum):
    FRAME = "frame"
    PARSE_ERROR = "parse-error"
    SERIAL = "serial"
    STATE = "state"
    ACTION = "action"
    MARKER = "marker"


@dataclass(slots=True)
class EngineEvent:
    timestamp: float
    direction: Direction
    kind: EventKind
    message: str = ""
    raw_bytes: bytes = b""
    transport_frame: TransportFrame | None = None
    app_packet: AppPacket | None = None
    status_blob: StatusBlob | None = None
