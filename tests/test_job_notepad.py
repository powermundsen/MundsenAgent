from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mundsen_agent.job_notepad import (
    EXIT_KEY_MISSING,
    EXIT_LIMIT_EXCEEDED,
    EXIT_OK,
    JobNotepadError,
    LimitExceededError,
    delete_value,
    get_value,
    main,
    set_value,
    show_notes,
    validate_job,
)


class JobValidationTests(unittest.TestCase):
    def test_valid_jobs(self) -> None:
        for job in ("a", "job-1", "check_2", "0", "a-b_c9"):
            with self.subTest(job=job):
                self.assertEqual(validate_job(job), job)

    def test_invalid_jobs_are_refused(self) -> None:
        for job in ("", "Job", "has space", "a.b", "a/b", "æøå", "a b"):
            with self.subTest(job=job):
                with self.assertRaises(JobNotepadError):
                    validate_job(job)


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"

    def test_set_get_roundtrip(self) -> None:
        set_value(self.state_dir, "job1", "status", "done")
        self.assertEqual(get_value(self.state_dir, "job1", "status"), "done")

    def test_set_overwrites_existing_key(self) -> None:
        set_value(self.state_dir, "job1", "k", "one")
        set_value(self.state_dir, "job1", "k", "two")
        self.assertEqual(get_value(self.state_dir, "job1", "k"), "two")

    def test_get_unknown_key_raises(self) -> None:
        with self.assertRaises(KeyError):
            get_value(self.state_dir, "job1", "missing")

    def test_delete_removes_key(self) -> None:
        set_value(self.state_dir, "job1", "k", "v")
        delete_value(self.state_dir, "job1", "k")
        with self.assertRaises(KeyError):
            get_value(self.state_dir, "job1", "k")

    def test_delete_unknown_key_raises(self) -> None:
        with self.assertRaises(KeyError):
            delete_value(self.state_dir, "job1", "missing")

    def test_show_returns_sorted_pairs(self) -> None:
        set_value(self.state_dir, "job1", "b", "2")
        set_value(self.state_dir, "job1", "a", "1")
        set_value(self.state_dir, "job1", "c", "3")
        self.assertEqual(
            show_notes(self.state_dir, "job1"),
            [("a", "1"), ("b", "2"), ("c", "3")],
        )

    def test_show_empty_job(self) -> None:
        self.assertEqual(show_notes(self.state_dir, "job1"), [])

    def test_jobs_are_isolated(self) -> None:
        set_value(self.state_dir, "job-a", "k", "a-value")
        set_value(self.state_dir, "job-b", "k", "b-value")
        self.assertEqual(get_value(self.state_dir, "job-a", "k"), "a-value")
        self.assertEqual(get_value(self.state_dir, "job-b", "k"), "b-value")

    def test_state_is_json_on_disk(self) -> None:
        set_value(self.state_dir, "job1", "k", "v")
        path = self.state_dir / "job1.json"
        self.assertTrue(path.exists())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"k": "v"})

    def test_no_temp_files_left_behind(self) -> None:
        set_value(self.state_dir, "job1", "k", "v")
        leftovers = [p for p in self.state_dir.iterdir() if p.suffix == ".tmp"]
        self.assertEqual(leftovers, [])


class LimitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"

    def test_value_at_limit_is_accepted(self) -> None:
        set_value(self.state_dir, "job1", "k", "x" * 16384)
        self.assertEqual(get_value(self.state_dir, "job1", "k"), "x" * 16384)

    def test_value_over_limit_is_refused(self) -> None:
        with self.assertRaises(LimitExceededError):
            set_value(self.state_dir, "job1", "k", "x" * 16385)
        self.assertFalse((self.state_dir / "job1.json").exists())

    def test_utf8_value_counts_bytes_not_characters(self) -> None:
        # "æ" is two UTF-8 bytes; 8192 of them is 16384 bytes.
        set_value(self.state_dir, "job1", "k", "æ" * 8192)
        with self.assertRaises(LimitExceededError):
            set_value(self.state_dir, "job1", "k2", "æ" * 8193)

    def test_job_total_limit_counts_keys_and_values(self) -> None:
        # Fill up to just under the job cap with 16 KiB values.
        for index in range(3):
            set_value(self.state_dir, "job1", f"k{index}", "x" * 16384)
        # 3 * 16384 = 49152 bytes of values plus 6 bytes of keys.
        # One more full value would exceed 65536.
        with self.assertRaises(LimitExceededError):
            set_value(self.state_dir, "job1", "k9", "x" * 16384)
        # A small value that still fits is accepted.
        set_value(self.state_dir, "job1", "small", "y")

    def test_job_total_limit_exact_boundary(self) -> None:
        # Keys "a".."d" (4 bytes) plus values totalling 65532 bytes = 65536.
        notes = {
            "a": "x" * 16384,
            "b": "x" * 16384,
            "c": "x" * 16384,
            "d": "x" * 16380,
        }
        for key, value in notes.items():
            set_value(self.state_dir, "job1", key, value)
        # At exactly 65536 bytes; any addition must fail.
        with self.assertRaises(LimitExceededError):
            set_value(self.state_dir, "job1", "e", "z")
        # Replacing a value with a shorter one is fine.
        set_value(self.state_dir, "job1", "d", "short")
        self.assertEqual(get_value(self.state_dir, "job1", "d"), "short")

    def test_over_limit_set_changes_nothing(self) -> None:
        set_value(self.state_dir, "job1", "k", "old")
        with self.assertRaises(LimitExceededError):
            set_value(self.state_dir, "job1", "k", "x" * 16385)
        self.assertEqual(get_value(self.state_dir, "job1", "k"), "old")

    def test_replacing_with_smaller_value_frees_budget(self) -> None:
        set_value(self.state_dir, "job1", "k", "x" * 16384)
        set_value(self.state_dir, "job1", "k", "small")
        self.assertEqual(get_value(self.state_dir, "job1", "k"), "small")


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")

    def test_set_then_get_exits_zero(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "job1", "set", "k", "v"]),
            EXIT_OK,
        )
        self.assertEqual(
            main(["--state-dir", self.state_dir, "job1", "get", "k"]),
            EXIT_OK,
        )

    def test_get_unknown_key_exits_one(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "job1", "get", "nope"]),
            EXIT_KEY_MISSING,
        )

    def test_delete_unknown_key_exits_one(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "job1", "delete", "nope"]),
            EXIT_KEY_MISSING,
        )

    def test_delete_existing_key_exits_zero(self) -> None:
        main(["--state-dir", self.state_dir, "job1", "set", "k", "v"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "job1", "delete", "k"]),
            EXIT_OK,
        )

    def test_show_exits_zero_and_prints_sorted(self) -> None:
        main(["--state-dir", self.state_dir, "job1", "set", "b", "2"])
        main(["--state-dir", self.state_dir, "job1", "set", "a", "1"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "job1", "show"]), EXIT_OK
        )

    def test_invalid_job_exits_two(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "Job", "show"]),
            EXIT_LIMIT_EXCEEDED,
        )
        self.assertEqual(
            main(["--state-dir", self.state_dir, "has space", "show"]),
            EXIT_LIMIT_EXCEEDED,
        )

    def test_value_over_limit_exits_two(self) -> None:
        code = main(
            [
                "--state-dir",
                self.state_dir,
                "job1",
                "set",
                "k",
                "x" * 16385,
            ]
        )
        self.assertEqual(code, EXIT_LIMIT_EXCEEDED)
        self.assertFalse(Path(self.state_dir, "job1.json").exists())

    def test_job_total_over_limit_exits_two_and_changes_nothing(self) -> None:
        # Three full values plus keys is 49158 bytes; a fourth full value
        # would exceed 65536 and must be refused.
        for index in range(3):
            code = main(
                [
                    "--state-dir",
                    self.state_dir,
                    "job1",
                    "set",
                    f"k{index}",
                    "x" * 16384,
                ]
            )
            self.assertEqual(code, EXIT_OK)
        code = main(
            [
                "--state-dir",
                self.state_dir,
                "job1",
                "set",
                "extra",
                "x" * 16384,
            ]
        )
        self.assertEqual(code, EXIT_LIMIT_EXCEEDED)
        data = json.loads(
            (Path(self.state_dir) / "job1.json").read_text(encoding="utf-8")
        )
        self.assertEqual(sorted(data), ["k0", "k1", "k2"])


class ConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")

    def test_lock_file_is_created_in_state_dir(self) -> None:
        set_value(self.state_dir, "job1", "k", "v")
        self.assertTrue((Path(self.state_dir) / "notepad.lock").exists())

    def test_forty_parallel_sets_all_keep_their_keys(self) -> None:
        # 40 separate processes each set a different key on the same job;
        # the flock serialisation must keep every update.
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        processes = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "mundsen_agent.job_notepad",
                    "--state-dir",
                    self.state_dir,
                    "job1",
                    "set",
                    f"key-{index}",
                    f"value-{index}",
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for index in range(40)
        ]
        for process in processes:
            stdout, stderr = process.communicate(timeout=60)
            self.assertEqual(
                process.returncode,
                EXIT_OK,
                msg=f"process failed: {stderr.decode('utf-8', 'replace')}",
            )
        data = json.loads(
            (Path(self.state_dir) / "job1.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(data), 40)
        for index in range(40):
            self.assertEqual(data[f"key-{index}"], f"value-{index}")


if __name__ == "__main__":
    unittest.main()