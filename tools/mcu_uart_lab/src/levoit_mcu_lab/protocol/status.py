"""Parsing for the fixed 15-byte MCU status blob."""

from __future__ import annotations

from dataclasses import dataclass

STATUS_LENGTH = 15

MODE_NAMES = {
    0: "auto",
    1: "humidity",
    2: "sleep",
    3: "sleep",
    4: "manual",
}


@dataclass(slots=True, frozen=True)
class StatusBlob:
    version_patch: int
    version_minor: int
    version_major: int
    enabled: bool
    container_present: bool
    water_lacking: bool
    auto_stop_status: bool
    display_enabled: bool
    fog_status: bool
    target_humidity: int
    current_humidity: int
    mode_raw: int
    mist_level: int
    current_temperature: int
    other_exception: int
    raw_bytes: bytes

    @property
    def version_string(self) -> str:
        return f"{self.version_major}.{self.version_minor}.{self.version_patch:02d}"

    @property
    def mode_name(self) -> str:
        return MODE_NAMES.get(self.mode_raw, f"unknown({self.mode_raw})")

    @classmethod
    def from_bytes(cls, data: bytes) -> StatusBlob:
        if len(data) < STATUS_LENGTH:
            raise ValueError("status blob must be exactly 15 bytes")
        status = data[:STATUS_LENGTH]
        return cls(
            version_patch=status[0],
            version_minor=status[1],
            version_major=status[2],
            enabled=bool(status[3]),
            container_present=bool(status[4]),
            water_lacking=bool(status[5]),
            auto_stop_status=bool(status[6]),
            display_enabled=bool(status[7]),
            fog_status=bool(status[8]),
            target_humidity=status[9],
            current_humidity=status[10],
            mode_raw=status[11],
            mist_level=status[12],
            current_temperature=status[13],
            other_exception=status[14],
            raw_bytes=status,
        )
