"""Recurring schedules managed as macOS launchd jobs.

``add NAVN --at HH:MM -- KOMMANDO...`` writes a launchd property list with
:mod:`plistlib` to ``A/local.mundsen.NAVN.plist``. The plist contains
``ProgramArguments``, a ``StartCalendarInterval`` for the requested time of
day, and log paths under ``D/logs``. The tool never calls ``launchctl``
itself; it prints the finished ``launchctl bootstrap gui/UID FIL`` command
so the user can run it.

``list`` prints every registered schedule. ``remove NAVN`` deletes the
schedule from the register and removes the plist file, and prints the
matching ``launchctl bootout`` command.

The register lives in ``D/schedules.json`` inside the state directory.
Read-modify-write cycles are serialised with an exclusive
:func:`fcntl.flock` lock on a dedicated ``schedules.lock`` file, and every
write (JSON register and plist files alike) goes through a temporary file
and :func:`os.replace` so readers never see partial content.

Names must match ``[a-z0-9_-]+`` and times must be ``HH:MM`` in 24-hour
form; anything else is rejected with exit code 2.

Exit codes returned by :func:`main`:

``0``
    Success.
``2``
    Invalid arguments, unknown schedule, or corrupt state.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import plistlib
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

NAME_PATTERN = re.compile(r"^[a-z0-9_-]+$")
TIME_PATTERN = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])$")

STATE_FILENAME = "schedules.json"
LOCK_FILENAME = "schedules.lock"
LOGS_DIRNAME = "logs"
PLIST_PREFIX = "local.mundsen."

EXIT_OK = 0
EXIT_INVALID = 2


class ScheduleError(RuntimeError):
    """Raised when a name, a time, or the stored state is invalid."""


def validate_name(name: str) -> str:
    """Return *name* when it is usable, else raise :class:`ScheduleError`."""

    if not NAME_PATTERN.fullmatch(name):
        raise ScheduleError(
            "name must contain only lowercase letters, digits, "
            "underscores, or hyphens"
        )
    return name


def validate_time(value: str) -> tuple[int, int]:
    """Return ``(hour, minute)`` for a ``HH:MM`` string, else raise."""

    match = TIME_PATTERN.fullmatch(value)
    if match is None:
        raise ScheduleError(f"invalid time: {value!r} (expected HH:MM)")
    return int(match.group(1)), int(match.group(2))


def _state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / STATE_FILENAME


def _logs_dir(state_dir: str | Path) -> Path:
    return Path(state_dir) / LOGS_DIRNAME


def plist_path(agents_dir: str | Path, name: str) -> Path:
    """Return the plist path for *name* inside *agents_dir*."""

    validate_name(name)
    return Path(agents_dir) / f"{PLIST_PREFIX}{name}.plist"


def bootstrap_command(agents_dir: str | Path, name: str) -> str:
    """Return the launchctl bootstrap command for *name*."""

    path = plist_path(agents_dir, name)
    return f"launchctl bootstrap gui/{os.getuid()} {path}"


def bootout_command(agents_dir: str | Path, name: str) -> str:
    """Return the launchctl bootout command for *name*."""

    path = plist_path(agents_dir, name)
    return f"launchctl bootout gui/{os.getuid()}/{PLIST_PREFIX}{name}"


@contextmanager
def _locked(state_dir: str | Path) -> Iterator[None]:
    """Serialise read-modify-write cycles with an exclusive flock.

    The lock lives on a dedicated ``schedules.lock`` file in the state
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
        return {"schedules": {}}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ScheduleError(f"state file is corrupt: {path}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("schedules"), dict):
        raise ScheduleError(f"state file has an unexpected shape: {path}")
    return data


def _write_atomic(path: Path, data: bytes) -> None:
    """Write *data* to *path* via a temporary file and ``os.replace``."""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _write_state(state_dir: str | Path, data: dict[str, Any]) -> None:
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    _write_atomic(_state_path(directory), json.dumps(data, indent=2, sort_keys=True).encode("utf-8") + b"\n")


def render_plist(
    name: str,
    command: list[str],
    hour: int,
    minute: int,
    state_dir: str | Path,
) -> bytes:
    """Return the launchd property list for a schedule as XML bytes."""

    validate_name(name)
    if not command:
        raise ScheduleError("no command given after --")
    logs = _logs_dir(state_dir) / f"{name}.log"
    payload = {
        "Label": f"{PLIST_PREFIX}{name}",
        "ProgramArguments": list(command),
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(logs),
        "StandardErrorPath": str(logs),
        "ProcessType": "Background",
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True)


def add_schedule(
    state_dir: str | Path,
    agents_dir: str | Path,
    name: str,
    time_of_day: str,
    command: list[str],
) -> str:
    """Register *name* and write its plist. Returns the bootstrap command.

    The whole read-modify-write cycle on the register and the plist write
    happen under the exclusive lock, so concurrent adds never lose updates.
    """

    validate_name(name)
    hour, minute = validate_time(time_of_day)
    if not command:
        raise ScheduleError("no command given after --")
    agents = Path(agents_dir)
    agents.mkdir(parents=True, exist_ok=True)
    with _locked(state_dir):
        data = _read_state(state_dir)
        if name in data["schedules"]:
            raise ScheduleError(f"schedule already exists: {name}")
        plist = render_plist(name, command, hour, minute, state_dir)
        target = plist_path(agents, name)
        _write_atomic(target, plist)
        data["schedules"][name] = {
            "name": name,
            "at": time_of_day,
            "command": list(command),
            "plist": str(target),
        }
        _write_state(state_dir, data)
    return bootstrap_command(agents, name)


def list_schedules(state_dir: str | Path) -> list[dict[str, Any]]:
    """Return every registered schedule, sorted by name."""

    with _locked(state_dir):
        data = _read_state(state_dir)
    return [data["schedules"][name] for name in sorted(data["schedules"])]


def remove_schedule(state_dir: str | Path, agents_dir: str | Path, name: str) -> str:
    """Delete *name* from the register and its plist. Returns bootout cmd."""

    validate_name(name)
    agents = Path(agents_dir)
    with _locked(state_dir):
        data = _read_state(state_dir)
        if name not in data["schedules"]:
            raise ScheduleError(f"unknown schedule: {name}")
        del data["schedules"][name]
        _write_state(state_dir, data)
    target = plist_path(agents, name)
    try:
        target.unlink()
    except FileNotFoundError:
        pass
    return bootout_command(agents, name)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mundsen_agent.schedules",
        description=(
            "Manage recurring schedules as launchd jobs. The tool writes "
            "plists and prints launchctl commands; it never runs them."
        ),
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        metavar="D",
        help="directory for schedules.json and logs/",
    )
    parser.add_argument(
        "--agents-dir",
        required=True,
        metavar="A",
        help="directory for local.mundsen.NAVN.plist files",
    )
    subparsers = parser.add_subparsers(dest="action", required=True)

    add_parser = subparsers.add_parser(
        "add", help="register a schedule and write its plist"
    )
    add_parser.add_argument("name", metavar="NAVN")
    add_parser.add_argument(
        "--at", required=True, metavar="HH:MM", help="time of day, 24-hour"
    )
    add_parser.add_argument(
        "command", nargs="*", help="command to run, after --"
    )

    subparsers.add_parser("list", help="list all schedules")

    remove_parser = subparsers.add_parser(
        "remove", help="remove a schedule and its plist"
    )
    remove_parser.add_argument("name", metavar="NAVN")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.action == "add":
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            if not command:
                parser.error("no command given after --")
            print(
                add_schedule(
                    args.state_dir, args.agents_dir, args.name, args.at, command
                )
            )
            return EXIT_OK
        if args.action == "list":
            for schedule in list_schedules(args.state_dir):
                print(
                    f"{schedule['name']} {schedule['at']} "
                    f"{' '.join(schedule['command'])}"
                )
            return EXIT_OK
        if args.action == "remove":
            print(remove_schedule(args.state_dir, args.agents_dir, args.name))
            return EXIT_OK
        parser.error(f"unknown action: {args.action}")
        return EXIT_INVALID
    except ScheduleError as exc:
        print(f"schedules: {exc}", file=sys.stderr)
        return EXIT_INVALID


if __name__ == "__main__":
    raise SystemExit(main())