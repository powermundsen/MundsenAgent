"""Composition root for the local Mundsen Agent runtime."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from mundsen_agent import __version__
from mundsen_agent.assistant_commands import ChatCommands
from mundsen_agent.auth import authentication_status
from mundsen_agent.automations import Automations
from mundsen_agent.diagnostics import run_health_checks
from mundsen_agent.audit import AuditLogger
from mundsen_agent.bridge.attachments import AttachmentProcessor
from mundsen_agent.bridge.job_store import PersistentJobStore
from mundsen_agent.bridge.runtime import OffsetStore, TelegramBridge
from mundsen_agent.bridge.telegram_client import TelegramClient
from mundsen_agent.bridge.visualizations import VisualizationRenderer
from mundsen_agent.config import ConfigurationError, load_runtime_settings
from mundsen_agent.context import build_instance_context
from mundsen_agent.features import FeatureSet, parse_model_aliases
from mundsen_agent.instance import load_instance
from mundsen_agent.memory_search import render_memory_hits, search_memory
from mundsen_agent.module_system import ModuleManager
from mundsen_agent.onboarding import OnboardingRouter, OnboardingStore
from mundsen_agent.paths import MundsenAgentPaths
from mundsen_agent.quiet_hours import may_interrupt, parse_quiet_hours
from mundsen_agent.reminders import FOLLOW_UP_DAYS, ReminderEngine
from mundsen_agent.router.agents import ClaudeAdapter, CodexAdapter
from mundsen_agent.router.extra_agents import GrokAdapter, OllamaAdapter, grok_executable
from mundsen_agent.router.router import AgentRouter
from mundsen_agent.router.state import RouterStateStore
from mundsen_agent.skills import sync_skill_discovery
from mundsen_agent.updater import DEFAULT_REPOSITORY, UpdateNotificationEngine


def _positive_int(value: str, *, name: str, default: int) -> int:
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc
    if parsed < 10 or parsed > 7200:
        raise ConfigurationError(f"{name} must be between 10 and 7200")
    return parsed


def _bounded_int(
    value: str,
    *,
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc
    if parsed < minimum or parsed > maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}"
        )
    return parsed


def build_bridge(
    paths: MundsenAgentPaths,
    *,
    job_state: Path | None = None,
) -> TelegramBridge:
    if job_state is None:
        sync_skill_discovery(paths)
    instance = load_instance(paths.instance_dir / "instance.yaml")
    runtime = load_runtime_settings(
        paths,
        required_names=("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"),
    )
    try:
        chat_id = int(runtime.require("TELEGRAM_CHAT_ID"))
    except ValueError as exc:
        raise ConfigurationError("TELEGRAM_CHAT_ID must be an integer") from exc
    if chat_id == 0:
        raise ConfigurationError("TELEGRAM_CHAT_ID must not be zero")
    timeout = _positive_int(
        runtime.get("MUNDSEN_AGENT_TIMEOUT_SECONDS"),
        name="MUNDSEN_AGENT_TIMEOUT_SECONDS",
        default=900,
    )
    audit = AuditLogger(paths.audit_log_file)
    features = FeatureSet(paths, runtime)
    modules = ModuleManager(paths, runtime, instance)
    extended_commands = features.enabled("extended-commands")
    claude_model_aliases = (
        parse_model_aliases(
            runtime.get("MUNDSEN_CLAUDE_MODEL_ALIASES"),
            setting="MUNDSEN_CLAUDE_MODEL_ALIASES",
        )
        if extended_commands
        else {}
    )
    codex_model_aliases = (
        parse_model_aliases(
            runtime.get("MUNDSEN_CODEX_MODEL_ALIASES"),
            setting="MUNDSEN_CODEX_MODEL_ALIASES",
        )
        if extended_commands
        else {}
    )
    duplicate_aliases = sorted(
        set(claude_model_aliases) & set(codex_model_aliases)
    )
    if duplicate_aliases:
        raise ConfigurationError(
            "Claude and Codex model aliases overlap: "
            + ", ".join(duplicate_aliases)
        )
    if extended_commands and not claude_model_aliases:
        claude_model_aliases = {name: name for name in ("opus", "sonnet", "haiku")}
    extra_adapters: dict[str, Any] = {}
    if runtime.get("MUNDSEN_GROK") == "1":
        extra_adapters["grok"] = GrokAdapter(
            paths,
            executable=grok_executable(paths, runtime.get("MUNDSEN_GROK_COMMAND")),
            model=runtime.get("MUNDSEN_GROK_MODEL"),
            timeout_seconds=timeout,
        )
    if runtime.get("MUNDSEN_LOCAL_MODEL"):
        extra_adapters["local"] = OllamaAdapter(
            paths,
            model=runtime.get("MUNDSEN_LOCAL_MODEL"),
            timeout_seconds=timeout,
        )
    preferred = instance.preferred_agent
    if preferred == "auto":
        if authentication_status(paths, "claude").authenticated:
            preferred = "claude"
        elif authentication_status(paths, "codex").authenticated:
            preferred = "codex"
    quiet_hours = parse_quiet_hours(runtime.get("MUNDSEN_QUIET_HOURS"))
    reminders = ReminderEngine(
        reminders_file=paths.instance_dir / "reminders.md",
        state_file=paths.reminder_state_file,
        timezone=instance.timezone,
        language=instance.language,
        follow_ups=_bounded_int(
            runtime.get("MUNDSEN_REMINDER_FOLLOWUPS"),
            name="MUNDSEN_REMINDER_FOLLOWUPS",
            default=0,
            minimum=0,
            maximum=len(FOLLOW_UP_DAYS),
        ),
    )
    automations = Automations(
        paths,
        timezone=instance.timezone,
        language=instance.language,
        backup_at=runtime.get("MUNDSEN_BACKUP_AT", "03:30"),
        backup_dir=runtime.get("MUNDSEN_BACKUP_DIR"),
        backup_passphrase_file=runtime.get("MUNDSEN_BACKUP_PASSPHRASE_FILE"),
        self_improve_at=runtime.get("MUNDSEN_SELF_IMPROVE_AT"),
        connector_commands={
            name: command
            for name, command in (
                ("calendar", runtime.get("MUNDSEN_CALENDAR_COMMAND")),
                ("email", runtime.get("MUNDSEN_EMAIL_COMMAND")),
                ("smart-home", runtime.get("MUNDSEN_SMART_HOME_COMMAND")),
                ("observability", runtime.get("MUNDSEN_OBSERVABILITY_COMMAND")),
            )
            if command
        },
    )
    chat = ChatCommands(
        paths,
        automations,
        health=lambda: run_health_checks(paths),
        language=instance.language,
    )
    router = AgentRouter(
        extra_adapters=extra_adapters,
        claude=ClaudeAdapter(
            paths,
            model=runtime.get("MUNDSEN_CLAUDE_MODEL"),
            timeout_seconds=timeout,
        ),
        codex=CodexAdapter(
            paths,
            model=runtime.get("MUNDSEN_CODEX_MODEL"),
            reasoning_effort=runtime.get("MUNDSEN_CODEX_REASONING_EFFORT"),
            timeout_seconds=timeout,
        ),
        state_store=RouterStateStore(job_state or paths.router_state_file),
        audit=audit,
        preferred_agent=preferred,
        language=instance.language,
        context_provider=lambda message: _combined_context(
            paths,
            instance.timezone,
            modules,
            features,
            # The first conversation wraps each message in a long brief, and
            # there are no older notes to find yet.
            query="" if onboarding.active else message,
        ),
        local_commands={
            **chat.commands(),
            "/done": reminders.done,
            "/snooze": reminders.snooze,
        },
        extended_commands=extended_commands,
        version_text=f"Mundsen Agent {__version__}",
        claude_model_aliases=claude_model_aliases,
        codex_model_aliases=codex_model_aliases,
        circuit_breaker_threshold=(
            _bounded_int(
                runtime.get("MUNDSEN_CIRCUIT_BREAKER_THRESHOLD"),
                name="MUNDSEN_CIRCUIT_BREAKER_THRESHOLD",
                default=3,
                minimum=1,
                maximum=20,
            )
            if features.enabled("circuit-breaker")
            else 0
        ),
        circuit_breaker_cooldown_seconds=(
            _positive_int(
                runtime.get("MUNDSEN_CIRCUIT_BREAKER_COOLDOWN_SECONDS"),
                name="MUNDSEN_CIRCUIT_BREAKER_COOLDOWN_SECONDS",
                default=300,
            )
            if features.enabled("circuit-breaker")
            else 300
        ),
    )
    router.on_stop = automations.stop_all
    onboarding = OnboardingRouter(
        inner=router,
        store=OnboardingStore(paths.onboarding_state_file),
        settings=instance,
    )
    if job_state is not None:
        router.handover_file = job_state.with_suffix(".handover")
    updates = UpdateNotificationEngine(
        state_file=paths.update_state_file,
        repository=runtime.get("MUNDSEN_UPDATE_REPOSITORY") or DEFAULT_REPOSITORY,
        current_version=__version__,
        token=runtime.get("MUNDSEN_GITHUB_TOKEN"),
        enabled=runtime.get("MUNDSEN_UPDATE_CHECK", "1") != "0",
        language=instance.language,
    )
    client = TelegramClient(runtime.require("TELEGRAM_BOT_TOKEN"))
    attachment_processor = (
        AttachmentProcessor(
            client=client,
            paths=paths,
            transcribe_command=(
                runtime.get("MUNDSEN_TRANSCRIBE_COMMAND")
                if features.enabled("local-transcription")
                else ""
            ),
            maximum_bytes=_bounded_int(
                runtime.get("MUNDSEN_ATTACHMENT_MAX_BYTES"),
                name="MUNDSEN_ATTACHMENT_MAX_BYTES",
                default=8 * 1024 * 1024,
                minimum=1024,
                maximum=8 * 1024 * 1024,
            ),
        )
        if features.enabled("attachments")
        else None
    )
    visualization_renderer = (
        VisualizationRenderer(
            paths,
            language=instance.language,
            mermaid_render_command=runtime.get("MUNDSEN_MERMAID_RENDER_COMMAND"),
        )
        if features.enabled("inline-visualizations")
        else None
    )
    return TelegramBridge(
        client=client,
        router=router if job_state is not None else onboarding,
        allowed_chat_id=chat_id,
        offset_store=OffsetStore(paths.telegram_offset_file),
        audit=audit,
        language=instance.language,
        opening_message=onboarding.open_conversation,
        opening_delivered=onboarding.mark_opening_sent,
        job_store=PersistentJobStore(paths.queue_dir),
        scheduled_notifications=lambda: _collect_notifications(
            (
                reminders.pending,
                updates.pending,
                modules.pending_notifications,
                automations.pending_notifications,
            ),
            audit,
        ),
        hold_notification=lambda key: (
            not may_interrupt(key)
            and quiet_hours.active(datetime.now(ZoneInfo(instance.timezone)))
        ),
        scheduled_delivered=lambda key: (
            reminders.mark_sent(key)
            if key.startswith("reminder:")
            else updates.mark_sent(key)
            if key.startswith("update:")
            else automations.mark_sent(key)
            if key.startswith("job:")
            else modules.mark_notification_sent(key)
        ),
        attachment_processor=attachment_processor,
        visualization_renderer=visualization_renderer,
        live_progress=features.enabled("live-progress"),
        progress_interval_seconds=(
            _bounded_int(
                runtime.get("MUNDSEN_PROGRESS_INTERVAL_SECONDS"),
                name="MUNDSEN_PROGRESS_INTERVAL_SECONDS",
                default=45,
                minimum=10,
                maximum=300,
            )
            if features.enabled("live-progress")
            else 45
        ),
    )


def _collect_notifications(
    sources: Sequence[Callable[[], Sequence[Any]]],
    audit: AuditLogger,
) -> list[Any]:
    """Ask every source, so one that fails cannot silence the others."""

    notifications: list[Any] = []
    for source in sources:
        try:
            notifications.extend(source())
        except Exception:
            audit.emit(
                "scheduler",
                "check_failed",
                error_category="local_state_error",
                success=False,
            )
    return notifications


def _combined_context(
    paths: MundsenAgentPaths,
    timezone: str,
    modules: ModuleManager,
    features: FeatureSet,
    *,
    query: str = "",
) -> str:
    base = build_instance_context(
        paths,
        timezone=timezone,
        extra_files=features.context_files(),
    )
    sections = [base, _setup_status(features, modules)]
    if query and features.enabled("memory-search"):
        sections.append(
            render_memory_hits(search_memory(paths, query, already_visible=base))
        )
    extension = modules.context()
    if extension:
        sections.append(
            "<mundsen_agent_module_context>\n"
            f"{extension}\n"
            "</mundsen_agent_module_context>"
        )
    return "\n\n".join(section for section in sections if section)


def _setup_status(features: FeatureSet, modules: ModuleManager) -> str:
    """Tell the agent what is switched on, so it does not promise the rest."""

    return (
        "<mundsen_agent_setup>\n"
        f"Optional features on: {', '.join(features.enabled_names) or 'none'}\n"
        f"Modules on: {', '.join(modules.enabled_names) or 'none'}\n"
        "Anything else is off or not built. Say so instead of implying it works.\n"
        "</mundsen_agent_setup>"
    )
