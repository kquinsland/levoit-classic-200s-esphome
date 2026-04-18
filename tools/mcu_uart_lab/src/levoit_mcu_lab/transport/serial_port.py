"""Serial-port transport adapter."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from serial import Serial, SerialException
from serial.tools import list_ports

BytesCallback = Callable[[bytes], None]
ErrorCallback = Callable[[Exception], None]


@dataclass(slots=True, frozen=True)
class SerialPortConfig:
    port: str
    baud_rate: int
    timeout: float = 0.1


class SerialPortEndpoint:
    """Read/write wrapper around a pyserial port."""

    def __init__(
        self,
        config: SerialPortConfig,
        *,
        on_bytes: BytesCallback,
        on_error: ErrorCallback | None = None,
    ) -> None:
        self._config = config
        self._on_bytes = on_bytes
        self._on_error = on_error
        self._serial: Serial | None = None
        self._stop = threading.Event()
        self._reader_thread: threading.Thread | None = None
        self._write_lock = threading.Lock()

    def open(self) -> None:
        self._serial = Serial(
            port=self._config.port,
            baudrate=self._config.baud_rate,
            timeout=self._config.timeout,
        )
        self._stop.clear()
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader_thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1.0)
        if self._serial is not None:
            self._serial.close()
            self._serial = None

    def write(self, data: bytes) -> None:
        if self._serial is None:
            raise RuntimeError("serial port is not open")
        with self._write_lock:
            self._serial.write(data)
            self._serial.flush()

    def _reader_loop(self) -> None:
        assert self._serial is not None
        while not self._stop.is_set():
            try:
                waiting = self._serial.in_waiting
                data = self._serial.read(waiting or 1)
                if data:
                    self._on_bytes(data)
            except SerialException as exc:
                if self._on_error is not None:
                    self._on_error(exc)
                break


def list_serial_ports() -> list[str]:
    return [port.device for port in list_ports.comports()]
