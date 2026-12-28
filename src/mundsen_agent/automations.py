"""Recurring and background agent jobs, run by the bridge's scheduler.

``schedule.md`` in the instance holds lines ``HH:MM | days | instruction``. A
due line, or a ``/background`` request, starts ``mundsen-agent job-run`` as a
detached job. The finished answer is delivered as a Telegram notification.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tarfile
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from mundsen_agent import (
    job_notepad,
    jobs,
    memory_age,
    monitor_gate,
    self_improve,
    suggestions,
)
from mundsen_agent.backup import create_backup
from mundsen_agent.paths import MundsenAgentPaths, ensure_private_directories

SILENT_ANSWER = "NOTHING"
CATCH_UP = timedelta(hours=6)
ON_TIME = timedelta(minutes=30)
MAX_SCHEDULED = 20
MAX_BACKGROUND = 3
MAX_SCHEDULED_PER_DAY = 24
MAX_RESULT_CHARS = 12_000
_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_LINE_RE = re.compile(r"^([0-2]?\d):([0-5]\d)\s*\|\s*([a-z,:_\- ]+?)\s*\|\s*(.+)$")
_NOTE_RE = re.compile(r"^NOTE ([a-z0-9_-]{1,40}): (.+)$")
_SUGGEST_RE = re.compile(r"^SUGGEST ([a-z0-9_-]{1,40}): (.+)$")


@dataclass(frozen=True, slots=True)
class ScheduleEntry:
    key: str
    hour: int
    minute: int
    days: frozenset[int]
    instruction: str
    only_if_changed: str = ""


@dataclass(frozen=True, slots=True)
class JobNotification:
    key: str
    text: str


def parse_days(value: str) -> frozenset[int] | None:
    named = {
        "daily": range(7),
        "weekdays": range(5),
        "weekends": range(5, 7),
    }
    if value in named:
        return frozenset(named[value])
    days = [part.strip() for part in value.split(",")]
    if not all(day in _DAY_NAMES for day in days):
        return None
    return frozenset(_DAY_NAMES.index(day) for day in days)


def parse_schedule(text: str) -> tuple[list[ScheduleEntry], list[str]]:
    """Return the usable entries and the lines that were not understood."""

    entries: list[ScheduleEntry] = []
    rejected: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _LINE_RE.match(line)
        if not match or int(match[1]) > 23:
            rejected.append(line)
            continue
        day_spec, _, changed = match[3].partition(" changed:")
        days = parse_days(day_spec.strip())
        if days is None or len(entries) >= MAX_SCHEDULED:
            rejected.append(line)
            continue
        digest = hashlib.sha256(line.encode("utf-8")).hexdigest()[:12]
        entries.append(
            ScheduleEntry(
                key=f"s-{digest}",
                hour=int(match[1]),
                minute=int(match[2]),
                days=days,
                instruction=match[4].strip(),
                only_if_changed=changed.strip(),
            )
        )
    return entries, rejected


def _write_private(path: Path, text: str) -> None:
    ensure_private_directories((path.parent,))
    descriptor, temporary = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, path)


class Automations:
    def __init__(
        self,
        paths: MundsenAgentPaths,
        *,
        timezone: str,
        backup_at: str = "03:30",
        backup_dir: str = "",
        backup_passphrase_file: str = "",
        self_improve_at: str = "",
        connector_commands: Mapping[str, str] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.paths = paths
        self.zone = ZoneInfo(timezone)
        self.backup_at = backup_at
        self.backup_dir = backup_dir
        self.backup_passphrase_file = backup_passphrase_file
        self.self_improve_at = self_improve_at
        self.connector_commands = dict(connector_commands or {})
        self._now = now
        self.root = paths.state_dir / "automations"
        self.results = self.root / "results"
        self.prompts = self.root / "prompts"
        self.state_file = self.root / "schedule.json"

    # -- state ---------------------------------------------------------

    def now(self) -> datetime:
        return self._now() if self._now else datetime.now(self.zone)

    def _load(self) -> dict[str, dict[str, str]]:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data.setdefault("last_run", {})
        data.setdefault("meta", {})
        return data

    def _save(self, data: dict[str, dict[str, str]]) -> None:
        _write_private(self.state_file, json.dumps(data, sort_keys=True))

    def entries(self) -> tuple[list[ScheduleEntry], list[str]]:
        path = self.paths.instance_dir / "schedule.md"
        if not path.is_file() or path.is_symlink():
            return [], []
        return parse_schedule(path.read_text(encoding="utf-8", errors="replace"))

    def _due(
        self,
        data: dict[str, dict[str, str]],
        key: str,
        hour: int,
        minute: int,
        days: frozenset[int],
    ) -> bool:
        now = self.now()
        planned = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if key not in data["last_run"]:
            # A newly added line waits for its next time instead of firing now.
            # Yesterday's time counts as done, or a line added after midnight
            # would catch up on an evening before it existed.
            waiting = now.date() if now >= planned else now.date() - timedelta(days=1)
            data["last_run"][key] = waiting.isoformat()
            return now == planned
        if planned > now:
            planned -= timedelta(days=1)
        day = planned.date().isoformat()
        if data["last_run"][key] >= day or planned.weekday() not in days:
            return False
        if now - planned > CATCH_UP:
            return False
        data["last_run"][key] = day
        return True

    # -- starting work -------------------------------------------------

    def start(
        self,
        name: str,
        instruction: str,
        *,
        kind: str,
        notepad: str = "",
        self_improve: bool = False,
        on_time: bool = False,
    ) -> str:
        ensure_private_directories((self.root, self.results, self.prompts))
        token = f"{kind}-{os.urandom(6).hex()}"
        prompt = instruction
        if notepad:
            notes = job_notepad.show_notes(self.root, notepad)
            if notes:
                prompt += "\n\nYour notes from earlier runs:\n" + "\n".join(
                    f"{key}: {value}" for key, value in notes
                )
            prompt += (
                "\n\nTo remember something for the next run, end with lines like "
                "`NOTE key: value`."
            )
        _write_private(self.prompts / f"{token}.txt", prompt)
        command = [
            str(self.paths.bin_dir / "mundsen-agent")
            if (self.paths.bin_dir / "mundsen-agent").is_file()
            else sys.executable,
        ]
        if command[0] == sys.executable:
            command += ["-m", "mundsen_agent"]
        if self.paths.config_dir == self.paths.home / "config":
            command += ["--home", str(self.paths.home)]
        command += [
            "job-run",
            "--prompt",
            str(self.prompts / f"{token}.txt"),
            "--out",
            str(self.results / f"{token}.txt"),
        ]
        if self_improve:
            command.append("--commit-self-improve")
        clean = re.sub(r"[^A-Za-z0-9 _.-]+", " ", name).strip(" _.-")[:60] or "job"
        report = json.dumps(
            {"token": token, "kind": kind, "notepad": notepad, "on_time": on_time}
        )
        return jobs.start_job(self.root, clean, command, report)

    def background(self, instruction: str) -> str:
        running = [
            job for job in jobs.list_jobs(self.root)
            if job.get("state") == jobs.STATE_RUNNING
        ]
        if len(running) >= MAX_BACKGROUND:
            raise jobs.JobsError("too many background jobs")
        return self.start(instruction[:50], instruction, kind="bg")

    def stop_all(self) -> None:
        data = self._load()
        stopped = data["meta"].get("stopped", "").split()
        for job in jobs.list_jobs(self.root):
            if job.get("state") == jobs.STATE_RUNNING:
                try:
                    jobs.stop_job(self.root, job["id"])
                except jobs.JobsError:
                    continue
                stopped.append(job["id"])
        data["meta"]["stopped"] = " ".join(stopped[-20:])
        self._save(data)

    def run_due(self) -> None:
        data = self._load()
        entries, _ = self.entries()
        for entry in entries:
            if not self._due(data, entry.key, entry.hour, entry.minute, entry.days):
                continue
            # Saved first, so a failure below cannot start the same run again.
            self._save(data)
            try:
                self._run_entry(data, entry)
            except (OSError, RuntimeError, ValueError):
                self._problem(data, "job")
        every_day = frozenset(range(7))
        for key, at in (("backup", self.backup_at), ("improve", self.self_improve_at)):
            match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", at or "")
            if not match or not self._due(
                data, key, int(match[1]), int(match[2]), every_day
            ):
                continue
            self._save(data)
            try:
                if key == "improve":
                    self._start_self_improve()
                elif self._backup() != "ok":
                    self._problem(data, "backup")
            except (OSError, RuntimeError, ValueError):
                self._problem(data, key)
        self._save(data)

    def _problem(self, data: dict[str, dict[str, str]], what: str) -> None:
        data["meta"]["problem"] = f"{what}:{self.now().date().isoformat()}"

    def _run_entry(self, data: dict[str, dict[str, str]], entry: ScheduleEntry) -> None:
        today = self.now().date().isoformat()
        day, _, count = data["meta"].get("runs", "").partition(":")
        runs = int(count) if day == today else 0
        # A job that rewrites its own line must not multiply without end.
        if runs >= MAX_SCHEDULED_PER_DAY:
            return
        if entry.only_if_changed and not self._changed(entry):
            return
        data["meta"]["runs"] = f"{today}:{runs + 1}"
        now = self.now()
        planned = now.replace(hour=entry.hour, minute=entry.minute, second=0, microsecond=0)
        if planned > now:
            planned -= timedelta(days=1)
        self.start(
            entry.instruction[:50],
            "This is a scheduled job. There is no conversation before it. "
            f"If there is nothing worth sending, answer exactly {SILENT_ANSWER}."
            f"\n\n{entry.instruction}",
            kind="run",
            notepad=entry.key,
            on_time=now - planned <= ON_TIME,
        )

    def _changed(self, entry: ScheduleEntry) -> bool:
        command = self.connector_commands.get(entry.only_if_changed)
        if not command:
            return True
        state = self.root / "gates"
        ensure_private_directories((self.root, state))
        code = monitor_gate.check(state, entry.key, [command, "context"])
        if code != 0:
            return False
        monitor_gate.commit(state, entry.key)
        return True

    def _backup(self) -> str:
        try:
            create_backup(
                self.paths,
                destination=self.backup_dir,
                passphrase_file=self.backup_passphrase_file,
            )
        except (OSError, RuntimeError, ValueError, tarfile.TarError):
            return "failed"
        return "ok"

    def _start_self_improve(self) -> None:
        ensure_private_directories((self.root,))
        notes = self.paths.instance_dir / "memory"
        changed, _ = self_improve.changed_notes(self.root, notes)
        if not changed:
            return
        prompt = (
            "Nightly self-improvement. Read the notes listed below. Look for work "
            "that repeats, corrections from the owner, fixes and useful ways of "
            "working. Save lasting lessons in MEMORY.md or memory/. A repeatable "
            "task may become a draft in skill-drafts/, never an active skill. "
            "Only suggest a change the owner must decide on as a line "
            "`SUGGEST short-key: one sentence`.\n"
            + "\n".join(str(path.relative_to(self.paths.instance_dir)) for path in changed)
        )
        rejected = [
            key for key, status in suggestions.list_suggestions(self.root)
            if status == suggestions.STATUS_REJECTED
        ]
        if rejected:
            prompt += "\nAlready rejected, do not suggest again: " + ", ".join(rejected)
        stale = memory_age.scan_notes(notes, today=self.now().date())
        if stale:
            prompt += "\nThese lines may be out of date, check them:\n"
            prompt += memory_age.format_findings(stale[:20])
        prompt += f"\nAnswer exactly {SILENT_ANSWER} if the owner needs to hear nothing."
        self.start("self improvement", prompt, kind="run", self_improve=True)

    # -- delivery ------------------------------------------------------

    def pending_notifications(self) -> list[JobNotification]:
        self.run_due()
        jobs.check_jobs(self.root, stall_minutes=30)
        notices: list[JobNotification] = []
        data = self._load()
        stopped = data["meta"].get("stopped", "").split()
        told_stalls = data["meta"].get("told_stalls", "").split()
        problem = data["meta"].get("problem", "")
        if problem and problem != data["meta"].get("told"):
            what = problem.partition(":")[0]
            notices.append(
                JobNotification(
                    f"job:problem:{problem.replace(':', '_')}",
                    (
                        "The nightly backup failed. Try /check."
                        if what == "backup"
                        else "A scheduled job could not start. Try /check."
                    ),
                )
            )
        for job in jobs.list_jobs(self.root):
            state = job.get("state")
            if job["id"] in stopped and state != jobs.STATE_RUNNING:
                jobs.ack_job(self.root, job["id"])
                continue
            meta = self._meta(job)
            if state == jobs.STATE_RUNNING:
                # Offered until delivered, so quiet hours cannot swallow it.
                if "stalled" in job.get("reported", []) and job["id"] not in told_stalls:
                    notices.append(
                        JobNotification(
                            f"job:stall:{job['id']}",
                            f"The job “{job['name']}” has been quiet for a while.",
                        )
                    )
                continue
            answer = self._answer(job, meta)
            if state == jobs.STATE_DONE and answer in {"", SILENT_ANSWER}:
                jobs.ack_job(self.root, job["id"])
                continue
            if state != jobs.STATE_DONE:
                answer = f"The job “{job['name']}” failed. Try /check."
            # The owner asked for this answer, or chose this time for it, so
            # quiet hours do not hold it back. A late run or a failure can wait.
            asked = meta.get("kind") == "bg" or (
                state == jobs.STATE_DONE and bool(meta.get("on_time"))
            )
            urgent = "urgent" if asked else "run"
            notices.append(JobNotification(f"job:{urgent}:{job['id']}", answer))
        return notices

    def mark_sent(self, key: str) -> None:
        parts = key.split(":")
        if len(parts) == 3 and parts[1] == "problem":
            data = self._load()
            data["meta"]["told"] = parts[2].replace("_", ":")
            self._save(data)
        elif len(parts) == 3 and parts[1] == "stall":
            data = self._load()
            told = [*data["meta"].get("told_stalls", "").split(), parts[2]]
            data["meta"]["told_stalls"] = " ".join(told[-20:])
            self._save(data)
        elif len(parts) == 3:
            jobs.ack_job(self.root, parts[2])

    @staticmethod
    def _meta(job: Mapping[str, object]) -> dict[str, str]:
        try:
            value = json.loads(str(job.get("report") or "{}"))
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    def _answer(self, job: Mapping[str, object], meta: Mapping[str, str]) -> str:
        token = str(meta.get("token", ""))
        if not re.fullmatch(r"[a-z]+-[0-9a-f]{12}", token):
            return ""
        path = self.results / f"{token}.txt"
        try:
            text = path.read_text(encoding="utf-8")[:MAX_RESULT_CHARS]
        except OSError:
            return ""
        notepad = str(meta.get("notepad", ""))
        kept: list[str] = []
        for line in text.splitlines():
            note = _NOTE_RE.match(line.strip())
            if note and notepad:
                try:
                    job_notepad.set_value(self.root, notepad, note[1], note[2])
                except (ValueError, RuntimeError):
                    pass
                continue
            idea = _SUGGEST_RE.match(line.strip())
            if idea:
                try:
                    suggestions.add_suggestion(self.root, idea[1], idea[2])
                except (ValueError, RuntimeError):
                    continue
                line = f"{idea[2]} (/suggestions yes {idea[1]} / /suggestions no {idea[1]})"
            kept.append(line)
        return "\n".join(kept).strip()

    def describe(self) -> str:
        entries, rejected = self.entries()
        lines = [
            f"{job['name']}: {job.get('state')}" for job in jobs.list_jobs(self.root)
        ]
        head = "Jobs: " + (", ".join(lines) or "-")
        tail = f"Recurring jobs in schedule.md: {len(entries)}"
        if rejected:
            tail += f" ({len(rejected)} lines not understood)"
        return f"{head}\n{tail}"
