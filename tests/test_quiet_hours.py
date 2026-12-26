from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from mundsen_agent.config import ConfigurationError
from mundsen_agent.quiet_hours import may_interrupt, parse_quiet_hours


class TestQuietHours(unittest.TestCase):
    def quiet_at(self, setting: str, clock: str) -> bool:
        return parse_quiet_hours(setting).active(
            datetime.fromisoformat(f"2026-07-28T{clock}")
        )

    def test_default_covers_the_night_and_opens_on_the_hour(self) -> None:
        self.assertFalse(self.quiet_at("", "21:59"))
        self.assertTrue(self.quiet_at("", "22:00"))
        self.assertTrue(self.quiet_at("", "00:01"))
        self.assertTrue(self.quiet_at("", "07:59"))
        self.assertFalse(self.quiet_at("", "08:00"))

    def test_minutes_daytime_ranges_and_off(self) -> None:
        self.assertTrue(self.quiet_at("22:30-07:15", "07:14"))
        self.assertFalse(self.quiet_at("22:30-07:15", "22:29"))
        self.assertTrue(self.quiet_at("9-15", "12:00"))
        self.assertFalse(self.quiet_at("9-15", "15:00"))
        self.assertFalse(self.quiet_at("off", "03:00"))

    def test_invalid_values_are_refused(self) -> None:
        for value in ("night", "25-08", "22", "22:75-08", "22-08-09"):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                parse_quiet_hours(value)

    def test_local_clock_decides_when_summer_time_starts(self) -> None:
        zone = ZoneInfo("Europe/Oslo")
        start = datetime(2026, 3, 29, 0, 0, tzinfo=timezone.utc)
        quiet = parse_quiet_hours("22-08")
        opened = next(
            local
            for local in (
                (start + timedelta(minutes=step)).astimezone(zone)
                for step in range(24 * 60)
            )
            if not quiet.active(local)
        )

        self.assertEqual((opened.hour, opened.minute), (8, 0))

    def test_only_connectors_can_mark_something_urgent(self) -> None:
        self.assertTrue(may_interrupt("smart-home:urgent:leak-1"))
        self.assertFalse(may_interrupt("smart-home:leak-1"))
        self.assertFalse(may_interrupt("reminder:urgent:due"))


if __name__ == "__main__":
    unittest.main()
