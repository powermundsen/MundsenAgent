"""Change detection gate: hash command output, review, and commit.

``check`` runs a command, hashes its stdout with sha256, and compares the
hash with the last committed hash for a name. A different hash is recorded
as pending and the process exits 0; an unchanged hash exits 3 and clears
any pending hash; a failing command exits 2 without touching state.
``commit`` makes the pending hash the new committed hash and exits 1 when
there is nothing pending.

State lives in ``monitor.json`` inside the ``--state-dir`` directory and is
written atomically with a temporary file and :func:`os.replace`. Read-
modify-write cycles are serialised with an exclusive :func:`fcntl.flock`
lock on a dedicated ``monitor.lock`` file in the state directory. The lock
is never held while the monitored command runs.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

NAME_PATTERN = re.compile(r"^[a-z0-9_-]+$")

EXIT_CHANGED = 0
EXIT_COMMIT_MISSING = 1
EXIT_COMMAND_FAILED = 2
EXIT_UNCHANGED = 3

STATE_FILENAME = "monitor.json"
LOCK_FILENAME = "monitor.lock"


class MonitorGateError(RuntimeError):
    """Raised when a name or the state directory is invalid."""


def validate_name(name: str) -> str:
    """Return *name* when it matches ``[a-z0-9_-]+``, else raise."""

    if not NAME_PATTERN.fullmatch(name):
        raise MonitorGateError(
            "name must match [a-z0-9_-]+ (lowercase letters, digits, "
            "underscore, hyphen)"
        )
    return name


def _state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / STATE_FILENAME


@contextmanager
def _locked(state_dir: str | Path) -> Iterator[None]:
    """Serialise read-modify-write cycles with an exclusive flock.

    The lock lives on a dedicated ``monitor.lock`` file in the state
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


def _read_state(state_dir: str | Path) -> dict[str, Any]:
    path = _state_path(state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"names": {}}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MonitorGateError(f"state file is corrupt: {path}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("names"), dict):
        raise MonitorGateError(f"state file has an unexpected shape: {path}")
    return data


def _write_state(state_dir: str | Path, data: dict[str, Any]) -> None:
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


def _entry(data: dict[str, Any], name: str) -> dict[str, str | None]:
    entry = data["names"].get(name)
    if entry is None:
        entry = {"current": None, "pending": None}
        data["names"][name] = entry
    return entry


def run_command(command: list[str]) -> subprocess.CompletedProcess[bytes]:
    """Run *command* without a shell and capture stdout and stderr."""

    return subprocess.run(
        command,
        capture_output=True,
        check=False, timeout=60,
    )


def output_hash(stdout: bytes) -> str:
    return hashlib.sha256(stdout).hexdigest()


def check(state_dir: str | Path, name: str, command: list[str]) -> int:
    """Hash command output and record it as pending when it changed.

    Returns :data:`EXIT_CHANGED` when the hash differs from the committed
    one, :data:`EXIT_UNCHANGED` when it matches (which also clears any
    pending hash), or :data:`EXIT_COMMAND_FAILED` when the command itself
    failed. A failed command never changes state.
    """

    validate_name(name)
    if not command:
        raise MonitorGateError("no command given after --")
    try:
        result = run_command(command)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"monitor_gate: command failed: {exc}", file=sys.stderr)
        return EXIT_COMMAND_FAILED
    if result.returncode != 0:
        if result.stderr:
            sys.stderr.write(result.stderr.decode("utf-8", "replace"))
        return EXIT_COMMAND_FAILED
    digest = output_hash(result.stdout)
    with _locked(state_dir):
        data = _read_state(state_dir)
        entry = _entry(data, name)
        if entry["current"] == digest:
            if entry["pending"] is not None:
                entry["pending"] = None
                _write_state(state_dir, data)
            return EXIT_UNCHANGED
        entry["pending"] = digest
        _write_state(state_dir, data)
    return EXIT_CHANGED


def commit(state_dir: str | Path, name: str) -> int:
    """Make the pending hash the committed one.

    Returns :data:`EXIT_COMMIT_MISSING` when there is no pending hash.
    """

    validate_name(name)
    with _locked(state_dir):
        data = _read_state(state_dir)
        entry = data["names"].get(name)
        pending = entry["pending"] if entry else None
        if not pending:
            return EXIT_COMMIT_MISSING
        entry["current"] = pending
        entry["pending"] = None
        _write_state(state_dir, data)
    return EXIT_CHANGED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mundsen_agent.monitor_gate",
        description=(
            "Track sha256 hashes of command output and gate changes "
            "behind an explicit commit."
        ),
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        metavar="D",
        help="directory for the monitor.json state file",
    )
    subparsers = parser.add_subparsers(dest="action", required=True)

    check_parser = subparsers.add_parser(
        "check",
        help="run a command and record a changed hash as pending",
    )
    check_parser.add_argument("name", help="name matching [a-z0-9_-]+")
    check_parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="command to run, after --",
    )

    commit_parser = subparsers.add_parser(
        "commit",
        help="make the pending hash the committed one",
    )
    commit_parser.add_argument("name", help="name matching [a-z0-9_-]+")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.action == "check":
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            try:
                return check(args.state_dir, args.name, command)
            except MonitorGateError as exc:
                parser.error(str(exc))
        return commit(args.state_dir, args.name)
    except MonitorGateError as exc:
        print(f"monitor_gate: {exc}", file=sys.stderr)
        return EXIT_COMMAND_FAILED


if __name__ == "__main__":
    raise SystemExit(main())