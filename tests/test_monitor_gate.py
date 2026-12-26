from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import mundsen_agent.monitor_gate as monitor_gate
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

    def test_unchanged_check_clears_pending_so_commit_exits_one(self) -> None:
        # Record a pending hash, commit it, then create a new pending
        # hash. A check that matches the committed hash must clear the
        # pending hash so a later commit exits 1.
        check(self.state_dir, "job", ["printf", "one"])
        commit(self.state_dir, "job")
        check(self.state_dir, "job", ["printf", "two"])
        # pending is now the hash of "two"
        data = json.loads((self.state_dir / "monitor.json").read_text())
        self.assertIsNotNone(data["names"]["job"]["pending"])
        # Check with the same output as committed ("one") -> exit 3,
        # pending cleared.
        self.assertEqual(
            check(self.state_dir, "job", ["printf", "one"]), EXIT_UNCHANGED
        )
        data = json.loads((self.state_dir / "monitor.json").read_text())
        self.assertIsNone(data["names"]["job"]["pending"])
        # A commit now exits 1 because there is nothing pending.
        self.assertEqual(commit(self.state_dir, "job"), EXIT_COMMIT_MISSING)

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

    def test_oserror_from_subprocess_exits_two_without_traceback(self) -> None:
        for error in (
            FileNotFoundError("no such file"),
            PermissionError("permission denied"),
            OSError("generic failure"),
        ):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(
                    monitor_gate, "run_command", side_effect=error
                ):
                    code = check(self.state_dir, "job", ["printf", "hello"])
                self.assertEqual(code, EXIT_COMMAND_FAILED)
        self.assertFalse((self.state_dir / "monitor.json").exists())

    def test_oserror_via_main_exits_two(self) -> None:
        with mock.patch.object(
            monitor_gate, "run_command", side_effect=OSError("boom")
        ):
            self.assertEqual(
                main(["--state-dir", str(self.state_dir), "check", "job",
                      "--", "printf", "hello"]),
                EXIT_COMMAND_FAILED,
            )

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
            if path.name not in ("monitor.json", "monitor.lock")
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


class LockingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"

    def test_lock_file_is_created_in_state_dir(self) -> None:
        check(self.state_dir, "job", ["printf", "hello"])
        self.assertTrue((self.state_dir / "monitor.lock").exists())

    def test_lock_is_not_held_while_command_runs(self) -> None:
        import fcntl

        observed = {}

        def fake_run(command):
            # While the monitored command runs, the lock must be free.
            handle = open(self.state_dir / "monitor.lock", "a+")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                observed["lock_free_during_command"] = True
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()
            return subprocess.CompletedProcess(command, 0, b"hello", b"")

        # Ensure the state dir and lock file exist before the check runs.
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / "monitor.lock").touch()

        with mock.patch.object(monitor_gate, "run_command", side_effect=fake_run):
            code = check(self.state_dir, "job", ["printf", "hello"])
        self.assertEqual(code, EXIT_CHANGED)
        self.assertTrue(observed.get("lock_free_during_command"))

    def test_concurrent_checks_of_same_name_do_not_lose_writes(self) -> None:
        # Two threads check the same name with different outputs; the
        # state file must remain valid and hold one of the hashes.
        results = []

        def worker(payload: bytes) -> None:
            def fake_run(command):
                time.sleep(0.01)
                return subprocess.CompletedProcess(command, 0, payload, b"")

            with mock.patch.object(monitor_gate, "run_command", side_effect=fake_run):
                results.append(check(self.state_dir, "job", ["cmd"]))

        threads = [threading.Thread(target=worker, args=(b"one",)) for _ in range(5)]
        threads += [threading.Thread(target=worker, args=(b"two",)) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        data = json.loads((self.state_dir / "monitor.json").read_text())
        entry = data["names"]["job"]
        self.assertIn(
            entry["pending"],
            {hashlib.sha256(b"one").hexdigest(), hashlib.sha256(b"two").hexdigest()},
        )


if __name__ == "__main__":
    unittest.main()