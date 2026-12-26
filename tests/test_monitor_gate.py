from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mundsen_agent.monitor_gate import (
    EXIT_CHANGED,
    EXIT_COMMAND_FAILED,
    EXIT_COMMIT_MISSING,
    EXIT_UNCHANGED,
    MonitorGateError,
    check,
    commit,
    main,
    output_hash,
    validate_name,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"


class NameValidationTests(unittest.TestCase):
    def test_valid_names(self) -> None:
        for name in ("a", "job-1", "check_2", "0", "a-b_c9"):
            with self.subTest(name=name):
                self.assertEqual(validate_name(name), name)

    def test_invalid_names_are_refused(self) -> None:
        for name in ("", "Job", "has space", "a.b", "a/b", "æøå", "a b"):
            with self.subTest(name=name):
                with self.assertRaises(MonitorGateError):
                    validate_name(name)


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"

    def test_first_check_records_pending_and_exits_changed(self) -> None:
        code = check(self.state_dir, "job", ["printf", "hello"])
        self.assertEqual(code, EXIT_CHANGED)
        data = json.loads((self.state_dir / "monitor.json").read_text())
        entry = data["names"]["job"]
        self.assertEqual(entry["pending"], hashlib.sha256(b"hello").hexdigest())
        self.assertIsNone(entry["current"])

    def test_same_output_is_unchanged_only_after_commit(self) -> None:
        self.assertEqual(check(self.state_dir, "job", ["printf", "hello"]), EXIT_CHANGED)
        # Without a commit the next check still says changed.
        self.assertEqual(check(self.state_dir, "job", ["printf", "hello"]), EXIT_CHANGED)
        commit(self.state_dir, "job")
        self.assertEqual(check(self.state_dir, "job", ["printf", "hello"]), EXIT_UNCHANGED)

    def test_new_output_is_changed_again(self) -> None:
        self.assertEqual(check(self.state_dir, "job", ["printf", "hello"]), EXIT_CHANGED)
        self.assertEqual(check(self.state_dir, "job", ["printf", "world"]), EXIT_CHANGED)

    def test_failing_command_exits_two_and_changes_nothing(self) -> None:
        code = check(self.state_dir, "job", [sys.executable, "-c", "import sys; sys.exit(7)"])
        self.assertEqual(code, EXIT_COMMAND_FAILED)
        self.assertFalse((self.state_dir / "monitor.json").exists())

    def test_missing_command_exits_two(self) -> None:
        code = check(self.state_dir, "job", ["definitely-not-a-command-xyz"])
        self.assertEqual(code, EXIT_COMMAND_FAILED)
        self.assertFalse((self.state_dir / "monitor.json").exists())

    def test_failing_command_does_not_clear_pending(self) -> None:
        check(self.state_dir, "job", ["printf", "one"])
        code = check(self.state_dir, "job", [sys.executable, "-c", "import sys; sys.exit(1)"])
        self.assertEqual(code, EXIT_COMMAND_FAILED)
        data = json.loads((self.state_dir / "monitor.json").read_text())
        self.assertEqual(
            data["names"]["job"]["pending"], hashlib.sha256(b"one").hexdigest()
        )

    def test_names_are_independent(self) -> None:
        self.assertEqual(check(self.state_dir, "a", ["printf", "same"]), EXIT_CHANGED)
        self.assertEqual(check(self.state_dir, "b", ["printf", "same"]), EXIT_CHANGED)
        commit(self.state_dir, "a")
        self.assertEqual(check(self.state_dir, "a", ["printf", "same"]), EXIT_UNCHANGED)
        # b was never committed, so it still reports changed.
        self.assertEqual(check(self.state_dir, "b", ["printf", "same"]), EXIT_CHANGED)

    def test_invalid_name_is_refused(self) -> None:
        with self.assertRaises(MonitorGateError):
            check(self.state_dir, "Bad Name", ["printf", "x"])

    def test_empty_command_is_refused(self) -> None:
        with self.assertRaises(MonitorGateError):
            check(self.state_dir, "job", [])

    def test_state_is_written_atomically_without_leftover_temp_files(self) -> None:
        check(self.state_dir, "job", ["printf", "hello"])
        leftovers = [
            path.name
            for path in self.state_dir.iterdir()
            if path.name != "monitor.json"
        ]
        self.assertEqual(leftovers, [])


class CommitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"

    def test_commit_without_pending_exits_one(self) -> None:
        self.assertEqual(commit(self.state_dir, "job"), EXIT_COMMIT_MISSING)
        check(self.state_dir, "job", ["printf", "hello"])
        # pending exists now, commit succeeds
        self.assertEqual(commit(self.state_dir, "job"), EXIT_CHANGED)

    def test_commit_makes_pending_current(self) -> None:
        check(self.state_dir, "job", ["printf", "hello"])
        self.assertEqual(commit(self.state_dir, "job"), EXIT_CHANGED)
        data = json.loads((self.state_dir / "monitor.json").read_text())
        entry = data["names"]["job"]
        self.assertEqual(entry["current"], hashlib.sha256(b"hello").hexdigest())
        self.assertIsNone(entry["pending"])

    def test_after_commit_same_output_is_unchanged(self) -> None:
        check(self.state_dir, "job", ["printf", "hello"])
        commit(self.state_dir, "job")
        self.assertEqual(check(self.state_dir, "job", ["printf", "hello"]), EXIT_UNCHANGED)

    def test_without_commit_next_check_still_says_changed(self) -> None:
        check(self.state_dir, "job", ["printf", "hello"])
        # no commit; a fresh check of the same output is still "changed"
        self.assertEqual(check(self.state_dir, "job", ["printf", "hello"]), EXIT_CHANGED)

    def test_commit_twice_exits_one_the_second_time(self) -> None:
        check(self.state_dir, "job", ["printf", "hello"])
        self.assertEqual(commit(self.state_dir, "job"), EXIT_CHANGED)
        self.assertEqual(commit(self.state_dir, "job"), EXIT_COMMIT_MISSING)

    def test_invalid_name_is_refused(self) -> None:
        with self.assertRaises(MonitorGateError):
            commit(self.state_dir, "NO")


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")

    def run_cli(self, *args: str) -> int:
        return main(["--state-dir", self.state_dir, *args])

    def test_check_commit_flow_through_main(self) -> None:
        self.assertEqual(
            self.run_cli("check", "job", "--", "printf", "hello"), EXIT_CHANGED
        )
        # Without a commit the next check still says changed.
        self.assertEqual(self.run_cli("check", "job", "--", "printf", "hello"), EXIT_CHANGED)
        self.assertEqual(self.run_cli("commit", "job"), EXIT_CHANGED)
        self.assertEqual(self.run_cli("check", "job", "--", "printf", "hello"), EXIT_UNCHANGED)
        self.assertEqual(self.run_cli("commit", "job"), EXIT_COMMIT_MISSING)

    def test_invalid_name_exits_two_via_main(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            self.run_cli("check", "Bad", "--", "printf", "x")
        self.assertEqual(ctx.exception.code, 2)

    def test_module_cli_end_to_end(self) -> None:
        env = dict(os.environ, PYTHONPATH=str(SRC))
        first = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.monitor_gate",
                "--state-dir",
                self.state_dir,
                "check",
                "job",
                "--",
                "printf",
                "hello",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(first.returncode, EXIT_CHANGED)
        second = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.monitor_gate",
                "--state-dir",
                self.state_dir,
                "check",
                "job",
                "--",
                "printf",
                "hello",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        # Without a commit the next check still says changed.
        self.assertEqual(second.returncode, EXIT_CHANGED)
        failed = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.monitor_gate",
                "--state-dir",
                self.state_dir,
                "check",
                "job",
                "--",
                sys.executable,
                "-c",
                "import sys; sys.exit(3)",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(failed.returncode, EXIT_COMMAND_FAILED)
        committed = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.monitor_gate",
                "--state-dir",
                self.state_dir,
                "commit",
                "job",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(committed.returncode, EXIT_CHANGED)
        missing = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.monitor_gate",
                "--state-dir",
                self.state_dir,
                "commit",
                "job",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(missing.returncode, EXIT_COMMIT_MISSING)


class HashTests(unittest.TestCase):
    def test_output_hash_is_sha256_hex(self) -> None:
        self.assertEqual(
            output_hash(b"hello"),
            hashlib.sha256(b"hello").hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()