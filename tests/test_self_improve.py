"""Tests for the daily self-improvement note scanner."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import mundsen_agent.self_improve as self_improve
from mundsen_agent.self_improve import (
    EXIT_COMMIT_MISSING,
    EXIT_INVALID,
    EXIT_OK,
    EXIT_UNCHANGED,
    SelfImproveError,
    changed_notes,
    commit,
    find_notes,
    main,
    note_hash,
    scan,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"


class TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.state_dir = base / "state"
        self.notes_dir = base / "notes"
        self.notes_dir.mkdir()

    def write_note(self, name: str, text: str = "hi") -> Path:
        path = self.notes_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class NoteHashTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "note.md"

    def test_note_hash_is_sha256_hex(self) -> None:
        self.path.write_bytes(b"hello")
        self.assertEqual(
            note_hash(self.path), hashlib.sha256(b"hello").hexdigest()
        )

    def test_hash_changes_with_content(self) -> None:
        self.path.write_text("one", encoding="utf-8")
        first = note_hash(self.path)
        self.path.write_text("two", encoding="utf-8")
        self.assertNotEqual(first, note_hash(self.path))


class FindNotesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.notes_dir = Path(self._tmp.name) / "notes"
        self.notes_dir.mkdir()

    def test_finds_markdown_files_recursively(self) -> None:
        (self.notes_dir / "a.md").write_text("a")
        (self.notes_dir / "sub").mkdir()
        (self.notes_dir / "sub" / "b.md").write_text("b")
        (self.notes_dir / "sub" / "deep").mkdir()
        (self.notes_dir / "sub" / "deep" / "c.md").write_text("c")
        (self.notes_dir / "ignore.txt").write_text("x")
        found = [p.name for p in find_notes(self.notes_dir)]
        self.assertEqual(found, ["a.md", "b.md", "c.md"])

    def test_missing_directory_raises(self) -> None:
        with self.assertRaises(SelfImproveError):
            find_notes(self.notes_dir / "nope")

    def test_empty_directory_returns_empty_list(self) -> None:
        self.assertEqual(find_notes(self.notes_dir), [])

    def test_symlinked_notes_are_skipped(self) -> None:
        target = Path(self._tmp.name) / "outside.md"
        target.write_text("outside")
        os.symlink(target, self.notes_dir / "link.md")
        (self.notes_dir / "real.md").write_text("real")
        found = [p.name for p in find_notes(self.notes_dir)]
        self.assertEqual(found, ["real.md"])

    def test_oversized_notes_are_skipped(self) -> None:
        big = self.notes_dir / "big.md"
        big.write_bytes(b"x" * (self_improve.MAX_NOTE_BYTES + 1))
        small = self.notes_dir / "small.md"
        small.write_text("small")
        found = [p.name for p in find_notes(self.notes_dir)]
        self.assertEqual(found, ["small.md"])


class ChangedNotesTests(TempDirTestCase):
    def test_first_scan_marks_every_note_pending(self) -> None:
        self.write_note("a.md", "one")
        self.write_note("b.md", "two")
        changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual([p.name for p in changed], ["a.md", "b.md"])
        self.assertEqual(set(pending), {"a.md", "b.md"})
        data = json.loads((self.state_dir / "self_improve.json").read_text())
        self.assertEqual(data["pending"], pending)
        self.assertEqual(data["committed"], {})

    def test_unchanged_note_after_commit_is_not_changed(self) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual(changed, [])
        self.assertEqual(pending, {})

    def test_new_note_is_changed(self) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        self.write_note("b.md", "two")
        changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual([p.name for p in changed], ["b.md"])
        self.assertEqual(pending, {"b.md": hashlib.sha256(b"two").hexdigest()})

    def test_modified_note_is_changed(self) -> None:
        path = self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        path.write_text("two", encoding="utf-8")
        changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual([p.name for p in changed], ["a.md"])
        self.assertEqual(pending, {"a.md": hashlib.sha256(b"two").hexdigest()})

    def test_deleted_note_is_not_reported(self) -> None:
        path = self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        path.unlink()
        changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual(changed, [])
        self.assertEqual(pending, {})

    def test_scan_without_commit_reports_same_note_again(self) -> None:
        self.write_note("a.md", "one")
        first, _ = changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        # Modify and scan without committing.
        (self.notes_dir / "a.md").write_text("two", encoding="utf-8")
        second, _ = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual([p.name for p in second], ["a.md"])
        # Without a commit, scanning again still reports the change.
        third, _ = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual([p.name for p in third], ["a.md"])

    def test_changes_after_prompt_come_next_time(self) -> None:
        # The core requirement: commit marks the shown versions handled;
        # anything changed after the prompt is picked up next time.
        path = self.write_note("a.md", "one")
        scan(self.state_dir, self.notes_dir, "look through")
        commit(self.state_dir)
        path.write_text("two", encoding="utf-8")
        self.write_note("b.md", "new")
        code = scan(self.state_dir, self.notes_dir, "igjen")
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(
            commit(self.state_dir), EXIT_OK
        )
        self.assertEqual(
            scan(self.state_dir, self.notes_dir, "calm"), EXIT_UNCHANGED
        )

    def test_no_changes_leaves_state_untouched(self) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        before = (self.state_dir / "self_improve.json").read_text()
        changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual(changed, [])
        self.assertEqual(pending, {})
        after = (self.state_dir / "self_improve.json").read_text()
        self.assertEqual(before, after)

    def test_unreadable_note_is_skipped(self) -> None:
        self.write_note("a.md", "one")
        with mock.patch.object(
            self_improve, "note_hash", side_effect=OSError("boom")
        ):
            changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual(changed, [])
        self.assertEqual(pending, {})

    def test_notes_in_subdirectories_use_relative_keys(self) -> None:
        self.write_note("sub/deep/c.md", "c")
        changed, pending = changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual(list(pending), [str(Path("sub/deep/c.md"))])
        self.assertEqual([str(p.relative_to(self.notes_dir)) for p in changed],
                         [str(Path("sub/deep/c.md"))])


class CommitTests(TempDirTestCase):
    def test_commit_without_pending_exits_one(self) -> None:
        self.assertEqual(commit(self.state_dir), EXIT_COMMIT_MISSING)
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual(commit(self.state_dir), EXIT_OK)

    def test_commit_makes_pending_committed(self) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        data = json.loads((self.state_dir / "self_improve.json").read_text())
        self.assertEqual(
            data["committed"],
            {"a.md": hashlib.sha256(b"one").hexdigest()},
        )
        self.assertEqual(data["pending"], {})

    def test_commit_twice_exits_one_the_second_time(self) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        self.assertEqual(commit(self.state_dir), EXIT_OK)
        self.assertEqual(commit(self.state_dir), EXIT_COMMIT_MISSING)

    def test_commit_without_state_file_exits_one(self) -> None:
        self.assertEqual(commit(self.state_dir), EXIT_COMMIT_MISSING)


class ScanTests(TempDirTestCase):
    def test_scan_prints_instruction_and_paths(self) -> None:
        self.write_note("a.md", "one")
        (self.notes_dir / "sub").mkdir()
        (self.notes_dir / "sub" / "b.md").write_text("two", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-c", (
                "import sys; from mundsen_agent.self_improve import scan; "
                "sys.exit(scan(sys.argv[1], sys.argv[2], sys.argv[3]))"
            ), str(self.state_dir), str(self.notes_dir), "deal with it"],
            capture_output=True,
            env=dict(os.environ, PYTHONPATH=str(SRC)),
            check=False,
        )
        self.assertEqual(result.returncode, EXIT_OK)
        text = result.stdout.decode("utf-8")
        self.assertIn("repeated work", text)
        self.assertIn("corrections", text)
        self.assertIn("fixes", text)
        self.assertIn("ways of working", text)
        self.assertIn("note", text)
        self.assertIn("skill", text)
        self.assertIn("never", text.lower())
        self.assertIn("a.md", text)
        self.assertIn(str(Path("sub/b.md")), text)
        self.assertIn("deal with it", text)

    def test_scan_without_changes_prints_nothing_and_exits_three(
        self,
    ) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        commit(self.state_dir)
        with mock.patch("sys.stdout") as fake_stdout:
            code = scan(self.state_dir, self.notes_dir, "calm")
        self.assertEqual(code, EXIT_UNCHANGED)
        fake_stdout.write.assert_not_called()

    def test_scan_on_empty_notes_dir_exits_three(self) -> None:
        with mock.patch("sys.stdout") as fake_stdout:
            code = scan(self.state_dir, self.notes_dir, "empty")
        self.assertEqual(code, EXIT_UNCHANGED)
        fake_stdout.write.assert_not_called()

    def test_empty_prompt_is_refused(self) -> None:
        with self.assertRaises(SelfImproveError):
            scan(self.state_dir, self.notes_dir, "   ")

    def test_scan_records_pending_in_state(self) -> None:
        self.write_note("a.md", "one")
        scan(self.state_dir, self.notes_dir, "look through")
        data = json.loads((self.state_dir / "self_improve.json").read_text())
        self.assertEqual(
            data["pending"], {"a.md": hashlib.sha256(b"one").hexdigest()}
        )
        self.assertEqual(data["committed"], {})


class StateFileTests(TempDirTestCase):
    def test_corrupt_state_raises(self) -> None:
        self.state_dir.mkdir(parents=True)
        (self.state_dir / "self_improve.json").write_text("{not json")
        with self.assertRaises(SelfImproveError):
            changed_notes(self.state_dir, self.notes_dir)

    def test_wrong_shape_state_raises(self) -> None:
        self.state_dir.mkdir(parents=True)
        (self.state_dir / "self_improve.json").write_text('{"committed": []}')
        with self.assertRaises(SelfImproveError):
            changed_notes(self.state_dir, self.notes_dir)

    def test_state_is_written_atomically_without_leftover_temp_files(
        self,
    ) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        leftovers = [
            path.name
            for path in self.state_dir.iterdir()
            if path.name not in ("self_improve.json", "self_improve.lock")
        ]
        self.assertEqual(leftovers, [])

    def test_lock_file_is_created_in_state_dir(self) -> None:
        self.write_note("a.md", "one")
        changed_notes(self.state_dir, self.notes_dir)
        self.assertTrue((self.state_dir / "self_improve.lock").exists())

    def test_concurrent_scans_do_not_lose_writes(self) -> None:
        # Two threads scan the same notes directory; the state file must
        # remain valid and hold the same pending set.
        for name in ("a.md", "b.md"):
            self.write_note(name, name)
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                changed_notes(self.state_dir, self.notes_dir)
            except BaseException as exc:  # pragma: no cover - test only
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        data = json.loads((self.state_dir / "self_improve.json").read_text())
        self.assertEqual(
            data["pending"],
            {
                "a.md": hashlib.sha256(b"a.md").hexdigest(),
                "b.md": hashlib.sha256(b"b.md").hexdigest(),
            },
        )


class CliTests(TempDirTestCase):
    def run_cli(self, *args: str) -> int:
        return main(["--state-dir", str(self.state_dir),
                     "--notes-dir", str(self.notes_dir), *args])

    def test_scan_commit_flow_through_main(self) -> None:
        self.write_note("a.md", "one")
        with mock.patch("sys.stdout"):
            self.assertEqual(self.run_cli("look through"), EXIT_OK)
        self.assertEqual(self.run_cli("commit"), EXIT_OK)
        with mock.patch("sys.stdout") as fake_stdout:
            self.assertEqual(self.run_cli("calm"), EXIT_UNCHANGED)
        fake_stdout.write.assert_not_called()
        self.assertEqual(self.run_cli("commit"), EXIT_COMMIT_MISSING)

    def test_missing_positional_exits_two_via_main(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            main(["--state-dir", str(self.state_dir),
                  "--notes-dir", str(self.notes_dir)])
        self.assertEqual(ctx.exception.code, 2)

    def test_missing_notes_dir_exits_two_via_main(self) -> None:
        missing = self.notes_dir / "nope"
        with mock.patch("sys.stderr"):
            self.assertEqual(
                main(["--state-dir", str(self.state_dir),
                      "--notes-dir", str(missing), "endless"]),
                EXIT_INVALID,
            )

    def test_module_cli_end_to_end(self) -> None:
        env = dict(os.environ, PYTHONPATH=str(SRC))
        self.write_note("a.md", "one")
        first = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.self_improve",
                "--state-dir",
                str(self.state_dir),
                "--notes-dir",
                str(self.notes_dir),
                "look through",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(first.returncode, EXIT_OK)
        out = first.stdout.decode("utf-8")
        self.assertIn("a.md", out)
        self.assertIn("repeated work", out)
        self.assertIn("skill", out)

        committed = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.self_improve",
                "--state-dir",
                str(self.state_dir),
                "--notes-dir",
                str(self.notes_dir),
                "commit",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(committed.returncode, EXIT_OK)

        # Nothing changed since the commit: exit 3, no output.
        second = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.self_improve",
                "--state-dir",
                str(self.state_dir),
                "--notes-dir",
                str(self.notes_dir),
                "calm",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(second.returncode, EXIT_UNCHANGED)
        self.assertEqual(second.stdout, b"")

        missing = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.self_improve",
                "--state-dir",
                str(self.state_dir),
                "--notes-dir",
                str(self.notes_dir),
                "commit",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(missing.returncode, EXIT_COMMIT_MISSING)

        # A note changed after the commit is picked up next time.
        (self.notes_dir / "a.md").write_text("two", encoding="utf-8")
        third = subprocess.run(
            [
                sys.executable,
                "-m",
                "mundsen_agent.self_improve",
                "--state-dir",
                str(self.state_dir),
                "--notes-dir",
                str(self.notes_dir),
                "igjen",
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(third.returncode, EXIT_OK)
        self.assertIn("a.md", third.stdout.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()