"""Project-wide constants."""

from datetime import datetime
from pathlib import Path

DEFAULT_BAUD_RATE = 9600
DEFAULT_READ_SECONDS = 2.0
DEFAULT_PENDING_ACK_TIMEOUT_SECONDS = 2.5
DEFAULT_CAPTURE_DIR = Path("sessions")
DEFAULT_APP_VERSION = 0x01
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def default_uart_log_path(*, now: datetime | None = None) -> Path:
    timestamp = (now or datetime.now()).strftime("uart_log_%Y-%m-%d_%H%M.log")
    return PROJECT_ROOT / timestamp
