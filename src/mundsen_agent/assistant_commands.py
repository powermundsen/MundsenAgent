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
    default_timezone,
    detect_private_chat_id,
    set_runtime_value,
)
from mundsen_agent.self_improve import commit as commit_self_improve
from mundsen_agent.skill_scan import scan_skill
from mundsen_agent.skills import sync_skill_discovery

CONNECTORS = {
    "calendar": (
        "calendar_ics",
        "Connect your calendar",
        "Paste the secret ICS link (iCal address) of your calendar.",
        (("url", "ICS link", True),),
    ),
    "email": (
        "mail_imap",
        "Connect e-mail (reads only subject and sender)",
        "Use a separate app password, never your main password. Gmail server: imap.gmail.com.",
        (("host", "IMAP server", False), ("user", "E-mail address", False),
         ("password", "App password", True)),
    ),
}
MODULE_OF = {"calendar": ("calendar", "CALENDAR"), "email": ("email", "EMAIL")}


def add_parsers(subparsers: argparse._SubParsersAction) -> None:
    create = subparsers.add_parser("init-instance", help="create the personal files without prompts")
    create.add_argument("--name", default="Mundsen")
    create.add_argument("--language", default="en")
    create.add_argument("--timezone", default="", help="empty for this computer's")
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

    telegram = subparsers.add_parser(
        "telegram-connect", help="connect a bot through a local web form"
    )
    telegram.add_argument(
        "--replace", action="store_true", help="use a new token or another bot"
    )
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
        1, args.name, args.language, args.timezone or default_timezone(), args.tone,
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
    print(f"Created {paths.instance_dir} ({settings.language}, {settings.timezone})")
    return 0


def telegram_connect(paths: MundsenAgentPaths, *, replace: bool = False) -> int:
    if paths.secrets_file.exists() and not replace:
        print("Telegram is already connected. Use --replace for a new token or bot.")
        return 0
    found: dict[str, str] = {}
    code = secrets.token_hex(4)

    def check(values: dict[str, str]) -> str:
        # People often paste BotFather's whole message, not only the token.
        token = re.search(r"\d{6,12}:[A-Za-z0-9_-]{20,}", values["token"])
        if token is None:
            return (
                "That does not look like a token. It is one line from BotFather with "
                "digits, a colon and many letters."
            )
        try:
            bot = TelegramClient(token[0]).get_me()
        except TelegramError as exc:
            if exc.http_status in {401, 404}:
                return "Telegram did not accept the token. Copy it from BotFather once more."
            return "Could not reach Telegram. Check the internet connection and try again."
        name = str(bot.get("username") or "")
        found["bot"] = name if re.fullmatch(r"[A-Za-z0-9_]{3,64}", name) else ""
        found["token"] = token[0]
        return ""

    def next_step() -> tuple[str, str]:
        link = f"https://t.me/{found['bot']}?start={code}" if found["bot"] else "https://t.me"
        bot = f"@{found['bot']}" if found["bot"] else "your new bot"
        return (
            f"Almost done. Open {bot} in Telegram and send it this message: "
            f"/start {code} (or open the link below on a device with Telegram and "
            "press Start). Then you can close this page.",
            link,
        )

    local_form.ask(
        "Connect Telegram",
        "Open @BotFather in Telegram, send /newbot, answer its questions and paste the token here.",
        (("token", "Bot token", True),),
        validate=check,
        finish=next_step,
    )
    bot = f"@{found['bot']}" if found["bot"] else "your bot"
    print(f"Now send this message to {bot} in Telegram: /start {code}", flush=True)
    client = TelegramClient(found["token"])
    deadline = time.monotonic() + 600

    def wait(_: str) -> str:
        if time.monotonic() > deadline:
            raise ValueError("no message arrived in time")
        time.sleep(3)
        return ""

    chat_id = detect_private_chat_id(client, pairing_code=code, attempts=400, wait_for_user=wait)
    configure_telegram(paths, token=found["token"], chat_id=chat_id, overwrite=replace)
    print("Telegram is connected.")
    if replace:
        # Message numbers belong to one bot. Those of the old one would make
        # the bridge wait for numbers a new bot never reaches.
        paths.telegram_offset_file.unlink(missing_ok=True)
        print("Restart the service to start using it.")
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
            return "The connection did not work. Check the values and try again."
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
    print("Connected. Restart the service to start using it.")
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
    ) -> None:
        self.paths = paths
        self.automations = automations
        self.health = health

    def commands(self) -> dict:
        return {
            "/help": self.help,
            "/background": self.background,
            "/bakgrunn": self.background,
            "/jobs": self.jobs,
            "/jobber": self.jobs,
            "/check": self.check,
            "/sjekk": self.check,
            "/backup": self.backup,
            "/skill": self.skill,
            "/suggestions": self.suggest,
            "/forslag": self.suggest,
        }

    def help(self, _: str) -> str:
        return (
            "/new new conversation, /kill stop the job, /stop emergency stop\n"
            "/claude /codex /grok /local /auto choose engine, /models, /status\n"
            "/background <task> and /jobs for long tasks\n"
            "/done and /snooze for reminders\n"
            "/check system check, /backup, /skill <name>, /suggestions"
        )

    def background(self, argument: str) -> str:
        if not argument.strip():
            return "Write the task after /background."
        try:
            self.automations.background(argument.strip())
        except (jobs.JobsError, OSError):
            return "Could not start the job. Three may already be running."
        return "Started in the background. The answer arrives here."

    def jobs(self, argument: str) -> str:
        return self.automations.describe()

    def check(self, _: str) -> str:
        results = self.health()
        bad = [f"{item.name}: {item.detail}" for item in results if not item.ok]
        if not bad:
            return "System check: all good."
        return "System check found:\n" + "\n".join(bad)

    def backup(self, _: str) -> str:
        result = self.automations._backup()
        if result == "ok":
            return "Backup created."
        return "The backup failed."

    def skill(self, argument: str) -> str:
        drafts = self.paths.instance_dir / "skill-drafts"
        name = argument.strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
            waiting = sorted(p.name for p in drafts.iterdir() if p.is_dir()) if drafts.is_dir() else []
            return "Drafts waiting: " + (", ".join(waiting) or "-")
        source = drafts / name
        target = self.paths.instance_dir / "skills" / name
        if not source.is_dir() or target.exists():
            return "No new draft with that name."
        blocked, warned = scan_skill(source)
        if blocked:
            return "Not switched on: " + ", ".join(blocked)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        shutil.move(str(source), str(target))
        try:
            sync_skill_discovery(self.paths)
        except (RuntimeError, OSError):
            shutil.move(str(target), str(source))
            return "The name is taken. Not switched on."
        note = f" ({', '.join(warned)})" if warned else ""
        return f"Skill {name} is on.{note}"

    def suggest(self, argument: str) -> str:
        parts = argument.split()
        root = self.automations.root
        ensure_private_directories((root,))
        if len(parts) == 2 and parts[0] in {"yes", "no", "ja", "nei"}:
            accept = parts[0] in {"yes", "ja"}
            action = (
                suggestions.accept_suggestion if accept
                else suggestions.reject_suggestion
            )
            try:
                status = action(root, parts[1])
            except (ValueError, RuntimeError, KeyError):
                return "No such suggestion."
            if accept and status == suggestions.STATUS_REJECTED:
                return "It was rejected before and stays rejected."
            return "Noted."
        rows = suggestions.list_suggestions(root)
        return "\n".join(f"{key}: {status}" for key, status in rows) or "No suggestions."
