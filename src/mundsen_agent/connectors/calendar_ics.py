"""Read-only calendar from a secret ICS link (Google, iCloud, Outlook).

Simple repeats (daily, weekly with weekdays, monthly, yearly) are expanded.
Moved or cancelled single occurrences are not handled.
"""

from __future__ import annotations

import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from mundsen_agent.connectors.common import run

_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


def _unfold(text: str) -> list[str]:
    return re.sub(r"\r?\n[ \t]", "", text).splitlines()


def _when(params: str, value: str, zone: ZoneInfo) -> tuple[date, str]:
    if len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").date(), ""
    moment = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    named = re.search(r"TZID=([^;:]+)", params)
    if value.endswith("Z"):
        moment = moment.replace(tzinfo=timezone.utc)
    else:
        try:
            moment = moment.replace(tzinfo=ZoneInfo(named[1]) if named else zone)
        except (KeyError, ValueError):
            moment = moment.replace(tzinfo=zone)
    local = moment.astimezone(zone)
    return local.date(), local.strftime("%H:%M")


def _occurs(day: date, start: date, rule: dict[str, str]) -> bool:
    if day < start:
        return False
    if not rule:
        return day == start
    until = rule.get("UNTIL", "")
    if until and day > datetime.strptime(until[:8], "%Y%m%d").date():
        return False
    step = max(int(rule.get("INTERVAL", "1")), 1)
    frequency = rule.get("FREQ")
    count = int(rule.get("COUNT", "0"))
    if frequency == "DAILY":
        index = (day - start).days
        return index % step == 0 and (not count or index // step < count)
    if frequency == "WEEKLY":
        wanted = [d[-2:] for d in rule.get("BYDAY", _DAYS[start.weekday()]).split(",")]
        first = start - timedelta(days=start.weekday())
        weeks = (day - first).days // 7
        if weeks % step or _DAYS[day.weekday()] not in wanted:
            return False
        return not count or weeks // step < count
    if frequency == "MONTHLY":
        months = (day.year - start.year) * 12 + day.month - start.month
        return day.day == start.day and months % step == 0 and (not count or months // step < count)
    if frequency == "YEARLY":
        years = day.year - start.year
        return (day.month, day.day) == (start.month, start.day) and years % step == 0 and (
            not count or years // step < count
        )
    return False


def agenda(text: str, *, zone: ZoneInfo, today: date, days: int = 8) -> list[str]:
    found: list[tuple[date, str, str]] = []
    event: dict[str, tuple[str, str]] | None = None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            event = {}
        elif line == "END:VEVENT" and event is not None:
            if "DTSTART" in event and event.get("STATUS", ("", ""))[1] != "CANCELLED":
                start, clock = _when(*event["DTSTART"], zone)
                rule = dict(
                    part.split("=", 1)
                    for part in event.get("RRULE", ("", ""))[1].split(";")
                    if "=" in part
                )
                excluded = event.get("EXDATE", ("", ""))[1]
                title = event.get("SUMMARY", ("", "(uten tittel)"))[1]
                title = title.replace("\\,", ",").replace("\\n", " ")[:120]
                for offset in range(days):
                    day = today + timedelta(days=offset)
                    if _occurs(day, start, rule) and day.strftime("%Y%m%d") not in excluded:
                        found.append((day, clock, title))
            event = None
        elif event is not None and ":" in line:
            key, value = line.split(":", 1)
            name, _, params = key.partition(";")
            if name == "EXDATE" and name in event:
                value = event[name][1] + "," + value
            event[name] = (params, value)
    return [f"{day.isoformat()} {clock or 'hele dagen'} {title}" for day, clock, title in sorted(found)]


def read(config: dict[str, str]) -> str:
    url = config["url"].replace("webcal://", "https://", 1)
    if not url.startswith("https://"):
        raise ValueError("calendar link must use https")
    with urllib.request.urlopen(url, timeout=20) as response:
        text = response.read(5_000_000).decode("utf-8", "replace")
    zone = ZoneInfo(config.get("timezone") or "UTC")
    lines = agenda(text, zone=zone, today=datetime.now(zone).date())
    return "Calendar, next 8 days:\n" + ("\n".join(lines) or "nothing") + "\n"


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], read))
