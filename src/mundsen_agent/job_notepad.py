"""Per-job key/value notepad stored as JSON in a caller-provided directory.

``set`` writes one key, ``get`` reads one key (exit 1 when unknown),
``delete`` removes one key (exit 1 when unknown), and ``show`` prints every
key sorted as ``KEY: VALUE``. Each value is capped at
:data:`MAX_VALUE_BYTES` bytes and each job at :data:`MAX_JOB_BYTES` bytes
(UTF-8, counting keys and values); exceeding a cap exits 2 and changes
nothing.

State lives in one JSON file per job inside the ``--state-dir`` directory
and is written atomically with a temporary file and :func:`os.replace`.
Read-modify-write cycles are serialised with an exclusive
:func:`fcntl.flock` lock on a dedicated ``notepad.lock`` file in the state
directory, so concurrent writers of the same job never lose updates.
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
from pathlib import Path
from typing import Any, Iterator

JOB_PATTERN = re.compile(r"^[a-z0-9_-]+$")

MAX_VALUE_BYTES = 16384
MAX_JOB_BYTES = 65536

EXIT_OK = 0
EXIT_KEY_MISSING = 1
EXIT_LIMIT_EXCEEDED = 2

STATE_SUFFIX = ".json"
LOCK_FILENAME = "notepad.lock"


class JobNotepadError(RuntimeError):
    """Raised when a job name, key, or the stored state is invalid."""


class LimitExceededError(JobNotepadError):
    """Raised when a value or job would exceed its byte budget."""


def validate_job(job: str) -> str:
    """Return *job* when it matches ``[a-z0-9_-]+``, else raise."""

    if not JOB_PATTERN.fullmatch(job):
        raise JobNotepadError(
            "job must match [a-z0-9_-]+ (lowercase letters, digits, "
            "underscore, hyphen)"
        )
    return job


def validate_key(key: str) -> str:
    """Return *key* when it is a usable, non-empty key, else raise."""

    if not key:
        raise JobNotepadError("key must not be empty")
    if "\n" in key or "\r" in key:
        raise JobNotepadError("key must not contain line breaks")
    return key


def _utf8_size(text: str) -> int:
    return len(text.encode("utf-8"))


def _job_path(state_dir: str | Path, job: str) -> Path:
    return Path(state_dir) / f"{job}{STATE_SUFFIX}"


@contextmanager
def _locked(state_dir: str | Path) -> Iterator[None]:
    """Serialise read-modify-write cycles with an exclusive flock.

    The lock lives on a dedicated ``notepad.lock`` file in the state
    directory so it survives the atomic ``os.replace`` of the note files.
    """

    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / LOCK_FILENAME
    with open(lock_path, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_notes(state_dir: str | Path, job: str) -> dict[str, str]:
    path = _job_path(state_dir, job)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise JobNotepadError(f"note file is corrupt: {path}") from exc
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        raise JobNotepadError(f"note file has an unexpected shape: {path}")
    return data


def _write_notes(state_dir: str | Path, job: str, notes: dict[str, str]) -> None:
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = _job_path(directory, job)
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
            json.dump(notes, handle, indent=2, sort_keys=True)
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


def _check_job_total(notes: dict[str, str]) -> None:
    total = sum(_utf8_size(k) + _utf8_size(v) for k, v in notes.items())
    if total > MAX_JOB_BYTES:
        raise LimitExceededError(
            f"job total exceeds {MAX_JOB_BYTES} bytes ({total} bytes)"
        )


def set_value(state_dir: str | Path, job: str, key: str, value: str) -> None:
    """Store *value* under *key* for *job*, or raise without changing state."""

    validate_job(job)
    validate_key(key)
    if _utf8_size(value) > MAX_VALUE_BYTES:
        raise LimitExceededError(
            f"value exceeds {MAX_VALUE_BYTES} bytes "
            f"({_utf8_size(value)} bytes)"
        )
    with _locked(state_dir):
        notes = _read_notes(state_dir, job)
        notes[key] = value
        _check_job_total(notes)
        _write_notes(state_dir, job, notes)


def get_value(state_dir: str | Path, job: str, key: str) -> str:
    """Return the value stored under *key*, or raise :class:`KeyError`."""

    validate_job(job)
    validate_key(key)
    with _locked(state_dir):
        notes = _read_notes(state_dir, job)
    try:
        return notes[key]
    except KeyError:
        raise KeyError(key) from None


def delete_value(state_dir: str | Path, job: str, key: str) -> None:
    """Remove *key* from *job*, or raise :class:`KeyError`."""

    validate_job(job)
    validate_key(key)
    with _locked(state_dir):
        notes = _read_notes(state_dir, job)
        if key not in notes:
            raise KeyError(key)
        del notes[key]
        _write_notes(state_dir, job, notes)


def show_notes(state_dir: str | Path, job: str) -> list[tuple[str, str]]:
    """Return all ``(key, value)`` pairs for *job*, sorted by key."""

    validate_job(job)
    with _locked(state_dir):
        notes = _read_notes(state_dir, job)
    return sorted(notes.items())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mundsen_agent.job_notepad",
        description=(
            "Store key/value notes per job with a per-value and per-job "
            "byte budget."
        ),
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        metavar="D",
        help="directory for the per-job JSON note files",
    )
    parser.add_argument("job", help="name matching [a-z0-9_-]+")
    subparsers = parser.add_subparsers(dest="action", required=True)

    set_parser = subparsers.add_parser("set", help="store a value for a key")
    set_parser.add_argument("key")
    set_parser.add_argument("value")

    get_parser = subparsers.add_parser("get", help="print the value for a key")
    get_parser.add_argument("key")

    delete_parser = subparsers.add_parser(
        "delete", help="remove a key and its value"
    )
    delete_parser.add_argument("key")

    subparsers.add_parser("show", help="print all keys sorted as KEY: VALUE")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        validate_job(args.job)
        if args.action == "set":
            try:
                set_value(args.state_dir, args.job, args.key, args.value)
            except LimitExceededError as exc:
                print(f"job_notepad: {exc}", file=sys.stderr)
                return EXIT_LIMIT_EXCEEDED
            return EXIT_OK
        if args.action == "get":
            try:
                print(get_value(args.state_dir, args.job, args.key))
            except KeyError:
                print(f"job_notepad: unknown key: {args.key}", file=sys.stderr)
                return EXIT_KEY_MISSING
            return EXIT_OK
        if args.action == "delete":
            try:
                delete_value(args.state_dir, args.job, args.key)
            except KeyError:
                print(f"job_notepad: unknown key: {args.key}", file=sys.stderr)
                return EXIT_KEY_MISSING
            return EXIT_OK
        # show
        for key, value in show_notes(args.state_dir, args.job):
            print(f"{key}: {value}")
        return EXIT_OK
    except JobNotepadError as exc:
        print(f"job_notepad: {exc}", file=sys.stderr)
        return EXIT_LIMIT_EXCEEDED


if __name__ == "__main__":
    raise SystemExit(main())