"""Command-line and Telegram actions that tie the optional parts together."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mundsen_agent import jobs, local_form, suggestions
from mundsen_agent.automations import Automations
from mundsen_agent.backup import create_backup, restore_backup
from mundsen_agent.bridge.telegram_client import TelegramClient, TelegramError
from mundsen_agent.config import load_runtime_settings
from mundsen_agent.instance import InstanceSettings, load_instance
from mundsen_agent.paths import MundsenAgentPaths, ensure_private_directories
from mundsen_agent.setup import (
    configure_telegram,
    create_instance,
    detect_private_chat_id,
    set_runtime_value,
)
from mundsen_agent.self_improve import commit as commit_self_improve
from mundsen_agent.skill_scan import scan_skill
from mundsen_agent.skills import sync_skill_discovery

CONNECTORS = {
    "calendar": (
        "calendar_ics",
        "Koble til kalenderen",
        "Lim inn den hemmelige ICS-lenken (iCal-adressen) til kalenderen din.",
        (("url", "ICS-lenke", True),),
    ),
    "email": (
        "mail_imap",
        "Koble til e-post (kun lesing av emne og avsender)",
        "Bruk et eget app-passord, aldri hovedpassordet. Gmail-tjener: imap.gmail.com.",
        (("host", "IMAP-tjener", False), ("user", "E-postadresse", False),
         ("password", "App-passord", True)),
    ),
}
MODULE_OF = {"calendar": ("calendar", "CALENDAR"), "email": ("email", "EMAIL")}


def add_parsers(subparsers: argparse._SubParsersAction) -> None:
    create = subparsers.add_parser("init-instance", help="create the personal files without prompts")
    create.add_argument("--name", default="Mundsen")
    create.add_argument("--language", default="nb")
    create.add_argument("--timezone", default="Europe/Oslo")
    create.add_argument("--tone", default="natural and concise")
    create.add_argument("--technical-level", default="general")
    create.add_argument("--quiet-hours", default="22-08")
    create.add_argument(
        "--features",
        default="live-progress,extended-commands,circuit-breaker,memory-search,attachments",
    )
    create.add_argument("--morning-brief", default="", help="HH:MM, empty for none")
    create.add_argument("--weekly-summary", default="", help="HH:MM on Sundays")
    create.add_argument("--self-improve", default="", help="HH:MM, empty for none")

    subparsers.add_parser("telegram-connect", help="connect a bot through a local web form")
    connect = subparsers.add_parser("connect", help="connect calendar or e-mail")
    connect.add_argument("what", choices=tuple(CONNECTORS))
    backup = subparsers.add_parser("backup", help="back up or restore the instance")
    backup.add_argument("action", choices=("create", "restore"))
    backup.add_argument("archive", nargs="?", default="")
    backup.add_argument("destination", nargs="?", default="")
    job = subparsers.add_parser("job-run", help=argparse.SUPPRESS)
    job.add_argument("--prompt", required=True)
    job.add_argument("--out", required=True)
    job.add_argument("--commit-self-improve", action="store_true")


def init_instance(paths: MundsenAgentPaths, args: argparse.Namespace) -> int:
    if (paths.instance_dir / "instance.yaml").exists():
        print("The instance already exists. Nothing was changed.")
        return 0
    settings = InstanceSettings(
        1, args.name, args.language, args.timezone, args.tone,
        args.technical_level, "auto",
    )
    choices = {
        "MUNDSEN_FEATURES": args.features,
        "MUNDSEN_QUIET_HOURS": args.quiet_hours,
        "MUNDSEN_REMINDER_FOLLOWUPS": "2",
        "MUNDSEN_SELF_IMPROVE_AT": args.self_improve,
    }
    for value in (args.morning_brief, args.weekly_summary):
        if value and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", value):
            raise ValueError("times are written HH:MM")
    create_instance(paths, settings, choices=choices)
    lines = []
    if args.morning_brief:
        lines.append(f"{args.morning_brief} | daily | Use the morning-brief skill.")
    if args.weekly_summary:
        lines.append(f"{args.weekly_summary} | sun | Use the weekly-review skill.")
    if lines:
        with (paths.instance_dir / "schedule.md").open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    print(f"Created {paths.instance_dir}")
    return 0


def telegram_connect(paths: MundsenAgentPaths) -> int:
    if paths.secrets_file.exists():
        print("Telegram is already connected.")
        return 0
    found: dict[str, str] = {}

    def check(values: dict[str, str]) -> str:
        try:
            TelegramClient(values["token"]).get_me()
        except (ValueError, TelegramError):
            return "Telegram godtok ikke tokenet. Kopier hele linjen fra BotFather."
        found["token"] = values["token"]
        return ""

    local_form.ask(
        "Koble til Telegram",
        "Åpne @BotFather i Telegram, send /newbot, følg spørsmålene og lim inn tokenet her.",
        (("token", "Bot-token", True),),
        validate=check,
    )
    code = secrets.token_hex(4)
    print(f"Send nå denne meldingen til boten din i Telegram: /start {code}", flush=True)
    client = TelegramClient(found["token"])
    deadline = time.monotonic() + 600

    def wait(_: str) -> str:
        if time.monotonic() > deadline:
            raise ValueError("no message arrived in time")
        time.sleep(3)
        return ""

    chat_id = detect_private_chat_id(client, pairing_code=code, attempts=400, wait_for_user=wait)
    configure_telegram(paths, token=found["token"], chat_id=chat_id)
    print("Telegram er koblet til.")
    return 0


def connect(paths: MundsenAgentPaths, what: str) -> int:
    module, title, intro, fields = CONNECTORS[what]
    folder = paths.config_dir / "connectors"
    ensure_private_directories((folder,))
    settings = load_instance(paths.instance_dir / "instance.yaml")
    config = folder / f"{what}.json"
    program = folder / what
    source = paths.current_release / "src"
    if not source.is_dir():
        source = Path(__file__).resolve().parents[1]

    def save(values: dict[str, str]) -> str:
        values["timezone"] = settings.timezone
        descriptor, temporary = tempfile.mkstemp(dir=folder)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(values, handle)
        # Tried on the side, so a mistake cannot break a connection that works.
        check = subprocess.run(
            [sys.executable, "-m", f"mundsen_agent.connectors.{module}", temporary, "health"],
            capture_output=True,
            check=False,
            timeout=60,
            env={**os.environ, "PYTHONPATH": str(source)},
        )
        if check.returncode != 0:
            os.unlink(temporary)
            return "Tilkoblingen virket ikke. Sjekk verdiene og prøv igjen."
        os.replace(temporary, config)
        program.write_text(
            "#!/bin/sh\n"
            f"PYTHONPATH={shlex.quote(str(source))} PYTHONDONTWRITEBYTECODE=1 "
            f"exec {shlex.quote(sys.executable)} -m mundsen_agent.connectors.{module} "
            f"{shlex.quote(str(config))} \"$@\"\n",
            encoding="utf-8",
        )
        program.chmod(0o700)
        return ""

    local_form.ask(title, intro, fields, validate=save)
    slot, name = MODULE_OF[what]
    runtime = load_runtime_settings(paths)
    modules = [m for m in runtime.get("MUNDSEN_MODULES").split(",") if m.strip()]
    if slot not in modules:
        modules.append(slot)
    set_runtime_value(paths, "MUNDSEN_MODULES", ",".join(modules))
    set_runtime_value(paths, f"MUNDSEN_{name}_COMMAND", str(program))
    print("Tilkoblet. Start tjenesten på nytt for at det skal tas i bruk.")
    return 0


def backup(paths: MundsenAgentPaths, args: argparse.Namespace) -> int:
    runtime = load_runtime_settings(paths)
    passphrase = runtime.get("MUNDSEN_BACKUP_PASSPHRASE_FILE")
    if args.action == "create":
        print(create_backup(
            paths,
            destination=runtime.get("MUNDSEN_BACKUP_DIR"),
            passphrase_file=passphrase,
        ))
        return 0
    if not args.archive or not args.destination:
        raise ValueError("backup restore needs the archive and an empty folder")
    print(restore_backup(
        Path(args.archive), Path(args.destination), passphrase_file=passphrase
    ))
    return 0


class ChatCommands:
    """Local Telegram commands. They never call a provider."""

    def __init__(
        self,
        paths: MundsenAgentPaths,
        automations: Automations,
        *,
        health,
        language: str = "nb",
    ) -> None:
        self.paths = paths
        self.automations = automations
        self.health = health
        self.language = language

    def commands(self) -> dict:
        return {
            "/help": self.help,
            "/bakgrunn": self.background,
            "/background": self.background,
            "/jobber": self.jobs,
            "/jobs": self.jobs,
            "/sjekk": self.check,
            "/check": self.check,
            "/backup": self.backup,
            "/skill": self.skill,
            "/forslag": self.suggest,
        }

    def _text(self, norwegian: str, english: str) -> str:
        return english if self.language.lower().startswith("en") else norwegian

    def help(self, _: str) -> str:
        return self._text(
            "/new ny samtale, /kill stopp jobben, /stop nødstopp\n"
            "/claude /codex /grok /lokal /auto velg motor, /models modeller, /status\n"
            "/bakgrunn <oppgave> og /jobber for lange oppgaver\n"
            "/done og /snooze for påminnelser\n"
            "/sjekk systemsjekk, /backup sikkerhetskopi, /skill <navn>, /forslag",
            "/new new conversation, /kill stop the job, /stop emergency stop\n"
            "/claude /codex /grok /lokal /auto choose engine, /models, /status\n"
            "/background <task> and /jobs for long tasks\n"
            "/done and /snooze for reminders\n"
            "/check system check, /backup, /skill <name>, /forslag",
        )

    def background(self, argument: str) -> str:
        if not argument.strip():
            return self._text("Skriv oppgaven etter /bakgrunn.", "Write the task after /background.")
        try:
            self.automations.background(argument.strip())
        except (jobs.JobsError, OSError):
            return self._text(
                "Fikk ikke startet jobben. Kanskje tre kjører allerede.",
                "Could not start the job. Three may already be running.",
            )
        return self._text(
            "Startet i bakgrunnen. Du får svaret her når den er ferdig.",
            "Started in the background. The answer arrives here.",
        )

    def jobs(self, argument: str) -> str:
        return self.automations.describe()

    def check(self, _: str) -> str:
        results = self.health()
        bad = [f"{item.name}: {item.detail}" for item in results if not item.ok]
        if not bad:
            return self._text("Systemsjekk: alt virker.", "System check: all good.")
        return self._text("Systemsjekk fant:\n", "System check found:\n") + "\n".join(bad)

    def backup(self, _: str) -> str:
        result = self.automations._backup()
        if result == "ok":
            return self._text("Sikkerhetskopi laget.", "Backup created.")
        return self._text("Sikkerhetskopien feilet.", "The backup failed.")

    def skill(self, argument: str) -> str:
        drafts = self.paths.instance_dir / "skill-drafts"
        name = argument.strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
            waiting = sorted(p.name for p in drafts.iterdir() if p.is_dir()) if drafts.is_dir() else []
            return self._text("Utkast som venter: ", "Drafts waiting: ") + (", ".join(waiting) or "-")
        source = drafts / name
        target = self.paths.instance_dir / "skills" / name
        if not source.is_dir() or target.exists():
            return self._text("Fant ikke et nytt utkast med det navnet.", "No new draft with that name.")
        blocked, warned = scan_skill(source)
        if blocked:
            return self._text("Ikke slått på: ", "Not switched on: ") + ", ".join(blocked)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        shutil.move(str(source), str(target))
        try:
            sync_skill_discovery(self.paths)
        except (RuntimeError, OSError):
            shutil.move(str(target), str(source))
            return self._text("Navnet er opptatt. Ikke slått på.", "The name is taken.")
        note = f" ({', '.join(warned)})" if warned else ""
        return self._text(f"Skillen {name} er på.{note}", f"Skill {name} is on.{note}")

    def suggest(self, argument: str) -> str:
        parts = argument.split()
        root = self.automations.root
        ensure_private_directories((root,))
        if len(parts) == 2 and parts[0] in {"ja", "nei", "yes", "no"}:
            action = (
                suggestions.accept_suggestion if parts[0] in {"ja", "yes"}
                else suggestions.reject_suggestion
            )
            try:
                action(root, parts[1])
            except (ValueError, RuntimeError, KeyError):
                return self._text("Fant ikke forslaget.", "No such suggestion.")
            return self._text("Notert.", "Noted.")
        rows = suggestions.list_suggestions(root)
        return "\n".join(f"{key}: {status}" for key, status in rows) or self._text(
            "Ingen forslag.", "No suggestions."
        )
