"""Human-readable session logging."""

from __future__ import annotations

from pathlib import Path

from levoit_mcu_lab.config import default_uart_log_path
from levoit_mcu_lab.engine.events import EngineEvent
from levoit_mcu_lab.protocol.pretty import format_event_line


class SessionLogWriter:
    """Append events to a text log file."""

    def __init__(self, path: Path | None = None) -> None:
        path = path or default_uart_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._handle = path.open("a", encoding="utf-8")

    @property
    def path(self) -> Path:
        return self._path

    def close(self) -> None:
        self._handle.close()

    def write_event(self, event: EngineEvent) -> None:
        self._handle.write(format_event_line(event) + "\n")
        self._handle.flush()
