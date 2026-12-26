"""Detached job register with a watchdog for background commands.

``start`` launches a command in its own session (``os.setsid``), redirects
its stdout and stderr to ``D/logs/ID.log``, and registers id, pid, name,
start time, and state in ``D/jobs.json``. A small wrapper process survives
the parent and writes the command's exit code (or ``-signal`` when it was
killed) to the register when the command finishes.

``check`` prints one line per *new* event: ``ferdig`` (finished with exit
code 0), ``feilet`` (finished with a non-zero exit code), ``død`` (the
process disappeared without an exit code being recorded), and ``står
stille`` (the log file has not changed for longer than the stall limit).
Each event is reported only once; the register remembers which events have
already been reported.

``status`` lists every job. ``ack ID`` removes a finished job from the
register. ``stop ID`` kills the whole process group of a running job.

State lives in ``jobs.json`` inside the ``--state-dir`` directory and is
written atomically with a temporary file and :func:`os.replace`.
Read-modify-write cycles are serialised with an exclusive
:func:`fcntl.flock` lock on a dedicated ``jobs.lock`` file in the state
directory, so concurrent starts and checks never lose updates.

Exit codes returned by :func:`main`:

``0``
    Success.
``2``
    Invalid arguments or corrupt state.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]*$")
ID_PATTERN = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9]+$")

MAX_NAME_CHARS = 120

STATE_FILENAME = "jobs.json"
LOCK_FILENAME = "jobs.lock"
LOGS_DIRNAME = "logs"

STATE_RUNNING = "running"
STATE_DONE = "done"
STATE_FAILED = "failed"
STATE_DEAD = "dead"

FINISHED_STATES = frozenset({STATE_DONE, STATE_FAILED, STATE_DEAD})

EXIT_OK = 0
EXIT_INVALID = 2


class JobsError(RuntimeError):
    """Raised when a name, id, or the stored state is invalid."""


def validate_name(name: str) -> str:
    """Return *name* when it is usable, else raise :class:`JobsError`."""

    if not NAME_PATTERN.fullmatch(name):
        raise JobsError(
            "name must start with a letter or digit and then contain only "
            "letters, digits, space, underscore, dot, or hyphen"
        )
    if len(name) > MAX_NAME_CHARS:
        raise JobsError(f"name exceeds {MAX_NAME_CHARS} characters")
    return name


def validate_id(job_id: str) -> str:
    """Return *job_id* when it matches the register id format, else raise."""

    if not ID_PATTERN.fullmatch(job_id):
        raise JobsError(
            "id must look like YYYYMMDD-HHMMSS-<sequence>"
        )
    return job_id


def _now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / STATE_FILENAME


def _logs_dir(state_dir: str | Path) -> Path:
    return Path(state_dir) / LOGS_DIRNAME


def _log_path(state_dir: str | Path, job_id: str) -> Path:
    validate_id(job_id)
    return _logs_dir(state_dir) / f"{job_id}.log"


@contextmanager
def _locked(state_dir: str | Path) -> Iterator[None]:
    """Serialise read-modify-write cycles with an exclusive flock.

    The lock lives on a dedicated ``jobs.lock`` file in the state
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
        return {"jobs": {}}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise JobsError(f"state file is corrupt: {path}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict):
        raise JobsError(f"state file has an unexpected shape: {path}")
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


def _new_id(state_dir: str | Path, data: dict[str, Any]) -> str:
    now = datetime.now(timezone.utc)
    prefix = now.strftime("%Y%m%d-%H%M%S")
    sequence = 1
    for job_id in data["jobs"]:
        if job_id.startswith(prefix + "-"):
            try:
                candidate = int(job_id.rsplit("-", 1)[1])
            except ValueError:
                continue
            sequence = max(sequence, candidate + 1)
    return f"{prefix}-{sequence}"


def _process_alive(pid: int) -> bool:
    # First check if the process exists at all.
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # The process exists but belongs to another user.
        return True
    # On macOS (and some other systems), os.kill(pid, 0) can still succeed
    # for zombie processes (exited but not yet reaped). Use waitpid with
    # WNOHANG to detect zombies among our own children.
    try:
        result = os.waitpid(pid, os.WNOHANG)
        if result == (0, 0):
            # Not our child, or still running. The process exists.
            return True
        # result == (pid, status) means the process exited.
        return False
    except ChildProcessError:
        # Not our child; os.kill(pid, 0) succeeded, so it exists.
        return True
    except OSError:
        return False


def start_job(
    state_dir: str | Path,
    name: str,
    command: list[str],
    report: str = "",
) -> str:
    """Launch *command* detached and register it. Returns the new id.

    The command runs in its own session so it survives the parent
    process. Its stdout and stderr are appended to ``D/logs/ID.log``.
    """

    validate_name(name)
    if not command:
        raise JobsError("no command given after --")
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    with _locked(state_dir):
        data = _read_state(state_dir)
        job_id = _new_id(state_dir, data)
        log_path = _log_path(directory, job_id)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        wrapper = [
            sys.executable,
            "-m",
            "mundsen_agent.jobs",
            "--state-dir",
            str(directory),
            "_run",
            job_id,
            "--",
            *command,
        ]
        # Make sure the wrapper finds the package even when the parent was
        # started with an ad-hoc PYTHONPATH or from a different cwd.
        env = dict(os.environ)
        package_root = str(Path(__file__).resolve().parents[1])
        existing = env.get("PYTHONPATH", "")
        entries = [package_root, *existing.split(os.pathsep)] if existing else [package_root]
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(entries))
        with open(log_path, "ab", buffering=0) as log:
            process = subprocess.Popen(
                wrapper,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
                env=env,
            )
        data["jobs"][job_id] = {
            "id": job_id,
            "pid": process.pid,
            "name": name,
            "report": report,
            "start": _now(),
            "state": STATE_RUNNING,
            "exit_code": None,
            "log": str(log_path),
            "log_size": 0,
            "log_mtime": 0.0,
            "reported": [],
        }
        _write_state(state_dir, data)
    return job_id


def record_exit(
    state_dir: str | Path,
    job_id: str,
    exit_code: int,
) -> None:
    """Store the exit code of a finished command (used by ``_run``)."""

    validate_id(job_id)
    with _locked(state_dir):
        data = _read_state(state_dir)
        job = data["jobs"].get(job_id)
        if job is None:
            raise JobsError(f"unknown job: {job_id}")
        if job.get("state") in FINISHED_STATES:
            # Already finished (e.g. ``stop`` marked it dead); keep the
            # first recorded outcome.
            return
        job["exit_code"] = exit_code
        job["state"] = STATE_DONE if exit_code == 0 else STATE_FAILED
        _write_state(state_dir, data)


def _log_snapshot(job: dict[str, Any]) -> tuple[int, float]:
    path = Path(str(job["log"]))
    try:
        info = path.stat()
    except FileNotFoundError:
        return 0, 0.0
    return info.st_size, info.st_mtime


def check_jobs(
    state_dir: str | Path,
    *,
    stall_minutes: float = 45.0,
    now: float | None = None,
) -> list[str]:
    """Return one line per new event and remember that it was reported.

    Events: a job that finished with exit code 0 (``ferdig``), a job that
    finished with a non-zero exit code (``feilet``), a job whose process
    disappeared without an exit code (``død``), and a running job whose
    log file has not changed for longer than *stall_minutes*
    (``står stille``). Each event is reported only once.
    """

    if stall_minutes < 0:
        raise JobsError("stall limit must not be negative")
    current = time.time() if now is None else now
    lines: list[str] = []
    with _locked(state_dir):
        data = _read_state(state_dir)
        changed = False
        for job_id in sorted(data["jobs"]):
            job = data["jobs"][job_id]
            state = job.get("state", STATE_RUNNING)
            reported = set(job.get("reported", []))
            if state == STATE_RUNNING:
                if not _process_alive(int(job["pid"])):
                    # The wrapper died before recording an exit code.
                    job["state"] = STATE_DEAD
                    if "død" not in reported:
                        lines.append(
                            f"{job_id} {job.get('name', '')} død uten "
                            "exit-kode"
                        )
                        reported.add("død")
                        changed = True
                else:
                    size, mtime = _log_snapshot(job)
                    if size != job.get("log_size") or mtime != job.get(
                        "log_mtime"
                    ):
                        job["log_size"] = size
                        job["log_mtime"] = mtime
                        changed = True
                    # The log's mtime is the activity anchor; before the
                    # first write the job's start time is used instead.
                    # An empty log file has an mtime from creation, but
                    # that does not mean the job is active, so ignore it
                    # and fall back to the start time.
                    if size > 0:
                        last_activity = float(job.get("log_mtime") or 0.0)
                    else:
                        last_activity = (
                            _parse_time(job.get("start", "")) or current
                        )
                    stalled_for = current - last_activity
                    if (
                        stalled_for > stall_minutes * 60
                        and "står stille" not in reported
                    ):
                        lines.append(
                            f"{job_id} {job.get('name', '')} står stille: "
                            f"loggen er uendret i {int(stalled_for // 60)} "
                            "minutter"
                        )
                        reported.add("står stille")
                        changed = True
            elif state == STATE_DONE and "ferdig" not in reported:
                lines.append(
                    f"{job_id} {job.get('name', '')} ferdig "
                    f"(exit {job.get('exit_code')})"
                )
                reported.add("ferdig")
                changed = True
            elif state == STATE_FAILED and "feilet" not in reported:
                lines.append(
                    f"{job_id} {job.get('name', '')} feilet "
                    f"(exit {job.get('exit_code')})"
                )
                reported.add("feilet")
                changed = True
            elif state == STATE_DEAD and "død" not in reported:
                lines.append(
                    f"{job_id} {job.get('name', '')} død uten exit-kode"
                )
                reported.add("død")
                changed = True
            job["reported"] = sorted(reported)
        if changed:
            _write_state(state_dir, data)
    return lines


def _parse_time(value: str) -> float:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0.0


def list_jobs(state_dir: str | Path) -> list[dict[str, Any]]:
    """Return every registered job, sorted by id."""

    with _locked(state_dir):
        data = _read_state(state_dir)
    return [data["jobs"][job_id] for job_id in sorted(data["jobs"])]


def ack_job(state_dir: str | Path, job_id: str) -> None:
    """Remove a finished job from the register, or raise."""

    validate_id(job_id)
    with _locked(state_dir):
        data = _read_state(state_dir)
        job = data["jobs"].get(job_id)
        if job is None:
            raise JobsError(f"unknown job: {job_id}")
        if job.get("state") not in FINISHED_STATES:
            raise JobsError(f"job is not finished: {job_id}")
        del data["jobs"][job_id]
        _write_state(state_dir, data)


def stop_job(state_dir: str | Path, job_id: str) -> None:
    """Kill the process group of a running job, or raise."""

    validate_id(job_id)
    with _locked(state_dir):
        data = _read_state(state_dir)
        job = data["jobs"].get(job_id)
        if job is None:
            raise JobsError(f"unknown job: {job_id}")
        if job.get("state") != STATE_RUNNING:
            raise JobsError(f"job is not running: {job_id}")
        pid = int(job["pid"])
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            # The group is already gone; fall back to the single process.
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        # The state is left as-is on purpose: the wrapper's SIGTERM
        # handler records ``-signal`` as the exit code, and ``check``
        # decides whether the job ended cleanly or died without one.
        _write_state(state_dir, data)


def run_wrapper(state_dir: str | Path, job_id: str, command: list[str]) -> int:
    """Run *command* as the detached child and record its exit code.

    This is the ``_run`` action used by the wrapper process started by
    :func:`start_job`. It is not part of the public CLI surface. When the
    wrapper itself is killed (for example by ``stop``, which signals the
    whole process group), a signal handler records ``-signal`` as the exit
    code so a later ``check`` does not report the job as dead without an
    exit code.
    """

    validate_id(job_id)
    if not command:
        raise JobsError("no command given after --")

    def _on_term(signum: int, frame: Any) -> None:
        try:
            record_exit(state_dir, job_id, -signum)
        except (JobsError, OSError):
            pass
        os._exit(128 + signum)

    signal.signal(signal.SIGTERM, _on_term)
    try:
        result = subprocess.run(command, check=False)
    except OSError as exc:
        print(f"jobs: command failed: {exc}", file=sys.stderr)
        record_exit(state_dir, job_id, 127)
        return EXIT_INVALID
    try:
        record_exit(state_dir, job_id, result.returncode)
    except JobsError:
        pass
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mundsen_agent.jobs",
        description=(
            "Register detached background jobs and report their events."
        ),
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        metavar="D",
        help="directory for jobs.json and logs/",
    )
    subparsers = parser.add_subparsers(dest="action", required=True)

    start_parser = subparsers.add_parser(
        "start", help="start a command in its own session"
    )
    start_parser.add_argument(
        "--name", required=True, help="human-readable job name"
    )
    start_parser.add_argument(
        "--report",
        default="",
        help="optional report text stored with the job",
    )
    start_parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="command to run, after --",
    )

    check_parser = subparsers.add_parser(
        "check", help="print one line per new event"
    )
    check_parser.add_argument(
        "--stall-minutes",
        type=float,
        default=45.0,
        help="minutes without log changes before a job counts as stalled",
    )

    subparsers.add_parser("status", help="list all jobs")

    ack_parser = subparsers.add_parser(
        "ack", help="remove a finished job from the register"
    )
    ack_parser.add_argument("id")

    stop_parser = subparsers.add_parser(
        "stop", help="kill the process group of a running job"
    )
    stop_parser.add_argument("id")

    # Internal action used by the detached wrapper process. It is hidden
    # from help but must still be a valid choice.
    run_parser = subparsers.add_parser(
        "_run", help=argparse.SUPPRESS
    )
    run_parser.add_argument("id")
    run_parser.add_argument(
        "command", nargs=argparse.REMAINDER, help=argparse.SUPPRESS
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.action == "start":
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            if not command:
                parser.error("no command given after --")
            job_id = start_job(
                args.state_dir, args.name, command, args.report
            )
            print(job_id)
            return EXIT_OK
        if args.action == "check":
            for line in check_jobs(
                args.state_dir, stall_minutes=args.stall_minutes
            ):
                print(line)
            return EXIT_OK
        if args.action == "status":
            for job in list_jobs(args.state_dir):
                exit_code = job.get("exit_code")
                exit_text = "" if exit_code is None else f" exit={exit_code}"
                print(
                    f"{job['id']} {job.get('name', '')} "
                    f"{job.get('state', STATE_RUNNING)}{exit_text} "
                    f"pid={job.get('pid')} start={job.get('start', '')}"
                )
            return EXIT_OK
        if args.action == "ack":
            ack_job(args.state_dir, args.id)
            return EXIT_OK
        if args.action == "stop":
            stop_job(args.state_dir, args.id)
            return EXIT_OK
        if args.action == "_run":
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            if not command:
                print("jobs: no command given after --", file=sys.stderr)
                return EXIT_INVALID
            return run_wrapper(args.state_dir, args.id, command)
        parser.error(f"unknown action: {args.action}")
        return EXIT_INVALID
    except JobsError as exc:
        print(f"jobs: {exc}", file=sys.stderr)
        return EXIT_INVALID


if __name__ == "__main__":
    raise SystemExit(main())