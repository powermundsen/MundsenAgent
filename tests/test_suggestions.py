from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from mundsen_agent.suggestions import (
    EXIT_INVALID,
    EXIT_OK,
    EXIT_REJECTED,
    EXIT_UNKNOWN_KEY,
    STATUS_ACCEPTED,
    STATUS_NEW,
    STATUS_REJECTED,
    SuggestionError,
    add_suggestion,
    accept_suggestion,
    list_suggestions,
    main,
    reject_suggestion,
    status_of,
    validate_key,
    validate_text,
)


class ValidationTests(unittest.TestCase):
    def test_valid_keys(self) -> None:
        for key in ("a", "Key-1", "feat_2", "0", "a.b.c", "A1_b-c.d"):
            with self.subTest(key=key):
                self.assertEqual(validate_key(key), key)

    def test_invalid_keys_are_refused(self) -> None:
        for key in ("", "-lead", ".lead", "_lead", "has space", "æøå", "a/b"):
            with self.subTest(key=key):
                with self.assertRaises(SuggestionError):
                    validate_key(key)

    def test_empty_text_is_refused(self) -> None:
        for text in ("", "   ", "\n"):
            with self.subTest(text=text):
                with self.assertRaises(SuggestionError):
                    validate_text(text)

    def test_text_over_byte_limit_is_refused(self) -> None:
        with self.assertRaises(SuggestionError):
            validate_text("x" * 4097)
        self.assertEqual(validate_text("x" * 4096), "x" * 4096)


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"

    def test_add_then_status_new(self) -> None:
        self.assertEqual(add_suggestion(self.state_dir, "k", "text"), STATUS_NEW)
        self.assertEqual(status_of(self.state_dir, "k"), STATUS_NEW)

    def test_unknown_key_status_is_unknown(self) -> None:
        self.assertEqual(status_of(self.state_dir, "nope"), "unknown")

    def test_accept_sets_status(self) -> None:
        add_suggestion(self.state_dir, "k", "text")
        self.assertEqual(accept_suggestion(self.state_dir, "k"), STATUS_ACCEPTED)
        self.assertEqual(status_of(self.state_dir, "k"), STATUS_ACCEPTED)

    def test_reject_sets_status(self) -> None:
        add_suggestion(self.state_dir, "k", "text")
        self.assertEqual(reject_suggestion(self.state_dir, "k"), STATUS_REJECTED)
        self.assertEqual(status_of(self.state_dir, "k"), STATUS_REJECTED)

    def test_accept_unknown_key_raises(self) -> None:
        with self.assertRaises(KeyError):
            accept_suggestion(self.state_dir, "nope")

    def test_reject_unknown_key_raises(self) -> None:
        with self.assertRaises(KeyError):
            reject_suggestion(self.state_dir, "nope")

    def test_add_on_rejected_changes_nothing(self) -> None:
        add_suggestion(self.state_dir, "k", "old")
        reject_suggestion(self.state_dir, "k")
        status = add_suggestion(self.state_dir, "k", "new")
        self.assertEqual(status, STATUS_REJECTED)
        self.assertEqual(status_of(self.state_dir, "k"), STATUS_REJECTED)

    def test_rejected_cannot_be_accepted_again(self) -> None:
        add_suggestion(self.state_dir, "k", "text")
        reject_suggestion(self.state_dir, "k")
        # accept on a rejected key changes nothing and reports the
        # rejected status back.
        self.assertEqual(
            accept_suggestion(self.state_dir, "k"), STATUS_REJECTED
        )
        self.assertEqual(status_of(self.state_dir, "k"), STATUS_REJECTED)

    def test_rejected_record_is_untouched_after_accept(self) -> None:
        add_suggestion(self.state_dir, "k", "text")
        reject_suggestion(self.state_dir, "k")
        path = self.state_dir / "suggestions.json"
        before = json.loads(path.read_text(encoding="utf-8"))
        accept_suggestion(self.state_dir, "k")
        after = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(before, after)
        self.assertEqual(after["k"]["status"], STATUS_REJECTED)

    def test_add_on_accepted_changes_nothing_and_exits_zero(self) -> None:
        add_suggestion(self.state_dir, "k", "one")
        accept_suggestion(self.state_dir, "k")
        before = json.loads(
            (self.state_dir / "suggestions.json").read_text(encoding="utf-8")
        )
        self.assertEqual(add_suggestion(self.state_dir, "k", "two"), STATUS_ACCEPTED)
        after = json.loads(
            (self.state_dir / "suggestions.json").read_text(encoding="utf-8")
        )
        self.assertEqual(before, after)
        self.assertEqual(status_of(self.state_dir, "k"), STATUS_ACCEPTED)

    def test_list_returns_sorted_pairs(self) -> None:
        add_suggestion(self.state_dir, "b", "2")
        add_suggestion(self.state_dir, "a", "1")
        add_suggestion(self.state_dir, "c", "3")
        self.assertEqual(
            list_suggestions(self.state_dir),
            [("a", STATUS_NEW), ("b", STATUS_NEW), ("c", STATUS_NEW)],
        )

    def test_list_empty_state(self) -> None:
        self.assertEqual(list_suggestions(self.state_dir), [])

    def test_state_is_json_on_disk(self) -> None:
        add_suggestion(self.state_dir, "k", "hello")
        path = self.state_dir / "suggestions.json"
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["k"]["text"], "hello")
        self.assertEqual(data["k"]["status"], STATUS_NEW)

    def test_no_temp_files_left_behind(self) -> None:
        add_suggestion(self.state_dir, "k", "hello")
        leftovers = [
            p.name
            for p in self.state_dir.iterdir()
            if p.name not in ("suggestions.json", "suggestions.lock")
        ]
        self.assertEqual(leftovers, [])

    def test_corrupt_state_raises(self) -> None:
        self.state_dir.mkdir(parents=True)
        (self.state_dir / "suggestions.json").write_text("{not json", "utf-8")
        with self.assertRaises(SuggestionError):
            status_of(self.state_dir, "k")


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")

    def test_add_exits_zero(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "add", "k", "text"]),
            EXIT_OK,
        )

    def test_accept_exits_zero(self) -> None:
        main(["--state-dir", self.state_dir, "add", "k", "text"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "accept", "k"]), EXIT_OK
        )

    def test_reject_exits_zero(self) -> None:
        main(["--state-dir", self.state_dir, "add", "k", "text"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "reject", "k"]), EXIT_OK
        )

    def test_accept_unknown_key_exits_one(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "accept", "nope"]),
            EXIT_UNKNOWN_KEY,
        )

    def test_reject_unknown_key_exits_one(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "reject", "nope"]),
            EXIT_UNKNOWN_KEY,
        )

    def test_status_new_exits_zero(self) -> None:
        main(["--state-dir", self.state_dir, "add", "k", "text"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "status", "k"]), EXIT_OK
        )

    def test_status_accepted_exits_zero(self) -> None:
        main(["--state-dir", self.state_dir, "add", "k", "text"])
        main(["--state-dir", self.state_dir, "accept", "k"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "status", "k"]), EXIT_OK
        )

    def test_status_unknown_exits_zero(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "status", "nope"]), EXIT_OK
        )

    def test_status_rejected_exits_ten(self) -> None:
        main(["--state-dir", self.state_dir, "add", "k", "text"])
        main(["--state-dir", self.state_dir, "reject", "k"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "status", "k"]),
            EXIT_REJECTED,
        )

    def test_add_on_rejected_exits_ten_and_changes_nothing(self) -> None:
        main(["--state-dir", self.state_dir, "add", "k", "old"])
        main(["--state-dir", self.state_dir, "reject", "k"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "add", "k", "new"]),
            EXIT_REJECTED,
        )
        # Status is still rejected and the text is unchanged.
        self.assertEqual(
            main(["--state-dir", self.state_dir, "status", "k"]),
            EXIT_REJECTED,
        )
        data = json.loads(
            (Path(self.state_dir) / "suggestions.json").read_text("utf-8")
        )
        self.assertEqual(data["k"]["text"], "old")
        self.assertEqual(data["k"]["status"], STATUS_REJECTED)

    def test_accept_on_rejected_exits_ten_and_changes_nothing(self) -> None:
        main(["--state-dir", self.state_dir, "add", "k", "old"])
        main(["--state-dir", self.state_dir, "reject", "k"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "accept", "k"]),
            EXIT_REJECTED,
        )
        # Status is still rejected and the record is unchanged.
        self.assertEqual(
            main(["--state-dir", self.state_dir, "status", "k"]),
            EXIT_REJECTED,
        )
        data = json.loads(
            (Path(self.state_dir) / "suggestions.json").read_text("utf-8")
        )
        self.assertEqual(data["k"]["text"], "old")
        self.assertEqual(data["k"]["status"], STATUS_REJECTED)

    def test_list_exits_zero(self) -> None:
        main(["--state-dir", self.state_dir, "add", "b", "2"])
        main(["--state-dir", self.state_dir, "add", "a", "1"])
        self.assertEqual(
            main(["--state-dir", self.state_dir, "list"]), EXIT_OK
        )

    def test_list_empty_exits_zero(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "list"]), EXIT_OK
        )

    def test_invalid_key_exits_two(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "add", "bad key", "x"]),
            EXIT_INVALID,
        )

    def test_empty_text_exits_two(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "add", "k", "   "]),
            EXIT_INVALID,
        )

    def test_full_workflow(self) -> None:
        d = self.state_dir
        self.assertEqual(
            main(["--state-dir", d, "add", "idea-1", "do the thing"]),
            EXIT_OK,
        )
        self.assertEqual(main(["--state-dir", d, "status", "idea-1"]), EXIT_OK)
        self.assertEqual(main(["--state-dir", d, "accept", "idea-1"]), EXIT_OK)
        self.assertEqual(main(["--state-dir", d, "status", "idea-1"]), EXIT_OK)
        self.assertEqual(main(["--state-dir", d, "list"]), EXIT_OK)
        self.assertEqual(
            main(["--state-dir", d, "add", "idea-2", "another"]), EXIT_OK
        )
        self.assertEqual(main(["--state-dir", d, "reject", "idea-2"]), EXIT_OK)
        self.assertEqual(
            main(["--state-dir", d, "status", "idea-2"]), EXIT_REJECTED
        )
        self.assertEqual(
            main(["--state-dir", d, "add", "idea-2", "retry"]), EXIT_REJECTED
        )
        # A rejected suggestion can never be accepted again either.
        self.assertEqual(
            main(["--state-dir", d, "accept", "idea-2"]), EXIT_REJECTED
        )
        self.assertEqual(
            main(["--state-dir", d, "status", "idea-2"]), EXIT_REJECTED
        )

    def test_add_on_accepted_exits_zero_and_changes_nothing(self) -> None:
        d = self.state_dir
        self.assertEqual(
            main(["--state-dir", d, "add", "k", "one"]), EXIT_OK
        )
        self.assertEqual(main(["--state-dir", d, "accept", "k"]), EXIT_OK)
        path = Path(d) / "suggestions.json"
        before = json.loads(path.read_text(encoding="utf-8"))
        # add on an accepted suggestion: exit 0, no change.
        self.assertEqual(
            main(["--state-dir", d, "add", "k", "two"]), EXIT_OK
        )
        after = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(before, after)
        self.assertEqual(after["k"]["status"], STATUS_ACCEPTED)
        self.assertEqual(after["k"]["text"], "one")


class LockingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")

    def test_lock_file_is_created_in_state_dir(self) -> None:
        add_suggestion(self.state_dir, "k", "text")
        self.assertTrue(
            (Path(self.state_dir) / "suggestions.lock").exists()
        )

    def test_concurrent_adds_of_different_keys_all_survive(self) -> None:
        # Hammer the state file from many threads at once; the flock must
        # keep every record.
        def worker(index: int) -> None:
            add_suggestion(self.state_dir, f"k{index}", f"text-{index}")

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        data = json.loads(
            (Path(self.state_dir) / "suggestions.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(data), 20)
        for index in range(20):
            self.assertEqual(data[f"k{index}"]["text"], f"text-{index}")

    def test_concurrent_accept_and_add_race_keeps_consistent_state(self) -> None:
        # One thread accepts while another keeps adding; the file must
        # always stay valid JSON with consistent statuses.
        add_suggestion(self.state_dir, "k", "text")
        stop = threading.Event()
        errors = []

        def accepter() -> None:
            while not stop.is_set():
                try:
                    accept_suggestion(self.state_dir, "k")
                except Exception as exc:  # pragma: no cover - defensive
                    errors.append(exc)

        def adder() -> None:
            for index in range(10):
                try:
                    add_suggestion(self.state_dir, f"other{index}", "x")
                except Exception as exc:  # pragma: no cover - defensive
                    errors.append(exc)

        threads = [threading.Thread(target=accepter) for _ in range(3)]
        threads += [threading.Thread(target=adder) for _ in range(3)]
        for thread in threads:
            thread.start()
        # Give the racers a moment, then stop the accepters before joining
        # so the test does not wait on threads that only end on `stop`.
        time.sleep(0.5)
        stop.set()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])
        data = json.loads(
            (Path(self.state_dir) / "suggestions.json").read_text(encoding="utf-8")
        )
        self.assertEqual(data["k"]["status"], STATUS_ACCEPTED)


if __name__ == "__main__":
    unittest.main()
