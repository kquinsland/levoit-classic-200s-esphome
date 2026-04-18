"""In-memory transport adapter for tests."""

from __future__ import annotations

from collections import deque


class MockEndpoint:
    """A tiny fake serial endpoint."""

    def __init__(self) -> None:
        self.writes: deque[bytes] = deque()

    def write(self, data: bytes) -> None:
        self.writes.append(data)
