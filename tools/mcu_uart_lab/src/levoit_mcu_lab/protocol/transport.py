"""Transport framing for the humidifier MCU UART protocol."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntFlag

SYNC_BYTE = 0xA5
HEADER_LENGTH = 6
MAX_PAYLOAD_LENGTH = 0x5DC


class TransportFlag(IntFlag):
    """Bit meanings recovered from the ESP32 firmware."""

    LOW_NIBBLE_MASK = 0x0F
    DATA_KIND = 0x02
    ACK_FRAME = 0x10
    ACK_REQUESTED = 0x20
    ACK_ERROR = 0x40


@dataclass(slots=True, frozen=True)
class TransportFrame:
    """A decoded transport frame."""

    flags: int
    sequence: int
    payload: bytes

    @property
    def payload_length(self) -> int:
        return len(self.payload)

    @property
    def checksum(self) -> int:
        return compute_checksum(self.flags, self.sequence, self.payload)

    @property
    def is_ack_frame(self) -> bool:
        return bool(self.flags & TransportFlag.ACK_FRAME)

    @property
    def ack_requested(self) -> bool:
        return bool(self.flags & TransportFlag.ACK_REQUESTED)

    @property
    def ack_error(self) -> bool:
        return bool(self.flags & TransportFlag.ACK_ERROR)

    @property
    def has_expected_kind(self) -> bool:
        return (self.flags & TransportFlag.LOW_NIBBLE_MASK) == TransportFlag.DATA_KIND

    def to_bytes(self) -> bytes:
        payload_length = self.payload_length
        checksum = self.checksum
        return (
            bytes(
                [
                    SYNC_BYTE,
                    self.flags & 0xFF,
                    self.sequence & 0xFF,
                    payload_length & 0xFF,
                    (payload_length >> 8) & 0xFF,
                    checksum,
                ]
            )
            + self.payload
        )


@dataclass(slots=True, frozen=True)
class TransportDecodeError:
    """A frame-shaped object that failed validation."""

    message: str
    raw_bytes: bytes


def compute_checksum(flags: int, sequence: int, payload: bytes) -> int:
    """Choose a checksum so the low-byte sum of the full frame equals 0xFF."""

    payload_length = len(payload)
    total = (
        SYNC_BYTE
        + (flags & 0xFF)
        + (sequence & 0xFF)
        + (payload_length & 0xFF)
        + ((payload_length >> 8) & 0xFF)
        + sum(payload)
    )
    return (0xFF - (total & 0xFF)) & 0xFF


def parse_frame(data: bytes) -> TransportFrame:
    """Parse a single complete frame."""

    if len(data) < HEADER_LENGTH:
        raise ValueError("transport frame too short")
    if data[0] != SYNC_BYTE:
        raise ValueError("missing sync byte")
    payload_length = data[3] | (data[4] << 8)
    expected_length = HEADER_LENGTH + payload_length
    if len(data) != expected_length:
        raise ValueError("transport frame length mismatch")
    checksum = data[5]
    payload = data[6:]
    expected_checksum = compute_checksum(data[1], data[2], payload)
    if checksum != expected_checksum:
        raise ValueError(
            "checksum mismatch: "
            f"got 0x{checksum:02x}, expected 0x{expected_checksum:02x}"
        )
    return TransportFrame(flags=data[1], sequence=data[2], payload=payload)


class TransportStreamDecoder:
    """Incrementally decode frames from an arbitrary byte stream."""

    def __init__(self, *, max_payload_length: int = MAX_PAYLOAD_LENGTH) -> None:
        self._buffer = bytearray()
        self._max_payload_length = max_payload_length

    def feed(self, data: bytes) -> list[TransportFrame | TransportDecodeError]:
        self._buffer.extend(data)
        decoded: list[TransportFrame | TransportDecodeError] = []

        while self._buffer:
            sync_index = self._buffer.find(bytes([SYNC_BYTE]))
            if sync_index == -1:
                self._buffer.clear()
                break
            if sync_index > 0:
                del self._buffer[:sync_index]
            if len(self._buffer) < HEADER_LENGTH:
                break

            payload_length = self._buffer[3] | (self._buffer[4] << 8)
            if payload_length > self._max_payload_length:
                decoded.append(
                    TransportDecodeError(
                        message=f"payload length 0x{payload_length:04x} exceeds limit",
                        raw_bytes=bytes(self._buffer[:HEADER_LENGTH]),
                    )
                )
                del self._buffer[0]
                continue

            frame_length = HEADER_LENGTH + payload_length
            if len(self._buffer) < frame_length:
                break

            candidate = bytes(self._buffer[:frame_length])
            del self._buffer[:frame_length]
            try:
                decoded.append(parse_frame(candidate))
            except ValueError as exc:
                decoded.append(
                    TransportDecodeError(message=str(exc), raw_bytes=candidate)
                )

        return decoded
