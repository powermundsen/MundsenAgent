"""Tests for mundsen_agent.memory_age."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from mundsen_agent.memory_age import (
    EXIT_FOUND,
    EXIT_INVALID,
    EXIT_OK,
    Finding,
    MemoryAgeError,
    _find_date_in_line,
    _has_keyword,
    _parse_date,
    format_findings,
    main,
    scan_notes,
)


class DateParsingTests(unittest.TestCase):
    def test_parse_valid_dates(self) -> None:
        self.assertEqual(_parse_date("2024-01-15"), date(2024, 1, 15))
        self.assertEqual(_parse_date("2023-12-31"), date(2023, 12, 31))
        self.assertEqual(_parse_date("2024-02-29"), date(2024, 2, 29))

    def test_parse_invalid_dates(self) -> None:
        self.assertIsNone(_parse_date("2024-13-01"))
        self.assertIsNone(_parse_date("2024-02-30"))
        self.assertIsNone(_parse_date("not-a-date"))
        self.assertIsNone(_parse_date(""))
        self.assertIsNone(_parse_date("24-01-15"))

    def test_find_date_in_line(self) -> None:
        self.assertEqual(
            _find_date_in_line("Something gjenstår since 2024-01-15"),
            date(2024, 1, 15),
        )
        self.assertEqual(
            _find_date_in_line("2023-12-31 venter på an answer"),
            date(2023, 12, 31),
        )
        self.assertIsNone(_find_date_in_line("No date here"))
        self.assertIsNone(_find_date_in_line("Invalid date 2024-13-45"))

    def test_find_first_valid_date(self) -> None:
        # First invalid, second valid.
        self.assertEqual(
            _find_date_in_line("2024-13-45 and then 2024-01-15"),
            date(2024, 1, 15),
        )


class KeywordDetectionTests(unittest.TestCase):
    def test_has_keyword_norwegian(self) -> None:
        self.assertTrue(_has_keyword("Dette gjenstår"))
        self.assertTrue(_has_keyword("Jeg venter på svar"))
        self.assertTrue(_has_keyword("Midlertidig løsning"))

    def test_has_keyword_case_insensitive(self) -> None:
        self.assertTrue(_has_keyword("GJENSTÅR ennå"))
        self.assertTrue(_has_keyword("Venter På Svar"))
        self.assertTrue(_has_keyword("MIDlertidig LØSNING"))

    def test_no_keyword(self) -> None:
        self.assertFalse(_has_keyword("Finished task"))
        self.assertFalse(_has_keyword("Alt er ordnet"))
        self.assertFalse(_has_keyword(""))


class ScanNotesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.notes_dir = Path(self._tmp.name)

    def _write_note(self, name: str, content: str) -> Path:
        path = self.notes_dir / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_empty_directory(self) -> None:
        findings = scan_notes(self.notes_dir)
        self.assertEqual(findings, [])

    def test_no_keyword_lines(self) -> None:
        self._write_note("a.md", "Finished task\nAll sorted\n")
        findings = scan_notes(self.notes_dir)
        self.assertEqual(findings, [])

    def test_stale_line_detected(self) -> None:
        self._write_note(
            "a.md",
            "2020-01-01 waiting for something here\n",
        )
        findings = scan_notes(self.notes_dir, today=date(2024, 1, 15), days=30)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].reason, "stale")
        self.assertEqual(findings[0].path, "a.md")
        self.assertEqual(findings[0].line_number, 1)

    def test_recent_line_not_flagged(self) -> None:
        self._write_note(
            "a.md",
            "2024-01-10 waiting for something here\n",
        )
        findings = scan_notes(self.notes_dir, today=date(2024, 1, 15), days=30)
        self.assertEqual(findings, [])

    def test_boundary_line_not_flagged(self) -> None:
        # Exactly at cutoff (today - days) should not be flagged.
        self._write_note(
            "a.md",
            "2023-12-16 waiting for something here\n",
        )
        findings = scan_notes(self.notes_dir, today=date(2024, 1, 15), days=30)
        self.assertEqual(findings, [])

    def test_undated_line_detected(self) -> None:
        self._write_note(
            "a.md",
            "waiting for something without a date\n",
        )
        findings = scan_notes(self.notes_dir)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].reason, "undated")

    def test_invalid_date_treated_as_undated(self) -> None:
        self._write_note(
            "a.md",
            "2024-13-45 waiting for something here\n",
        )
        findings = scan_notes(self.notes_dir)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].reason, "undated")

    def test_multiple_keywords(self) -> None:
        content = (
            "2020-01-01 waiting for A\n"
            "2020-01-02 waiting for B\n"
            "2020-01-03 midlertidig C\n"
            "No keyword here\n"
        )
        self._write_note("a.md", content)
        findings = scan_notes(self.notes_dir, today=date(2024, 1, 15), days=30)
        self.assertEqual(len(findings), 3)

    def test_multiple_files(self) -> None:
        self._write_note("a.md", "2020-01-01 waiting for A\n")
        self._write_note("b.md", "2020-01-02 waiting for B\n")
        findings = scan_notes(self.notes_dir, today=date(2024, 1, 15), days=30)
        self.assertEqual(len(findings), 2)
        self.assertEqual(findings[0].path, "a.md")
        self.assertEqual(findings[1].path, "b.md")

    def test_non_markdown_files_ignored(self) -> None:
        (self.notes_dir / "a.txt").write_text("waiting for", encoding="utf-8")
        findings = scan_notes(self.notes_dir)
        self.assertEqual(findings, [])

    def test_symlinks_ignored(self) -> None:
        real = self._write_note("real.md", "2020-01-01 waiting for\n")
        link = self.notes_dir / "link.md"
        link.symlink_to(real)
        findings = scan_notes(self.notes_dir, today=date(2024, 1, 15), days=30)
        # Only the real file, not the symlink.
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].path, "real.md")

    def test_invalid_directory(self) -> None:
        with self.assertRaises(MemoryAgeError):
            scan_notes(self.notes_dir / "nonexistent")


class FormatFindingsTests(unittest.TestCase):
    def test_format_stale(self) -> None:
        findings = [
            Finding("a.md", 1, "waiting for something", "stale"),
            Finding("b.md", 5, "waiting for an answer", "stale"),
        ]
        output = format_findings(findings)
        self.assertIn("a.md:1: waiting for something", output)
        self.assertIn("b.md:5: waiting for an answer", output)

    def test_format_undated(self) -> None:
        findings = [
            Finding("a.md", 3, "for now a workaround", "undated"),
        ]
        output = format_findings(findings)
        self.assertIn("a.md:3: for now a workaround UNDATED", output)

    def test_format_empty(self) -> None:
        self.assertEqual(format_findings([]), "")


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.notes_dir = Path(self._tmp.name)

    def _write_note(self, name: str, content: str) -> Path:
        path = self.notes_dir / name
        path.write_text(content, encoding="utf-8")
        return path

    def _run_main(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_exit_ok_no_findings(self) -> None:
        self._write_note("a.md", "Finished task\n")
        code, out, _ = self._run_main(["--notes-dir", str(self.notes_dir)])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(out, "")

    def test_exit_found_with_findings(self) -> None:
        self._write_note("a.md", "2020-01-01 waiting for something here\n")
        code, out, _ = self._run_main(
            [
                "--notes-dir",
                str(self.notes_dir),
                "--today",
                "2024-01-15",
                "--days",
                "30",
            ]
        )
        self.assertEqual(code, EXIT_FOUND)
        self.assertEqual(out.strip(), "a.md:1: 2020-01-01 waiting for something here")

    def test_exit_found_marks_undated(self) -> None:
        self._write_note("a.md", "waiting for something without a date\n")
        code, out, _ = self._run_main(["--notes-dir", str(self.notes_dir)])
        self.assertEqual(code, EXIT_FOUND)
        self.assertEqual(out.strip(), "a.md:1: waiting for something without a date UNDATED")

    def test_subdirectory_files_scanned(self) -> None:
        sub = self.notes_dir / "memory"
        sub.mkdir()
        (sub / "open.md").write_text(
            "2020-01-01 waiting for an answer\n", encoding="utf-8"
        )
        code, out, _ = self._run_main(
            ["--notes-dir", str(self.notes_dir), "--today", "2024-01-15"]
        )
        self.assertEqual(code, EXIT_FOUND)
        self.assertIn("memory/open.md:1:", out)

    def test_invalid_today_date(self) -> None:
        code, _, err = self._run_main(
            [
                "--notes-dir",
                str(self.notes_dir),
                "--today",
                "not-a-date",
            ]
        )
        self.assertEqual(code, EXIT_INVALID)
        self.assertIn("invalid date", err)

    def test_negative_days(self) -> None:
        code, _, err = self._run_main(
            [
                "--notes-dir",
                str(self.notes_dir),
                "--days",
                "-1",
            ]
        )
        self.assertEqual(code, EXIT_INVALID)
        self.assertIn("--days", err)

    def test_nonexistent_directory(self) -> None:
        code, _, _ = self._run_main(
            ["--notes-dir", str(self.notes_dir / "nonexistent")]
        )
        self.assertEqual(code, EXIT_INVALID)

    def test_state_file_written(self) -> None:
        self._write_note("a.md", "Finished\n")
        self._run_main(["--notes-dir", str(self.notes_dir)])
        state_path = self.notes_dir / "memory_age.json"
        self.assertTrue(state_path.exists())
        data = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertIn("last_run", data)
        self.assertIn("last_findings_count", data)

    def test_state_records_findings_count(self) -> None:
        self._write_note("a.md", "2020-01-01 waiting for\n")
        self._run_main(
            ["--notes-dir", str(self.notes_dir), "--today", "2024-01-15"]
        )
        data = json.loads(
            (self.notes_dir / "memory_age.json").read_text(encoding="utf-8")
        )
        self.assertEqual(data["last_findings_count"], 1)
        self.assertEqual(data["last_run"], "2024-01-15")

    def test_lock_file_created(self) -> None:
        self._write_note("a.md", "Finished\n")
        self._run_main(["--notes-dir", str(self.notes_dir)])
        lock_path = self.notes_dir / "memory_age.lock"
        self.assertTrue(lock_path.exists())


if __name__ == "__main__":
    unittest.main()
