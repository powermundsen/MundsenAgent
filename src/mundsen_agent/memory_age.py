"""Age-check note lines for open items with missing or stale dates.

Scans every ``*.md`` file in a caller-provided notes directory and lists
lines that contain any of the open-item keywords (``gjenstår``, ``venter på``,
``midlertidig``, case-insensitive) where the date in the line is older than
the cutoff (``today - days``) or the line has no valid date (marked UDATERT).

Output format: ``fil:linje: tekst`` per finding.

Exit codes:
    0   No findings.
    3   One or more findings.
    2   Invalid arguments or I/O error.

State (last run timestamp) lives in ``memory_age.json`` inside the notes
directory and is written atomically with a temporary file and
:func:`os.replace`. Read-modify-write cycles are serialised with an
exclusive :func:`fcntl.flock` lock on a dedicated ``memory_age.lock`` file
in the notes directory.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterator

EXIT_OK = 0
EXIT_INVALID = 2
EXIT_FOUND = 3

STATE_FILENAME = "memory_age.json"
LOCK_FILENAME = "memory_age.lock"

DATE_PATTERN = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
KEYWORDS = ("gjenstår", "venter på", "midlertidig", "waiting for", "for now")

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MiB


class MemoryAgeError(RuntimeError):
    """Raised when the notes directory or state file is invalid."""


@dataclass(frozen=True, slots=True)
class Finding:
    """A single open-item line that is stale or undated."""

    path: str
    line_number: int
    text: str
    reason: str  # "stale" or "undated"


def _state_path(notes_dir: str | Path) -> Path:
    return Path(notes_dir) / STATE_FILENAME


@contextmanager
def _locked(notes_dir: str | Path) -> Iterator[None]:
    """Serialise read-modify-write cycles with an exclusive flock.

    The lock lives on a dedicated ``memory_age.lock`` file in the notes
    directory so it survives the atomic ``os.replace`` of the state file.
    """

    directory = Path(notes_dir)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / LOCK_FILENAME
    with open(lock_path, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_state(notes_dir: str | Path) -> dict[str, Any]:
    path = _state_path(notes_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"last_run": None}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MemoryAgeError(f"state file is corrupt: {path}") from exc
    if not isinstance(data, dict):
        raise MemoryAgeError(f"state file has an unexpected shape: {path}")
    return data


def _write_state(notes_dir: str | Path, data: dict[str, Any]) -> None:
    directory = Path(notes_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = _state_path(directory)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=directory,
        prefix=f"{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except FileNotFoundError:
            pass
        raise


def _parse_date(text: str) -> date | None:
    """Parse a YYYY-MM-DD string, returning None if invalid."""

    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _find_date_in_line(line: str) -> date | None:
    """Return the first valid date found in *line*, or None."""

    for match in DATE_PATTERN.finditer(line):
        parsed = _parse_date(match.group(1))
        if parsed is not None:
            return parsed
    return None


def _has_keyword(line: str) -> bool:
    """Return True if *line* contains any open-item keyword (case-insensitive)."""

    lower = line.lower()
    return any(keyword in lower for keyword in KEYWORDS)


def _scan_file(
    path: Path,
    cutoff: date,
    *,
    relative_to: Path | None = None,
) -> list[Finding]:
    """Scan a single file for stale or undated open items."""

    findings: list[Finding] = []
    display_path = str(path)
    if relative_to is not None:
        try:
            display_path = str(path.relative_to(relative_to))
        except ValueError:
            pass

    try:
        if path.stat().st_size > MAX_FILE_SIZE:
            return findings
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return findings

    for line_number, line in enumerate(text.splitlines(), start=1):
        if not _has_keyword(line):
            continue

        line_date = _find_date_in_line(line)
        if line_date is None:
            findings.append(
                Finding(
                    path=display_path,
                    line_number=line_number,
                    text=line.strip(),
                    reason="undated",
                )
            )
        elif line_date < cutoff:
            findings.append(
                Finding(
                    path=display_path,
                    line_number=line_number,
                    text=line.strip(),
                    reason="stale",
                )
            )

    return findings


def scan_notes(
    notes_dir: str | Path,
    *,
    today: date | None = None,
    days: int = 30,
) -> list[Finding]:
    """Scan all ``*.md`` files in *notes_dir* for stale or undated open items.

    Args:
        notes_dir: Directory containing ``*.md`` files to scan.
        today: Reference date for age calculation. Defaults to today.
        days: Age threshold in days. Lines older than ``today - days`` are
            considered stale.

    Returns:
        List of findings sorted by path then line number.
    """

    directory = Path(notes_dir)
    if not directory.is_dir():
        raise MemoryAgeError(f"not a directory: {notes_dir}")

    reference_date = today or date.today()
    cutoff = reference_date - timedelta(days=days)

    findings: list[Finding] = []
    for path in sorted(directory.rglob("*.md")):
        if path.is_file() and not path.is_symlink():
            findings.extend(_scan_file(path, cutoff, relative_to=directory))

    findings.sort(key=lambda f: (f.path, f.line_number))
    return findings


def format_findings(findings: list[Finding]) -> str:
    """Format findings as ``fil:linje: tekst`` lines."""

    lines = []
    for finding in findings:
        suffix = " UDATERT" if finding.reason == "undated" else ""
        lines.append(f"{finding.path}:{finding.line_number}: {finding.text}{suffix}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mundsen_agent.memory_age",
        description=(
            "Age-check note lines for open items with missing or stale dates."
        ),
    )
    parser.add_argument(
        "--notes-dir",
        required=True,
        metavar="N",
        help="directory containing *.md files to scan",
    )
    parser.add_argument(
        "--today",
        metavar="YYYY-MM-DD",
        help="reference date for age calculation (default: today)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        metavar="D",
        help="age threshold in days (default: 30)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        reference_date = None
        if args.today:
            reference_date = _parse_date(args.today)
            if reference_date is None:
                print(
                    f"memory_age: invalid date: {args.today}",
                    file=sys.stderr,
                )
                return EXIT_INVALID

        if args.days < 0:
            print(
                f"memory_age: --days must be non-negative, got {args.days}",
                file=sys.stderr,
            )
            return EXIT_INVALID

        try:
            findings = scan_notes(
                args.notes_dir,
                today=reference_date,
                days=args.days,
            )
        except MemoryAgeError as exc:
            print(f"memory_age: {exc}", file=sys.stderr)
            return EXIT_INVALID

        # Record the run in state under lock.
        with _locked(args.notes_dir):
            state = _read_state(args.notes_dir)
            state["last_run"] = (reference_date or date.today()).isoformat()
            state["last_findings_count"] = len(findings)
            _write_state(args.notes_dir, state)

        if findings:
            print(format_findings(findings))
            return EXIT_FOUND

        return EXIT_OK

    except OSError as exc:
        print(f"memory_age: I/O error: {exc}", file=sys.stderr)
        return EXIT_INVALID


if __name__ == "__main__":
    raise SystemExit(main())
