"""Application payload encoding and decoding."""

from __future__ import annotations

from dataclasses import dataclass

from levoit_mcu_lab.config import DEFAULT_APP_VERSION

APP_HEADER_LENGTH = 4


@dataclass(slots=True, frozen=True)
class AppPacket:
    """An application-layer payload inside the transport frame."""

    opcode: int
    status: int = 0
    body: bytes = b""
    version: int = DEFAULT_APP_VERSION

    def to_bytes(self) -> bytes:
        return (
            bytes(
                [
                    self.version & 0xFF,
                    self.opcode & 0xFF,
                    (self.opcode >> 8) & 0xFF,
                    self.status & 0xFF,
                ]
            )
            + self.body
        )

    @classmethod
    def from_bytes(cls, data: bytes) -> AppPacket:
        if len(data) < APP_HEADER_LENGTH:
            raise ValueError("application payload too short")
        version = data[0]
        opcode = data[1] | (data[2] << 8)
        status = data[3]
        body = data[4:]
        return cls(opcode=opcode, status=status, body=body, version=version)


def build_success_ack(opcode: int, *, body: bytes = b"") -> AppPacket:
    """Build the success ACK payload shape used by the ESP32 firmware."""

    return AppPacket(opcode=opcode, status=0x00, body=body)


def build_error_ack(opcode: int, *, status: int) -> AppPacket:
    """Build an error ACK payload shape."""

    return AppPacket(opcode=opcode, status=status & 0xFF, body=b"")
