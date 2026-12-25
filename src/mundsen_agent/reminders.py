"""Local date-based reminders with private, idempotent delivery state."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from mundsen_agent.paths import ensure_private_directories

MAX_REMINDER_BYTES = 128 * 1024
MAX_REMINDERS = 512
MAX_SNOOZE_DAYS = 30
FOLLOW_UP_DAYS = (1, 3, 7)
"""Days to wait before the first, second, and third follow-up."""

_SHORT_ID_LENGTH = 6
_PHASES = frozenset({"warning", "due", "followup", "snoozed"})


class ReminderError(ValueError):
    """Raised when reminder input or state is unsafe."""


@dataclass(frozen=True, slots=True)
class Reminder:
    due: date
    warn_days: int
    text: str
    identifier: str


@dataclass(frozen=True, slots=True)
class ReminderNotification:
    key: str
    text: str


def _read_lines(path: str | Path) -> list[str]:
    target = Path(path)
    if target.is_symlink():
        raise ReminderError("reminders file must not be a symlink")
    if not target.exists():
        return []
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(target, flags)
    try:
        file_stat = os.fstat(descriptor)
        if not stat.S_ISREG(file_stat.st_mode):
            raise ReminderError("reminders path is not a regular file")
        if stat.S_IMODE(file_stat.st_mode) & 0o077:
            raise ReminderError("reminders file must be private")
        if file_stat.st_size > MAX_REMINDER_BYTES:
            raise ReminderError("reminders file is too large")
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            descriptor = -1
            text = handle.read(MAX_REMINDER_BYTES + 1)
        if len(text.encode("utf-8")) > MAX_REMINDER_BYTES:
            raise ReminderError("reminders file is too large")
        return text.splitlines()
    except UnicodeDecodeError as exc:
        raise ReminderError("reminders file is not valid UTF-8") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _parse_line(line: str, line_number: int) -> Reminder:
    parts = [part.strip() for part in line.split("|", 2)]
    if len(parts) != 3:
        raise ReminderError(
            f"reminders line {line_number} must use date | warn_days | text"
        )
    try:
        due = date.fromisoformat(parts[0])
        warn_days = int(parts[1])
    except ValueError as exc:
        raise ReminderError(
            f"reminders line {line_number} has an invalid date or warning"
        ) from exc
    text = parts[2]
    if warn_days < 0 or warn_days > 365 or not text or len(text) > 500:
        raise ReminderError(f"reminders line {line_number} is invalid")
    identifier = hashlib.sha256(
        f"{due.isoformat()}|{warn_days}|{text}".encode("utf-8")
    ).hexdigest()[:24]
    return Reminder(due, warn_days, text, identifier)


def load_reminders(path: str | Path) -> tuple[list[Reminder], list[str]]:
    """Return valid reminders and one problem description per unusable line."""

    reminders: list[Reminder] = []
    problems: list[str] = []
    for line_number, raw in enumerate(_read_lines(path), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            reminders.append(_parse_line(line, line_number))
        except ReminderError as exc:
            problems.append(str(exc))
        if len(reminders) > MAX_REMINDERS:
            raise ReminderError("too many reminders")
    return reminders, problems


def parse_reminders(path: str | Path) -> list[Reminder]:
    """Return every reminder, or raise on the first unusable line."""

    reminders, problems = load_reminders(path)
    if problems:
        raise ReminderError(problems[0])
    return reminders


@dataclass(slots=True)
class _FollowUp:
    """What happened after a reminder fell due."""

    done: bool = False
    count: int = 0
    last_sent: date | None = None
    snoozed_until: date | None = None


class ReminderEngine:
    def __init__(
        self,
        *,
        reminders_file: str | Path,
        state_file: str | Path,
        timezone: str,
        language: str = "nb",
        follow_ups: int = 0,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if follow_ups < 0 or follow_ups > len(FOLLOW_UP_DAYS):
            raise ReminderError(
                f"reminder follow-ups must be between 0 and {len(FOLLOW_UP_DAYS)}"
            )
        self.follow_ups = follow_ups
        self.reminders_file = Path(reminders_file)
        self.state_file = Path(state_file)
        self.timezone = ZoneInfo(timezone)
        self.language = language
        self.now = now or (lambda: datetime.now(self.timezone))

    def pending(self) -> list[ReminderNotification]:
        today = self._today()
        sent, follow_ups = self._load_state()
        notifications: list[ReminderNotification] = []
        for reminder in load_reminders(self.reminders_file)[0]:
            phase = self._phase(
                reminder,
                today,
                set(sent.get(reminder.identifier, [])),
                follow_ups.get(reminder.identifier, _FollowUp()),
            )
            if not phase:
                continue
            key = f"reminder:{reminder.identifier}:{phase}"
            notifications.append(
                ReminderNotification(
                    key=key,
                    text=self._render(reminder, today),
                )
            )
        return notifications

    def mark_sent(self, notification_key: str) -> None:
        parts = notification_key.split(":")
        if len(parts) != 3 or parts[0] != "reminder":
            raise ReminderError("invalid reminder notification key")
        identifier, phase = parts[1], parts[2]
        if (
            len(identifier) != 24
            or not all(character in "0123456789abcdef" for character in identifier)
            or phase not in _PHASES
        ):
            raise ReminderError("invalid reminder notification key")
        sent, follow_ups = self._load_state()
        if phase in {"warning", "due"}:
            sent[identifier] = sorted({*sent.get(identifier, []), phase})
        state = follow_ups.get(identifier)
        # Follow-up starts at a due notice sent while the setting is on, so
        # turning it on later does not reopen every old reminder.
        if state is None and phase == "due" and self.follow_ups:
            state = _FollowUp()
        if state is not None:
            if phase == "followup":
                state.count += 1
            if phase == "snoozed" or (phase == "due" and state.snoozed_until):
                state.snoozed_until = None
            if phase != "warning":
                state.last_sent = self._today()
            follow_ups[identifier] = state
        self._save_state(sent, follow_ups)

    def done(self, argument: str) -> str:
        """Handle ``/done [id]``."""

        reminder, message = self._select(argument.strip())
        if reminder is None:
            return message
        sent, follow_ups = self._load_state()
        follow_ups[reminder.identifier] = _FollowUp(done=True)
        self._save_state(sent, follow_ups)
        return self._text(f"Ferdig: {reminder.text}", f"Done: {reminder.text}")

    def snooze(self, argument: str) -> str:
        """Handle ``/snooze [id] [days]``."""

        words = argument.split()
        days = 1
        # An identifier can consist of digits only, but it is always longer
        # than the largest number of days.
        if words and words[-1].isdecimal() and len(words[-1]) < _SHORT_ID_LENGTH:
            days = int(words.pop())
        if days < 1 or days > MAX_SNOOZE_DAYS:
            return self._text(
                f"Velg mellom 1 og {MAX_SNOOZE_DAYS} dager.",
                f"Choose between 1 and {MAX_SNOOZE_DAYS} days.",
            )
        reminder, message = self._select(" ".join(words))
        if reminder is None:
            return message
        until = self._today() + timedelta(days=days)
        sent, follow_ups = self._load_state()
        follow_ups[reminder.identifier] = _FollowUp(snoozed_until=until)
        self._save_state(sent, follow_ups)
        return self._text(
            f"Utsatt til {until.isoformat()}: {reminder.text}",
            f"Snoozed until {until.isoformat()}: {reminder.text}",
        )

    def _select(self, short_id: str) -> tuple[Reminder | None, str]:
        """Find the reminder a command means, or explain what is missing."""

        reminders = load_reminders(self.reminders_file)[0]
        sent, follow_ups = self._load_state()
        delivered = [
            reminder
            for reminder in reminders
            if sent.get(reminder.identifier)
            and not follow_ups.get(reminder.identifier, _FollowUp()).done
        ]
        if short_id:
            wanted = short_id.lower()
            matches = [
                reminder
                for reminder in reminders
                if len(wanted) >= _SHORT_ID_LENGTH
                and reminder.identifier.startswith(wanted)
            ]
        else:
            matches = delivered
        if len(matches) == 1:
            return matches[0], ""
        if not delivered:
            return None, self._text(
                "Jeg finner ingen åpen påminnelse.",
                "I cannot find an open reminder.",
            )
        listed = "\n".join(
            f"`{reminder.identifier[:_SHORT_ID_LENGTH]}` {reminder.text}"
            for reminder in delivered[:10]
        )
        return None, (
            self._text("Hvilken mener du?\n", "Which one do you mean?\n") + listed
        )

    def _today(self) -> date:
        return self.now().astimezone(self.timezone).date()

    def _phase(
        self,
        reminder: Reminder,
        today: date,
        sent: set[str],
        state: _FollowUp,
    ) -> str:
        if state.done:
            return ""
        if today >= reminder.due and "due" not in sent:
            return "due"
        if state.snoozed_until is not None:
            return "snoozed" if today >= state.snoozed_until else ""
        warning_date = reminder.due - timedelta(days=reminder.warn_days)
        if (
            reminder.warn_days > 0
            and warning_date <= today < reminder.due
            and "warning" not in sent
        ):
            return "warning"
        if (
            "due" in sent
            and state.last_sent is not None
            and state.count < self.follow_ups
            and today >= state.last_sent + timedelta(days=FOLLOW_UP_DAYS[state.count])
        ):
            return "followup"
        return ""

    def _render(self, reminder: Reminder, today: date) -> str:
        days = (reminder.due - today).days
        english = self.language.lower().startswith("en")
        if days > 0:
            suffix = (
                f"due in {days} day{'s' if days != 1 else ''}"
                if english
                else f"forfaller om {days} dag{'er' if days != 1 else ''}"
            )
        elif days == 0:
            suffix = "due today" if english else "forfaller i dag"
        else:
            overdue = abs(days)
            suffix = (
                f"overdue by {overdue} day{'s' if overdue != 1 else ''}"
                if english
                else f"forfalt for {overdue} dag{'er' if overdue != 1 else ''} siden"
            )
        prefix = "Reminder" if english else "Påminnelse"
        message = f"{prefix}: {reminder.text} ({suffix})"
        if not self.follow_ups:
            return message
        short_id = reminder.identifier[:_SHORT_ID_LENGTH]
        return message + self._text(
            f"\nSvar `/done {short_id}` når det er gjort, eller "
            f"`/snooze {short_id} 2` for å vente to dager.",
            f"\nReply `/done {short_id}` when it is done, or "
            f"`/snooze {short_id} 2` to wait two days.",
        )

    def _text(self, norwegian: str, english: str) -> str:
        return english if self.language.lower().startswith("en") else norwegian

    def _load_state(self) -> tuple[dict[str, list[str]], dict[str, _FollowUp]]:
        if not self.state_file.exists():
            return {}, {}
        if not self.state_file.is_absolute() or self.state_file.is_symlink():
            raise ReminderError("reminder state path is unsafe")
        file_stat = self.state_file.stat()
        if (
            not stat.S_ISREG(file_stat.st_mode)
            or stat.S_IMODE(file_stat.st_mode) != 0o600
            or file_stat.st_size > MAX_REMINDER_BYTES
        ):
            raise ReminderError("reminder state is unsafe")
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReminderError("reminder state is invalid") from exc
        if not isinstance(data, dict) or not isinstance(data.get("sent", {}), dict):
            raise ReminderError("reminder state is invalid")
        result: dict[str, list[str]] = {}
        for key, value in data.get("sent", {}).items():
            if (
                not isinstance(key, str)
                or len(key) != 24
                or not isinstance(value, list)
                or any(item not in {"warning", "due"} for item in value)
            ):
                raise ReminderError("reminder state is invalid")
            result[key] = list(value)
        return result, _parse_follow_ups(data.get("follow_ups", {}))

    def _save_state(
        self,
        sent: dict[str, list[str]],
        follow_ups: dict[str, _FollowUp],
    ) -> None:
        if not self.state_file.is_absolute() or self.state_file.is_symlink():
            raise ReminderError("reminder state path is unsafe")
        ensure_private_directories((self.state_file.parent,))
        descriptor, temporary = tempfile.mkstemp(
            prefix=".reminder-state-",
            dir=self.state_file.parent,
        )
        temp_path = Path(temporary)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                descriptor = -1
                # Follow-up data has its own key, so an older release can still
                # read "sent" after a rollback.
                json.dump(
                    {
                        "sent": sent,
                        "follow_ups": {
                            key: {
                                "done": state.done,
                                "count": state.count,
                                "last_sent": _iso(state.last_sent),
                                "snoozed_until": _iso(state.snoozed_until),
                            }
                            for key, state in follow_ups.items()
                        },
                    },
                    handle,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.state_file)
            os.chmod(self.state_file, 0o600)
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            temp_path.unlink(missing_ok=True)


def _iso(value: date | None) -> str:
    return value.isoformat() if value is not None else ""


def _parse_follow_ups(raw: object) -> dict[str, _FollowUp]:
    if not isinstance(raw, dict):
        raise ReminderError("reminder state is invalid")
    result: dict[str, _FollowUp] = {}
    for key, value in raw.items():
        try:
            if len(key) != 24 or not isinstance(value["done"], bool):
                raise ValueError
            result[key] = _FollowUp(
                done=value["done"],
                count=min(max(int(value["count"]), 0), len(FOLLOW_UP_DAYS)),
                last_sent=_optional_date(value["last_sent"]),
                snoozed_until=_optional_date(value["snoozed_until"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ReminderError("reminder state is invalid") from exc
    return result


def _optional_date(value: str) -> date | None:
    return date.fromisoformat(value) if value else None
