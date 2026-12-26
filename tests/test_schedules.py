from __future__ import annotations

import io
import json
import plistlib
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from mundsen_agent.schedules import (
    EXIT_INVALID,
    EXIT_OK,
    PLIST_PREFIX,
    ScheduleError,
    add_schedule,
    bootout_command,
    bootstrap_command,
    list_schedules,
    main,
    plist_path,
    remove_schedule,
    render_plist,
    validate_name,
    validate_time,
)


def _read_state(state_dir: Path) -> dict:
    return json.loads((state_dir / "schedules.json").read_text(encoding="utf-8"))


class ValidationTests(unittest.TestCase):
    def test_valid_names(self) -> None:
        for name in ("build", "nightly-sync", "a_b", "9", "a-b_c9"):
            with self.subTest(name=name):
                self.assertEqual(validate_name(name), name)

    def test_invalid_names_are_refused(self) -> None:
        for name in ("", "Build", "has space", "a.b", "x\ny"):
            with self.subTest(name=name):
                with self.assertRaises(ScheduleError):
                    validate_name(name)

    def test_valid_times(self) -> None:
        self.assertEqual(validate_time("00:00"), (0, 0))
        self.assertEqual(validate_time("23:59"), (23, 59))
        self.assertEqual(validate_time("09:05"), (9, 5))

    def test_invalid_times_are_refused(self) -> None:
        for value in ("24:00", "12:60", "7:00", "0700", "", "12:6", "aa:bb", "-1:00"):
            with self.subTest(value=value):
                with self.assertRaises(ScheduleError):
                    validate_time(value)


class AddTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.state_dir = root / "state"
        self.agents_dir = root / "agents"

    def test_add_writes_plist_with_expected_keys(self) -> None:
        command = add_schedule(
            self.state_dir,
            self.agents_dir,
            "demo",
            "07:30",
            ["echo", "hello"],
        )
        target = self.agents_dir / f"{PLIST_PREFIX}demo.plist"
        self.assertTrue(target.exists())
        with target.open("rb") as handle:
            payload = plistlib.load(handle)
        self.assertEqual(payload["Label"], f"{PLIST_PREFIX}demo")
        self.assertEqual(payload["ProgramArguments"], ["echo", "hello"])
        self.assertEqual(
            payload["StartCalendarInterval"], {"Hour": 7, "Minute": 30}
        )
        logs = self.state_dir / "logs" / "demo.log"
        self.assertEqual(payload["StandardOutPath"], str(logs))
        self.assertEqual(payload["StandardErrorPath"], str(logs))
        self.assertIn("launchctl bootstrap gui/", command)
        self.assertIn(str(target), command)

    def test_add_registers_state(self) -> None:
        add_schedule(self.state_dir, self.agents_dir, "demo", "07:30", ["true"])
        data = _read_state(self.state_dir)
        self.assertEqual(list(data["schedules"]), ["demo"])
        entry = data["schedules"]["demo"]
        self.assertEqual(entry["at"], "07:30")
        self.assertEqual(entry["command"], ["true"])

    def test_add_without_command_is_refused(self) -> None:
        with self.assertRaises(ScheduleError):
            add_schedule(self.state_dir, self.agents_dir, "demo", "07:30", [])

    def test_duplicate_name_is_refused(self) -> None:
        add_schedule(self.state_dir, self.agents_dir, "demo", "07:30", ["true"])
        with self.assertRaises(ScheduleError):
            add_schedule(self.state_dir, self.agents_dir, "demo", "08:00", ["true"])

    def test_invalid_name_leaves_no_state(self) -> None:
        with self.assertRaises(ScheduleError):
            add_schedule(self.state_dir, self.agents_dir, "Demo", "07:30", ["true"])
        self.assertFalse((self.state_dir / "schedules.json").exists())

    def test_invalid_time_leaves_no_plist(self) -> None:
        with self.assertRaises(ScheduleError):
            add_schedule(self.state_dir, self.agents_dir, "demo", "25:00", ["true"])
        self.assertFalse(
            (self.agents_dir / f"{PLIST_PREFIX}demo.plist").exists()
        )

    def test_render_plist_is_valid_xml(self) -> None:
        data = render_plist("demo", ["true"], 1, 2, self.state_dir)
        payload = plistlib.loads(data)
        self.assertEqual(payload["StartCalendarInterval"], {"Hour": 1, "Minute": 2})


class ListRemoveTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.state_dir = root / "state"
        self.agents_dir = root / "agents"

    def test_list_is_sorted_by_name(self) -> None:
        add_schedule(self.state_dir, self.agents_dir, "zeta", "07:00", ["true"])
        add_schedule(self.state_dir, self.agents_dir, "alpha", "08:00", ["true"])
        names = [entry["name"] for entry in list_schedules(self.state_dir)]
        self.assertEqual(names, ["alpha", "zeta"])

    def test_remove_deletes_entry_and_plist(self) -> None:
        add_schedule(self.state_dir, self.agents_dir, "demo", "07:30", ["true"])
        target = self.agents_dir / f"{PLIST_PREFIX}demo.plist"
        command = remove_schedule(self.state_dir, self.agents_dir, "demo")
        self.assertEqual(list_schedules(self.state_dir), [])
        self.assertFalse(target.exists())
        self.assertIn("launchctl bootout gui/", command)
        self.assertIn(f"{PLIST_PREFIX}demo", command)

    def test_remove_unknown_name_is_refused(self) -> None:
        with self.assertRaises(ScheduleError):
            remove_schedule(self.state_dir, self.agents_dir, "ghost")

    def test_remove_without_plist_still_succeeds(self) -> None:
        add_schedule(self.state_dir, self.agents_dir, "demo", "07:30", ["true"])
        (self.agents_dir / f"{PLIST_PREFIX}demo.plist").unlink()
        remove_schedule(self.state_dir, self.agents_dir, "demo")
        self.assertEqual(list_schedules(self.state_dir), [])

    def test_corrupt_state_is_refused(self) -> None:
        self.state_dir.mkdir(parents=True)
        (self.state_dir / "schedules.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(ScheduleError):
            list_schedules(self.state_dir)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.state_dir = str(root / "state")
        self.agents_dir = str(root / "agents")

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_add_list_remove_roundtrip(self) -> None:
        base = ["--state-dir", self.state_dir, "--agents-dir", self.agents_dir]
        code, out, _ = self._run(
            base + ["add", "demo", "--at", "07:30", "--", "echo", "hi"]
        )
        self.assertEqual(code, EXIT_OK)
        self.assertIn("launchctl bootstrap gui/", out)
        self.assertTrue(
            Path(self.agents_dir, f"{PLIST_PREFIX}demo.plist").exists()
        )

        code, out, _ = self._run(base + ["list"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn("demo 07:30 echo hi", out)

        code, out, _ = self._run(base + ["remove", "demo"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn("launchctl bootout gui/", out)
        self.assertFalse(
            Path(self.agents_dir, f"{PLIST_PREFIX}demo.plist").exists()
        )

        code, out, _ = self._run(base + ["list"])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(out, "")

    def test_add_without_separator_is_refused(self) -> None:
        base = ["--state-dir", self.state_dir, "--agents-dir", self.agents_dir]
        with self.assertRaises(SystemExit) as ctx:
            self._run(base + ["add", "demo", "--at", "07:30"])
        self.assertEqual(ctx.exception.code, EXIT_INVALID)

    def test_invalid_name_exits_2(self) -> None:
        base = ["--state-dir", self.state_dir, "--agents-dir", self.agents_dir]
        code, _, err = self._run(
            base + ["add", "Demo", "--at", "07:30", "--", "true"]
        )
        self.assertEqual(code, EXIT_INVALID)
        self.assertIn("name", err)

    def test_invalid_time_exits_2(self) -> None:
        base = ["--state-dir", self.state_dir, "--agents-dir", self.agents_dir]
        code, _, err = self._run(
            base + ["add", "demo", "--at", "25:00", "--", "true"]
        )
        self.assertEqual(code, EXIT_INVALID)
        self.assertIn("time", err)

    def test_remove_unknown_exits_2(self) -> None:
        base = ["--state-dir", self.state_dir, "--agents-dir", self.agents_dir]
        code, _, err = self._run(base + ["remove", "ghost"])
        self.assertEqual(code, EXIT_INVALID)
        self.assertIn("unknown", err)

    def test_bootstrap_command_uses_current_uid(self) -> None:
        import os

        command = bootstrap_command(self.agents_dir, "demo")
        self.assertEqual(
            command, f"launchctl bootstrap gui/{os.getuid()} "
            f"{Path(self.agents_dir) / (PLIST_PREFIX + 'demo.plist')}"
        )

    def test_plist_path_helper(self) -> None:
        target = plist_path(self.agents_dir, "demo")
        self.assertEqual(target.name, f"{PLIST_PREFIX}demo.plist")


if __name__ == "__main__":
    unittest.main()