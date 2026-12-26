"""Suggestions that can be accepted or permanently rejected.

Each suggestion is stored as one JSON record inside a single
``suggestions.json`` file in the caller-provided ``--state-dir`` directory.
The file is written atomically with a temporary file and :func:`os.replace`.
Read-modify-write cycles are serialised with an exclusive
:func:`fcntl.flock` lock on a dedicated ``suggestions.lock`` file in the
state directory.

Statuses:

``new``
    A new suggestion that has not been decided yet.
``accepted``
    Accepted. Adding on top of an accepted suggestion changes nothing and
    exits 0; the record keeps its accepted status.
``rejected``
    Rejected. A rejected suggestion is final: ``add`` on the same key
    changes nothing and exits :data:`EXIT_REJECTED`, and it can never be
    accepted again.

Exit codes returned by :func:`main`:

``0``
    Success, or ``status`` of a ``new``/``accepted``/unknown suggestion.
    ``add`` on an accepted key also exits 0 without changing anything.
``1``
    ``accept`` or ``reject`` for an unknown key.
``2``
    Invalid key or text, or corrupt state.
``10``
    ``status`` of a rejected suggestion, ``add`` on a rejected key, or
    ``accept`` on a rejected key.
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

MAX_TEXT_BYTES = 4096

STATE_FILENAME = "suggestions.json"
LOCK_FILENAME = "suggestions.lock"

STATUS_NEW = "new"
STATUS_ACCEPTED = "accepted"
STATUS_REJECTED = "rejected"

VALID_STATUSES = frozenset({STATUS_NEW, STATUS_ACCEPTED, STATUS_REJECTED})

EXIT_OK = 0
EXIT_UNKNOWN_KEY = 1
EXIT_INVALID = 2
EXIT_REJECTED = 10


class SuggestionError(RuntimeError):
    """Raised when a key, text, or the stored state is invalid."""


def validate_key(key: str) -> str:
    """Return *key* when it is usable, else raise :class:`SuggestionError`."""

    if not KEY_PATTERN.fullmatch(key):
        raise SuggestionError(
            "key must start with a letter or digit and then contain only "
            "letters, digits, underscore, dot, or hyphen"
        )
    return key


def validate_text(text: str) -> str:
    """Return *text* when non-empty and within the byte budget."""

    if not text.strip():
        raise SuggestionError("text must not be empty")
    size = len(text.encode("utf-8"))
    if size > MAX_TEXT_BYTES:
        raise SuggestionError(
            f"text exceeds {MAX_TEXT_BYTES} bytes ({size} bytes)"
        )
    return text


def _state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / STATE_FILENAME


@contextmanager
def _locked(state_dir: str | Path) -> Iterator[None]:
    """Serialise read-modify-write cycles with an exclusive flock.

    The lock lives on a dedicated ``suggestions.lock`` file in the state
    directory so it survives the atomic ``os.replace`` of the state file.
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


def _now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _read_state(state_dir: str | Path) -> dict[str, dict[str, str]]:
    path = _state_path(state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SuggestionError(f"state file is corrupt: {path}") from exc
    if not isinstance(data, dict):
        raise SuggestionError(f"state file has an unexpected shape: {path}")
    for key, record in data.items():
        if not isinstance(key, str) or not isinstance(record, dict):
            raise SuggestionError(f"state file has an unexpected shape: {path}")
        if record.get("status") not in VALID_STATUSES:
            raise SuggestionError(f"state file has an invalid status: {path}")
        if not isinstance(record.get("text"), str):
            raise SuggestionError(f"state file has an invalid text: {path}")
    return data


def _write_state(state_dir: str | Path, data: dict[str, dict[str, str]]) -> None:
    directory = Path(state_dir)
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


def add_suggestion(state_dir: str | Path, key: str, text: str) -> str:
    """Store a new suggestion under *key*.

    Returns the resulting status. Adding on top of an accepted suggestion
    changes nothing and returns :data:`STATUS_ACCEPTED` with exit-0
    semantics. Adding on top of a rejected suggestion changes nothing and
    :data:`EXIT_REJECTED` semantics apply (the caller checks the status).
    """

    validate_key(key)
    validate_text(text)
    with _locked(state_dir):
        data = _read_state(state_dir)
        existing = data.get(key)
        now = _now()
        if existing is not None and existing["status"] in (
            STATUS_ACCEPTED,
            STATUS_REJECTED,
        ):
            # Accepted and rejected suggestions are decided; leave the
            # record untouched.
            return existing["status"]
        data[key] = {
            "text": text,
            "status": STATUS_NEW,
            "created": existing["created"] if existing else now,
            "updated": now,
        }
        _write_state(state_dir, data)
    return STATUS_NEW


def accept_suggestion(state_dir: str | Path, key: str) -> str:
    """Mark *key* as accepted, or raise :class:`KeyError` when unknown.

    A rejected suggestion is final: accepting it changes nothing and
    returns :data:`STATUS_REJECTED` so the caller can apply the
    :data:`EXIT_REJECTED` semantics.
    """

    validate_key(key)
    with _locked(state_dir):
        data = _read_state(state_dir)
        record = data.get(key)
        if record is None:
            raise KeyError(key)
        if record["status"] == STATUS_REJECTED:
            # A rejected suggestion is final; leave the record untouched.
            return STATUS_REJECTED
        record["status"] = STATUS_ACCEPTED
        record["updated"] = _now()
        _write_state(state_dir, data)
    return STATUS_ACCEPTED


def reject_suggestion(state_dir: str | Path, key: str) -> str:
    """Permanently reject *key*, or raise :class:`KeyError` when unknown."""

    validate_key(key)
    with _locked(state_dir):
        data = _read_state(state_dir)
        record = data.get(key)
        if record is None:
            raise KeyError(key)
        record["status"] = STATUS_REJECTED
        record["updated"] = _now()
        _write_state(state_dir, data)
    return STATUS_REJECTED


def status_of(state_dir: str | Path, key: str) -> str:
    """Return the status for *key*, or ``"unknown"`` when unknown."""

    validate_key(key)
    data = _read_state(state_dir)
    record = data.get(key)
    return record["status"] if record else "unknown"


def list_suggestions(state_dir: str | Path) -> list[tuple[str, str]]:
    """Return all ``(key, status)`` pairs sorted by key."""

    data = _read_state(state_dir)
    return sorted((key, record["status"]) for key, record in data.items())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mundsen_agent.suggestions",
        description=(
            "Track suggestions with a permanent reject: a rejected key can "
            "never be added or accepted again."
        ),
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        metavar="D",
        help="directory holding the suggestions.json state file",
    )
    subparsers = parser.add_subparsers(dest="action", required=True)

    add_parser = subparsers.add_parser("add", help="add a new suggestion")
    add_parser.add_argument("key")
    add_parser.add_argument("text")

    accept_parser = subparsers.add_parser(
        "accept", help="mark a suggestion as accepted"
    )
    accept_parser.add_argument("key")

    reject_parser = subparsers.add_parser(
        "reject", help="permanently reject a suggestion"
    )
    reject_parser.add_argument("key")

    status_parser = subparsers.add_parser(
        "status", help="print the status of a key"
    )
    status_parser.add_argument("key")

    subparsers.add_parser("list", help="list all keys and their statuses")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.action == "add":
            status = add_suggestion(args.state_dir, args.key, args.text)
            if status == STATUS_REJECTED:
                print(
                    f"suggestions: {args.key} was rejected before and "
                    "cannot be added again",
                    file=sys.stderr,
                )
                return EXIT_REJECTED
            # A new suggestion and an add on an accepted one both exit 0;
            # the accepted case changed nothing.
            return EXIT_OK
        if args.action == "accept":
            try:
                status = accept_suggestion(args.state_dir, args.key)
            except KeyError:
                print(
                    f"suggestions: unknown key: {args.key}", file=sys.stderr
                )
                return EXIT_UNKNOWN_KEY
            if status == STATUS_REJECTED:
                print(
                    f"suggestions: {args.key} was rejected before and "
                    "cannot be accepted again",
                    file=sys.stderr,
                )
                return EXIT_REJECTED
            return EXIT_OK
        if args.action == "reject":
            try:
                reject_suggestion(args.state_dir, args.key)
            except KeyError:
                print(
                    f"suggestions: unknown key: {args.key}", file=sys.stderr
                )
                return EXIT_UNKNOWN_KEY
            return EXIT_OK
        if args.action == "status":
            status = status_of(args.state_dir, args.key)
            print(status)
            return EXIT_REJECTED if status == STATUS_REJECTED else EXIT_OK
        # list
        for key, status in list_suggestions(args.state_dir):
            print(f"{key}: {status}")
        return EXIT_OK
    except SuggestionError as exc:
        print(f"suggestions: {exc}", file=sys.stderr)
        return EXIT_INVALID


if __name__ == "__main__":
    raise SystemExit(main())
