"""Quiet hours for messages the owner did not just ask for."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time

from mundsen_agent.config import ConfigurationError

DEFAULT_QUIET_HOURS = "22-08"
_RANGE_RE = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*-\s*(\d{1,2})(?::(\d{2}))?")


@dataclass(frozen=True, slots=True)
class QuietHours:
    """A daily local-time window. Equal start and end means never quiet."""

    start: time
    end: time

    def active(self, local_now: datetime) -> bool:
        clock = local_now.time().replace(tzinfo=None)
        if self.start <= self.end:
            return self.start <= clock < self.end
        return clock >= self.start or clock < self.end


def parse_quiet_hours(value: str) -> QuietHours:
    """Parse ``22-08``, ``22:30-07:00`` or ``off``."""

    text = value.strip().lower() or DEFAULT_QUIET_HOURS
    if text == "off":
        return QuietHours(time(0), time(0))
    match = _RANGE_RE.fullmatch(text)
    if match is None:
        raise ConfigurationError(
            "MUNDSEN_QUIET_HOURS must look like 22-08, 22:30-07:00, or off"
        )
    try:
        return QuietHours(
            time(int(match[1]), int(match[2] or 0)),
            time(int(match[3]), int(match[4] or 0)),
        )
    except ValueError as exc:
        raise ConfigurationError("MUNDSEN_QUIET_HOURS has an invalid time") from exc


def may_interrupt(notification_key: str) -> bool:
    """Whether a connector marked this notification as urgent.

    Only connector modules can do this, with a ``module:urgent:id`` key.
    """

    parts = notification_key.split(":")
    return (
        len(parts) >= 3
        and parts[1] == "urgent"
        and parts[0] not in {"reminder", "update"}
    )
