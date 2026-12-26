from __future__ import annotations

import os
import stat
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from mundsen_agent.reminders import ReminderEngine, ReminderError, parse_reminders


class TestReminderEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        root = Path(self.tempdir.name)
        self.reminders = root / "instance" / "reminders.md"
        self.reminders.parent.mkdir()
        self.state = root / "state" / "reminders.json"
        self.now = datetime(2026, 7, 28, 9, tzinfo=ZoneInfo("Europe/Oslo"))

    def write(self, *lines: str) -> None:
        self.reminders.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(self.reminders, 0o600)

    def day(self, day: int, month: int = 7) -> None:
        self.now = datetime(2026, month, day, 9, tzinfo=ZoneInfo("Europe/Oslo"))

    def deliver(self, engine: ReminderEngine) -> list[str]:
        """Send everything pending and return the phases."""

        keys = [item.key for item in engine.pending()]
        for key in keys:
            engine.mark_sent(key)
        return [key.rsplit(":", 1)[1] for key in keys]

    def engine(self, follow_ups: int = 0) -> ReminderEngine:
        return ReminderEngine(
            reminders_file=self.reminders,
            state_file=self.state,
            timezone="Europe/Oslo",
            follow_ups=follow_ups,
            now=lambda: self.now,
        )

    def test_warning_and_due_delivery_are_each_idempotent(self) -> None:
        self.reminders.write_text(
            "2026-07-30 | 2 | Pack the suitcase\n",
            encoding="utf-8",
        )
        os.chmod(self.reminders, 0o600)
        engine = self.engine()

        warning = engine.pending()
        self.assertEqual(len(warning), 1)
        self.assertIn("in 2 days", warning[0].text)
        engine.mark_sent(warning[0].key)
        self.assertEqual(engine.pending(), [])

        self.now = datetime(2026, 7, 30, 9, tzinfo=ZoneInfo("Europe/Oslo"))
        due = engine.pending()
        self.assertEqual(len(due), 1)
        self.assertIn("today", due[0].text)
        engine.mark_sent(due[0].key)
        self.assertEqual(engine.pending(), [])
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o600)

    def test_missed_due_date_is_reported_once_as_overdue(self) -> None:
        self.reminders.write_text(
            "2026-07-27 | 0 | Call the dentist\n",
            encoding="utf-8",
        )
        os.chmod(self.reminders, 0o600)
        pending = self.engine().pending()
        self.assertEqual(len(pending), 1)
        self.assertIn("overdue", pending[0].text)

    def test_invalid_line_and_symlink_are_rejected(self) -> None:
        self.reminders.write_text("not a reminder\n", encoding="utf-8")
        os.chmod(self.reminders, 0o600)
        with self.assertRaises(ReminderError):
            parse_reminders(self.reminders)

        target = Path(self.tempdir.name) / "real.md"
        target.write_text("2026-07-30 | 0 | Test\n", encoding="utf-8")
        os.chmod(target, 0o600)
        self.reminders.unlink()
        self.reminders.symlink_to(target)
        with self.assertRaises(ReminderError):
            parse_reminders(self.reminders)

    def test_invalid_state_permissions_are_rejected(self) -> None:
        self.reminders.write_text("2026-07-30 | 0 | Test\n", encoding="utf-8")
        os.chmod(self.reminders, 0o600)
        self.state.parent.mkdir()
        self.state.write_text('{"sent":{}}\n', encoding="utf-8")
        os.chmod(self.state, 0o644)
        with self.assertRaises(ReminderError):
            self.engine().pending()

    def test_world_readable_reminders_are_rejected(self) -> None:
        self.reminders.write_text("2026-07-30 | 0 | Test\n", encoding="utf-8")
        os.chmod(self.reminders, 0o644)

        with self.assertRaises(ReminderError):
            self.engine().pending()

    def test_follow_up_is_off_by_default(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        engine = self.engine()
        self.assertNotIn("/done", engine.pending()[0].text)
        self.assertEqual(self.deliver(engine), ["due"])
        self.day(20, month=8)
        self.assertEqual(self.deliver(engine), [])

    def test_follow_up_has_growing_gaps_and_a_maximum(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        sent = {}
        for day in range(28, 32):
            self.day(day)
            # A new engine each day is what a restart looks like.
            sent[day] = self.deliver(self.engine(2))
        for day in range(1, 20):
            self.day(day, month=8)
            sent[31 + day] = self.deliver(self.engine(2))

        self.assertEqual(
            {day: phases for day, phases in sent.items() if phases},
            {28: ["due"], 29: ["followup"], 32: ["followup"]},
        )

    def test_turning_follow_up_on_does_not_reopen_old_reminders(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        self.deliver(self.engine())
        self.day(31)

        self.assertEqual(self.deliver(self.engine(3)), [])

    def test_done_stops_follow_up_and_names_the_reminder(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        engine = self.engine(3)
        self.deliver(engine)

        self.assertIn("Call the dentist", engine.done(""))
        self.day(29)
        self.assertEqual(self.deliver(self.engine(3)), [])

    def test_removing_the_line_stops_follow_up(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        self.deliver(self.engine(3))
        self.write("# tom")
        self.day(29)

        self.assertEqual(self.deliver(self.engine(3)), [])

    def test_snooze_waits_and_then_reminds_once(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        engine = self.engine()
        self.deliver(engine)

        self.assertIn("2026-07-30", engine.snooze("2"))
        self.day(29)
        self.assertEqual(self.deliver(engine), [])
        self.day(30)
        self.assertEqual(self.deliver(engine), ["snoozed"])
        self.assertEqual(self.deliver(engine), [])

    def test_snoozing_a_warning_never_hides_the_due_date(self) -> None:
        self.write("2026-07-30 | 2 | Pack the suitcase")
        engine = self.engine()
        self.assertEqual(self.deliver(engine), ["warning"])
        engine.snooze("20")
        self.day(30)

        self.assertEqual(self.deliver(engine), ["due"])

    def test_several_open_reminders_need_an_identifier(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist", "2026-07-28 | 0 | Pay the bill")
        engine = self.engine(1)
        texts = [item.text for item in engine.pending()]
        self.deliver(engine)

        question = engine.done("")
        self.assertIn("Call the dentist", question)
        self.assertIn("Pay the bill", question)

        short_id = texts[1].split("/done ")[1].split("`")[0]
        self.assertIn("Pay the bill", engine.done(short_id))
        self.day(29)
        self.assertEqual(self.deliver(engine), ["followup"])

    def test_bad_command_input_changes_nothing(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        engine = self.engine()
        self.assertIn("cannot find an open", engine.done(""))
        self.deliver(engine)
        before = self.state.read_text(encoding="utf-8")
        for call, argument in (
            (engine.snooze, "0"),
            (engine.snooze, "99"),
            (engine.done, "x"),
            (engine.done, "ffffffff"),
        ):
            call(argument)

        self.assertEqual(self.state.read_text(encoding="utf-8"), before)

    def test_one_bad_line_does_not_stop_the_other_reminders(self) -> None:
        self.write("tomorrow | 0 | Unclear date", "2026-07-28 | 0 | Call the dentist")

        self.assertEqual(self.deliver(self.engine()), ["due"])

    def test_state_from_an_older_release_is_still_read(self) -> None:
        self.write("2026-07-28 | 0 | Call the dentist")
        self.deliver(self.engine())
        identifier = parse_reminders(self.reminders)[0].identifier
        self.state.write_text(
            '{"sent":{"%s":["due"]}}\n' % identifier, encoding="utf-8"
        )

        self.assertEqual(self.deliver(self.engine(3)), [])


if __name__ == "__main__":
    unittest.main()
