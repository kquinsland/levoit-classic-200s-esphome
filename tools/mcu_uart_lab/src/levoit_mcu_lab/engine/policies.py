"""Policies used by the session engine."""

from __future__ import annotations

from enum import Enum


class SessionMode(Enum):
    OBSERVE = "observe"
    DIRECT = "direct"


class AckPolicy(Enum):
    OFF = "off"
    AUTO_SUCCESS = "auto-success"
