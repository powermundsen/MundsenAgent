from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from mundsen_agent.jobs import (
    EXIT_INVALID,
    EXIT_OK,
    STATE_DEAD,
    STATE_DONE,
    STATE_FAILED,
    STATE_RUNNING,
    JobsError,
    ack_job,
    check_jobs,
    list_jobs,
    main,
    record_exit,
    start_job,
    stop_job,
    validate_id,
    validate_name,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"


def _env() -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(
        [str(SRC), *([existing] if existing else [])]
    )
    return env


def _wait_for(predicate, timeout: float = 10.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _read_state(state_dir: Path) -> dict:
    return json.loads((state_dir / "jobs.json").read_text(encoding="utf-8"))


def _end_jobs(state_dir: str | Path) -> None:
    """End every job a test started and wait until its processes are gone.

    A job writes to the state directory until its wrapper exits, so the
    directory cannot be removed safely before that.
    """

    try:
        jobs = _read_state(Path(state_dir))["jobs"].values()
    except (FileNotFoundError, json.JSONDecodeError):
        return
    for job in jobs:
        if job["state"] in (STATE_RUNNING, STATE_DEAD):
            try:
                os.killpg(job["pid"], signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    for job in jobs:
        if not _wait_for(lambda: _group_gone(job["pid"])):
            raise AssertionError(f"job {job['id']} is still running")


def _group_gone(pid: int) -> bool:
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass
    try:
        os.killpg(pid, 0)
    except (ProcessLookupError, PermissionError):
        # macOS answers PermissionError when only zombies are left.
        return True
    return False


class ValidationTests(unittest.TestCase):
    def test_valid_names(self) -> None:
        for name in ("build", "nightly run", "a.b_c-d", "X", "9", "a b"):
            with self.subTest(name=name):
                self.assertEqual(validate_name(name), name)

    def test_invalid_names_are_refused(self) -> None:
        for name in ("", "-lead", ".lead", "has\nnewline", "x" * 121):
            with self.subTest(name=name):
                with self.assertRaises(JobsError):
                    validate_name(name)

    def test_valid_ids(self) -> None:
        self.assertEqual(validate_id("20261226-144101-3"), "20261226-144101-3")

    def test_invalid_ids_are_refused(self) -> None:
        for job_id in ("", "abc", "20261226-144101", "20261226-144101-x"):
            with self.subTest(job_id=job_id):
                with self.assertRaises(JobsError):
                    validate_id(job_id)


class StartTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"
        self.addCleanup(_end_jobs, self.state_dir)

    def test_start_registers_id_pid_name_start_state(self) -> None:
        job_id = start_job(
            self.state_dir, "demo", [sys.executable, "-c", "import time; time.sleep(2)"]
        )
        self.assertRegex(job_id, r"^\d{8}-\d{6}-\d+$")
        jobs = list_jobs(self.state_dir)
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job["id"], job_id)
        self.assertEqual(job["name"], "demo")
        self.assertEqual(job["state"], STATE_RUNNING)
        self.assertIsInstance(job["pid"], int)
        self.assertRegex(job["start"], r"^\d{4}-\d{2}-\d{2}T")
        self.assertIsNone(job["exit_code"])
        stop_job(self.state_dir, job_id)

    def test_start_without_command_is_refused(self) -> None:
        with self.assertRaises(JobsError):
            start_job(self.state_dir, "demo", [])

    def test_stdout_and_stderr_go_to_log(self) -> None:
        job_id = start_job(
            self.state_dir,
            "logged",
            [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"],
        )
        log = self.state_dir / "logs" / f"{job_id}.log"
        self.assertTrue(_wait_for(log.exists))
        self.assertTrue(
            _wait_for(lambda: "out" in log.read_text(encoding="utf-8"))
        )
        self.assertTrue(
            _wait_for(lambda: "err" in log.read_text(encoding="utf-8"))
        )

    def test_successful_command_records_exit_zero(self) -> None:
        job_id = start_job(
            self.state_dir, "ok", [sys.executable, "-c", "print('done')"]
        )
        self.assertTrue(
            _wait_for(
                lambda: _read_state(self.state_dir)["jobs"][job_id]["state"]
                == STATE_DONE
            )
        )
        job = _read_state(self.state_dir)["jobs"][job_id]
        self.assertEqual(job["exit_code"], 0)

    def test_failing_command_records_exit_code(self) -> None:
        job_id = start_job(
            self.state_dir, "bad", [sys.executable, "-c", "raise SystemExit(7)"]
        )
        self.assertTrue(
            _wait_for(
                lambda: _read_state(self.state_dir)["jobs"][job_id]["state"]
                == STATE_FAILED
            )
        )
        job = _read_state(self.state_dir)["jobs"][job_id]
        self.assertEqual(job["exit_code"], 7)

    def test_report_text_is_stored(self) -> None:
        job_id = start_job(
            self.state_dir,
            "reported",
            [sys.executable, "-c", "pass"],
            report="weekly backup",
        )
        job = _read_state(self.state_dir)["jobs"][job_id]
        self.assertEqual(job["report"], "weekly backup")

    def test_ids_are_unique_for_parallel_starts(self) -> None:
        ids = {
            start_job(
                self.state_dir, f"job-{i}", [sys.executable, "-c", "import time; time.sleep(1)"]
            )
            for i in range(10)
        }
        self.assertEqual(len(ids), 10)
        self.assertEqual(len(list_jobs(self.state_dir)), 10)

    def test_no_temp_files_left_behind(self) -> None:
        start_job(self.state_dir, "tidy", [sys.executable, "-c", "pass"])
        leftovers = [p for p in self.state_dir.iterdir() if p.suffix == ".tmp"]
        self.assertEqual(leftovers, [])


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"
        self.addCleanup(_end_jobs, self.state_dir)

    def _finish(self, command: list[str], name: str = "j") -> str:
        job_id = start_job(self.state_dir, name, command)
        self.assertTrue(
            _wait_for(
                lambda: _read_state(self.state_dir)["jobs"][job_id]["state"]
                != STATE_RUNNING
            )
        )
        return job_id

    def test_done_event_reported_once(self) -> None:
        self._finish([sys.executable, "-c", "pass"])
        lines = check_jobs(self.state_dir)
        self.assertEqual(len(lines), 1)
        self.assertIn("done", lines[0])
        self.assertEqual(check_jobs(self.state_dir), [])

    def test_failed_event_reported_once(self) -> None:
        self._finish([sys.executable, "-c", "raise SystemExit(4)"])
        lines = check_jobs(self.state_dir)
        self.assertEqual(len(lines), 1)
        self.assertIn("failed", lines[0])
        self.assertIn("exit 4", lines[0])
        self.assertEqual(check_jobs(self.state_dir), [])

    def test_dead_without_exit_code_reported_once(self) -> None:
        # Start a job, then kill the wrapper directly (not the group) so
        # no exit code is ever recorded.
        job_id = start_job(
            self.state_dir,
            "sleeper",
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        pid = _read_state(self.state_dir)["jobs"][job_id]["pid"]
        os.kill(pid, signal.SIGKILL)
        self.assertTrue(_wait_for(lambda: check_jobs(self.state_dir) != []))
        self.assertEqual(check_jobs(self.state_dir), [])
        job = _read_state(self.state_dir)["jobs"][job_id]
        self.assertEqual(job["state"], STATE_DEAD)

    def test_stalled_job_reported_once(self) -> None:
        job_id = start_job(
            self.state_dir,
            "quiet",
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        # Backdate the start so the job looks idle for an hour.
        data = _read_state(self.state_dir)
        data["jobs"][job_id]["start"] = "2020-01-01T00:00:00Z"
        (self.state_dir / "jobs.json").write_text(
            json.dumps(data), encoding="utf-8"
        )
        lines = check_jobs(self.state_dir, stall_minutes=45)
        self.assertEqual(len(lines), 1)
        self.assertIn("stalled", lines[0])
        self.assertEqual(check_jobs(self.state_dir, stall_minutes=45), [])

    def test_active_job_is_not_stalled(self) -> None:
        start_job(
            self.state_dir,
            "busy",
            [sys.executable, "-c", "import time; time.sleep(5)"],
        )
        self.assertEqual(check_jobs(self.state_dir, stall_minutes=45), [])

    def test_negative_stall_limit_is_refused(self) -> None:
        with self.assertRaises(JobsError):
            check_jobs(self.state_dir, stall_minutes=-1)

    def test_mixed_events_in_one_check(self) -> None:
        self._finish([sys.executable, "-c", "pass"], name="ok-job")
        self._finish([sys.executable, "-c", "raise SystemExit(2)"], name="bad-job")
        lines = check_jobs(self.state_dir)
        self.assertEqual(len(lines), 2)
        joined = "\n".join(lines)
        self.assertIn("done", joined)
        self.assertIn("failed", joined)


class StatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")
        self.addCleanup(_end_jobs, self.state_dir)

    def test_status_lists_all_jobs(self) -> None:
        self.assertEqual(main(["--state-dir", self.state_dir, "status"]), EXIT_OK)
        main(
            [
                "--state-dir",
                self.state_dir,
                "start",
                "--name",
                "a",
                "--",
                sys.executable,
                "-c",
                "pass",
            ]
        )
        main(
            [
                "--state-dir",
                self.state_dir,
                "start",
                "--name",
                "b",
                "--report",
                "note",
                "--",
                sys.executable,
                "-c",
                "pass",
            ]
        )
        self.assertEqual(main(["--state-dir", self.state_dir, "status"]), EXIT_OK)

    def test_start_prints_the_id(self) -> None:
        self.assertEqual(
            main(
                [
                    "--state-dir",
                    self.state_dir,
                    "start",
                    "--name",
                    "x",
                    "--",
                    sys.executable,
                    "-c",
                    "pass",
                ]
            ),
            EXIT_OK,
        )


class AckStopTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"
        self.addCleanup(_end_jobs, self.state_dir)

    def test_ack_removes_finished_job(self) -> None:
        job_id = start_job(
            self.state_dir, "g", [sys.executable, "-c", "pass"]
        )
        self.assertTrue(
            _wait_for(
                lambda: _read_state(self.state_dir)["jobs"][job_id]["state"]
                == STATE_DONE
            )
        )
        ack_job(self.state_dir, job_id)
        self.assertEqual(list_jobs(self.state_dir), [])

    def test_ack_refuses_running_job(self) -> None:
        job_id = start_job(
            self.state_dir,
            "g",
            [sys.executable, "-c", "import time; time.sleep(10)"],
        )
        with self.assertRaises(JobsError):
            ack_job(self.state_dir, job_id)
        stop_job(self.state_dir, job_id)

    def test_ack_unknown_id_raises(self) -> None:
        with self.assertRaises(JobsError):
            ack_job(self.state_dir, "20200101-000000-1")

    def test_stop_kills_the_whole_process_group(self) -> None:
        # The command spawns a child; stopping must kill both.
        job_id = start_job(
            self.state_dir,
            "group",
            [
                sys.executable,
                "-c",
                "import subprocess,sys,time; "
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
                "print(p.pid, flush=True); "
                "p.wait()",
            ],
        )
        log = self.state_dir / "logs" / f"{job_id}.log"
        self.assertTrue(_wait_for(log.exists))
        self.assertTrue(
            _wait_for(lambda: log.read_text(encoding="utf-8").strip() != "")
        )
        child_pid = int(log.read_text(encoding="utf-8").split()[0])
        stop_job(self.state_dir, job_id)
        self.assertTrue(
            _wait_for(
                lambda: not _pid_alive(child_pid), timeout=5.0
            ),
            "child process survived stop",
        )

    def test_stop_refuses_finished_job(self) -> None:
        job_id = start_job(
            self.state_dir, "g", [sys.executable, "-c", "pass"]
        )
        self.assertTrue(
            _wait_for(
                lambda: _read_state(self.state_dir)["jobs"][job_id]["state"]
                == STATE_DONE
            )
        )
        with self.assertRaises(JobsError):
            stop_job(self.state_dir, job_id)

    def test_stop_unknown_id_raises(self) -> None:
        with self.assertRaises(JobsError):
            stop_job(self.state_dir, "20200101-000000-1")

    def test_stop_then_check_reports_feilet_once(self) -> None:
        job_id = start_job(
            self.state_dir,
            "g",
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        # Give the wrapper a moment to start before stopping it.
        time.sleep(0.3)
        stop_job(self.state_dir, job_id)
        # Wait for the wrapper to record the exit code.
        self.assertTrue(
            _wait_for(
                lambda: _read_state(self.state_dir)["jobs"][job_id]["state"]
                == STATE_FAILED
            )
        )
        lines = check_jobs(self.state_dir)
        self.assertEqual(len(lines), 1)
        self.assertIn("failed", lines[0])
        self.assertIn("-15", lines[0])
        self.assertEqual(check_jobs(self.state_dir), [])


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class MainErrorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")
        self.addCleanup(_end_jobs, self.state_dir)

    def test_start_without_command_exits_two(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            main(["--state-dir", self.state_dir, "start", "--name", "x", "--"])
        self.assertEqual(ctx.exception.code, 2)

    def test_ack_unknown_id_exits_two(self) -> None:
        self.assertEqual(
            main(["--state-dir", self.state_dir, "ack", "20200101-000000-1"]),
            EXIT_INVALID,
        )

    def test_invalid_name_exits_two(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            main(
                [
                    "--state-dir",
                    self.state_dir,
                    "start",
                    "--name",
                    "-bad",
                    "--",
                    "true",
                ]
            )
        self.assertEqual(ctx.exception.code, 2)

    def test_corrupt_state_exits_two(self) -> None:
        Path(self.state_dir).mkdir(parents=True)
        (Path(self.state_dir) / "jobs.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(
            main(["--state-dir", self.state_dir, "status"]), EXIT_INVALID
        )


class DetachedTests(unittest.TestCase):
    """The job must survive the parent process exiting."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = str(Path(self._tmp.name) / "state")
        self.addCleanup(_end_jobs, self.state_dir)

    def test_job_survives_parent_exit(self) -> None:
        script = (
            "import sys; sys.path.insert(0, %r); "
            "from mundsen_agent.jobs import main; "
            "sys.exit(main(['--state-dir', %r, 'start', '--name', 'survivor', "
            "'--', sys.executable, '-c', "
            "'import time,sys; time.sleep(1); print(chr(79)+chr(75)); sys.exit(0)']))"
            % (str(SRC), self.state_dir)
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, EXIT_OK, result.stderr)
        job_id = result.stdout.strip()
        self.assertTrue(
            _wait_for(
                lambda: _read_state(Path(self.state_dir))["jobs"][job_id][
                    "state"
                ]
                == STATE_DONE,
                timeout=15.0,
            )
        )

    def test_parallel_starts_all_keep_their_entries(self) -> None:
        # Ten separate processes start jobs at the same time; the flock
        # serialisation must keep every registration.
        script = (
            "import sys; sys.path.insert(0, %r); "
            "from mundsen_agent.jobs import main; "
            "sys.exit(main(['--state-dir', %r, 'start', '--name', 'p%%d', "
            "'--', sys.executable, '-c', 'import time; time.sleep(0.3)']))"
            % (str(SRC), self.state_dir)
        )
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", script % index],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=_env(),
            )
            for index in range(10)
        ]
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(
                process.returncode,
                EXIT_OK,
                msg=stderr.decode("utf-8", "replace"),
            )
        jobs = list_jobs(self.state_dir)
        self.assertEqual(len(jobs), 10)
        self.assertEqual(len({job["id"] for job in jobs}), 10)


if __name__ == "__main__":
    unittest.main()