"""Minimal dual-agent orchestration with explicit modes and safe fallback."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import os
from threading import Event, RLock
import re
import time
from dataclasses import replace
from typing import Protocol

from mundsen_agent.audit import AuditLogger
from mundsen_agent.router.models import AgentResponse, RouterMode, RouterState
from mundsen_agent.router.state import RouterStateStore


class AgentAdapter(Protocol):
    name: str

    def call(
        self,
        message: str,
        *,
        session_id: str = "",
        cancel_event: Event | None = None,
    ) -> AgentResponse: ...


def _user_error(category: str, language: str) -> str:
    norwegian = not language.lower().startswith("en")
    messages = {
        "cancelled": (
            "Jobben ble stoppet."
            if norwegian
            else "The active job was stopped."
        ),
        "timeout": (
            "Agenten brukte for lang tid. Prøv igjen."
            if norwegian
            else "The agent timed out. Please try again."
        ),
        "auth": (
            "Agenten må logges inn på nytt. Kjør `mundsen-agent auth all` lokalt."
            if norwegian
            else "The agent must sign in again. Run `mundsen-agent auth all` locally."
        ),
        "cli_outdated": (
            "Agentprogrammet er for gammelt for den trygge verktøygrensen og "
            "må oppdateres lokalt."
            if norwegian
            else "The agent program is too old for the safe tool boundary and "
            "must be updated locally."
        ),
        "binary_missing": (
            "En agent mangler. Kjør Mundsen Agent-installeren på nytt lokalt."
            if norwegian
            else "An agent is missing. Run the Mundsen Agent installer again locally."
        ),
    }
    return messages.get(
        category,
        (
            "Det oppsto en teknisk agentfeil. Detaljene er logget lokalt."
            if norwegian
            else "A technical agent error occurred. Details were logged locally."
        ),
    )


HANDOVER_TURNS = 6
HANDOVER_CHARS = 700
SUBSCRIPTION_AGENTS = ("claude", "codex", "grok")
AGENT_NAMES = {"claude": "Claude", "codex": "Codex", "grok": "Grok", "local": "lokal modell"}
DISTILL_PROMPT = (
    "The conversation is about to be reset. Save what must survive to MEMORY.md, "
    "memory/user_profile.md, memory/open-threads.md, reminders.md and today's log. "
    "Only save what is new and true. Then answer with the single word OK."
)


class AgentRouter:
    def __init__(
        self,
        *,
        claude: AgentAdapter,
        codex: AgentAdapter,
        extra_adapters: Mapping[str, AgentAdapter] | None = None,
        state_store: RouterStateStore,
        audit: AuditLogger,
        preferred_agent: str = "auto",
        language: str = "nb",
        context_provider: Callable[[str], str] | None = None,
        local_commands: Mapping[str, Callable[[str], str]] | None = None,
        extended_commands: bool = False,
        version_text: str = "",
        claude_model_aliases: dict[str, str] | None = None,
        codex_model_aliases: dict[str, str] | None = None,
        circuit_breaker_threshold: int = 0,
        circuit_breaker_cooldown_seconds: int = 300,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.adapters = {"claude": claude, "codex": codex, **(extra_adapters or {})}
        self.handover_file = state_store.path.with_name("handover.json")
        self.state_store = state_store
        self.audit = audit
        self.language = language
        self.context_provider = context_provider
        self.local_commands = dict(local_commands or {})
        self.extended_commands = extended_commands
        self.version_text = version_text.strip()
        self.claude_model_aliases = dict(claude_model_aliases or {})
        self.codex_model_aliases = dict(codex_model_aliases or {})
        self.circuit_breaker_threshold = max(circuit_breaker_threshold, 0)
        self.circuit_breaker_cooldown_seconds = max(
            circuit_breaker_cooldown_seconds,
            1,
        )
        self.monotonic = monotonic
        self.on_stop: Callable[[], None] | None = None
        self._failure_counts = {name: 0 for name in self.adapters}
        self._open_until = {name: 0.0 for name in self.adapters}
        self._lock = RLock()
        self.state = state_store.load()
        if self.state.claude_model:
            self._configure_adapter("claude", model=self.state.claude_model)
        if self.state.codex_model:
            self._configure_adapter("codex", model=self.state.codex_model)
        if self.state.claude_effort:
            self._configure_adapter("claude", effort=self.state.claude_effort)
        if self.state.codex_reasoning_effort:
            self._configure_adapter(
                "codex",
                reasoning=self.state.codex_reasoning_effort,
            )
        if preferred_agent in {"claude", "codex"}:
            self.preferred_agent = preferred_agent
        else:
            self.preferred_agent = "claude"

    def handle_command(self, message: str) -> str | None:
        parts = message.strip().split(maxsplit=1)
        if not parts:
            return None
        command = parts[0].lower()
        if command in self.local_commands:
            return self.local_commands[command](parts[1] if len(parts) == 2 else "")
        with self._lock:
            if command == "/stop" and self.on_stop is not None:
                self.on_stop()
            if command in {"/new", "/stop"}:
                self.state.claude_session_id = ""
                self.state.codex_session_id = ""
                self.state.grok_session_id = ""
                self.state.last_error_category = ""
                self.handover_file.unlink(missing_ok=True)
                self.state_store.save(self.state)
                self.audit.emit(
                    "router",
                    "sessions_closed" if command == "/stop" else "session_reset",
                    success=True,
                )
                if command == "/stop":
                    return self._text(
                        "Alle agentsesjoner er lukket.",
                        "All agent sessions are closed.",
                    )
                return self._text("Ny samtale startet.", "New conversation started.")
            if command in {"/auto", "/claude", "/codex", "/grok", "/lokal", "/local"} or (
                self.extended_commands and command == "/gpt"
            ):
                mode_name = {"/gpt": "codex", "/lokal": "local"}.get(command, command[1:])
                if mode_name != "auto" and mode_name not in self.adapters:
                    return self._text(
                        f"{AGENT_NAMES[mode_name].capitalize()} er ikke satt opp.",
                        f"{mode_name} is not set up.",
                    )
                self.state.mode = RouterMode(mode_name)
                self.state_store.save(self.state)
                self.audit.emit(
                    "router",
                    "mode_changed",
                    mode=self.state.mode.value,
                    success=True,
                )
                return self._text(
                    f"Agentmodus: {self.state.mode.value}.",
                    f"Agent mode: {self.state.mode.value}.",
                )
            if command == "/status":
                extra = ""
                if self.extended_commands:
                    selected = []
                    if self.state.claude_model:
                        selected.append(f"Claude: {self.state.claude_model}")
                    if self.state.codex_model:
                        selected.append(f"Codex: {self.state.codex_model}")
                    if self.state.codex_reasoning_effort:
                        selected.append(
                            f"reasoning: {self.state.codex_reasoning_effort}"
                        )
                    open_agents = self._open_agents()
                    if open_agents:
                        selected.append(f"circuit open: {', '.join(open_agents)}")
                    if selected:
                        extra = " " + "; ".join(selected) + "."
                return self._text(
                    (
                        f"Modus: {self.state.mode.value}. "
                        f"Siste agent: {self.state.last_agent or 'ingen'}."
                        f"{extra}"
                    ),
                    (
                        f"Mode: {self.state.mode.value}. "
                        f"Last agent: {self.state.last_agent or 'none'}."
                        f"{extra}"
                    ),
                )
            if not self.extended_commands:
                return None
            if command == "/version":
                return self.version_text or self._text(
                    "Versjonsinformasjon er ikke tilgjengelig.",
                    "Version information is unavailable.",
                )
            if command == "/models":
                aliases = [
                    *(f"/{name} (Claude)" for name in sorted(self.claude_model_aliases)),
                    *(f"/{name} (Codex)" for name in sorted(self.codex_model_aliases)),
                ]
                reasoning = "/think minimal|low|medium|high|xhigh"
                return self._text("Tilgjengelig: ", "Available: ") + ", ".join(
                    [*aliases, reasoning]
                )
            if command == "/rollback":
                reference = parts[1].strip() if len(parts) == 2 else ""
                if reference and not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", reference):
                    return self._text(
                        "Ugyldig versjonsreferanse.",
                        "Invalid version reference.",
                    )
                suffix = f" {reference}" if reference else ""
                return self._text(
                    (
                        "Rollback kjøres ikke fra Telegram. Kontroller health og kjør "
                        f"`mundsen-agent rollback{suffix}` lokalt etter godkjenning."
                    ),
                    (
                        "Rollback is not run from Telegram. Check health and run "
                        f"`mundsen-agent rollback{suffix}` locally after approval."
                    ),
                )
            alias = command[1:]
            if alias.startswith("claude-") and alias[7:] in {"low", "medium", "high", "xhigh", "max"}:
                self._configure_adapter("claude", effort=alias[7:])
                self.state.mode = RouterMode.CLAUDE
                self.state.claude_effort = alias[7:]
                self.state_store.save(self.state)
                return self._text(f"Claude, nivå {alias[7:]}.", f"Claude, effort {alias[7:]}.")
            if alias in self.claude_model_aliases:
                model = self.claude_model_aliases[alias]
                self._configure_adapter("claude", model=model)
                self.state.mode = RouterMode.CLAUDE
                self.state.claude_model = model
                self.state.claude_session_id = ""
                self.state_store.save(self.state)
                return self._text(
                    f"Claude-modell: {alias}.",
                    f"Claude model: {alias}.",
                )
            if alias in self.codex_model_aliases:
                model = self.codex_model_aliases[alias]
                self._configure_adapter("codex", model=model)
                self.state.mode = RouterMode.CODEX
                self.state.codex_model = model
                self.state.codex_session_id = ""
                self.state_store.save(self.state)
                return self._text(
                    f"Codex-modell: {alias}.",
                    f"Codex model: {alias}.",
                )
            reasoning = self._reasoning_command(parts)
            if reasoning:
                self._configure_adapter("codex", reasoning=reasoning)
                self.state.mode = RouterMode.CODEX
                self.state.codex_reasoning_effort = reasoning
                self.state.codex_session_id = ""
                self.state_store.save(self.state)
                return self._text(
                    f"Codex reasoning: {reasoning}.",
                    f"Codex reasoning: {reasoning}.",
                )
        return None

    def route(
        self,
        message: str,
        *,
        cancel_event: Event | None = None,
    ) -> AgentResponse:
        if message.strip().lower() == "/new":
            self._distill(cancel_event)
        command_response = self.handle_command(message)
        if command_response is not None:
            return AgentResponse(
                text=command_response,
                agent="router",
                success=True,
            )
        with self._lock:
            routed_message = message
            if self.context_provider is not None:
                context = self.context_provider(message).strip()
                if context:
                    routed_message = f"{context}\n\n<owner_message>\n{message}\n</owner_message>"
            mode = self.state.mode
            one_shot_agent = (
                "claude"
                if self.extended_commands
                and message.strip().split(maxsplit=1)[0].lower() == "/powerup"
                else ""
            )
            if one_shot_agent:
                order = [one_shot_agent]
            elif mode == RouterMode.AUTO:
                order = self._fallback_order(self.preferred_agent)
                available = [name for name in order if not self._circuit_open(name)]
                if available:
                    order = available
            elif mode.value not in self.adapters:
                order = self._fallback_order(self.preferred_agent)
            else:
                order = [mode.value]

            history = self._history()
            previous = self.state.last_agent
            last_response: AgentResponse | None = None
            attempt = 0
            while attempt < len(order):
                name = order[attempt]
                attempt += 1
                session_id = self._session(name)
                prompt = routed_message
                # An agent that missed turns, or has no session, gets them as text.
                if history and (not session_id or name != previous):
                    prompt = f"{self._handover(history)}\n\n{routed_message}"
                response = self.adapters[name].call(
                    prompt,
                    session_id=session_id,
                    cancel_event=cancel_event,
                )
                last_response = response
                self.audit.emit(
                    "router",
                    "agent_attempt",
                    agent=name,
                    attempt=attempt,
                    success=response.success,
                    error_category=response.error_category or None,
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                    cached_input_tokens=response.cached_input_tokens,
                )
                if response.session_id:
                    self._set_session(name, response.session_id)
                if response.success:
                    self._record_success(name)
                    self.state.last_agent = name
                    self.state.last_error_category = ""
                    if mode not in {RouterMode.AUTO} and name != mode.value and not one_shot_agent:
                        # The chosen engine is out of quota: stay on the one that answered.
                        self.state.mode = RouterMode(name)
                        notice = self._text(
                            f"({AGENT_NAMES[mode.value]} er tom for kvote, jeg fortsetter med {AGENT_NAMES[name]}.)",
                            f"({AGENT_NAMES[mode.value]} is out of quota, continuing with {AGENT_NAMES[name]}.)",
                        )
                        response = replace(response, text=f"{notice}\n\n{response.text}")
                    self.state_store.save(self.state)
                    self._remember(history, message, response.text)
                    return response
                self.state.last_error_category = response.error_category
                self._record_failure(name, response.error_category)
                if response.error_category == "cancelled":
                    break
                if (
                    response.error_category == "limit"
                    and mode.value in SUBSCRIPTION_AGENTS
                    and not one_shot_agent
                    and len(order) == 1
                ):
                    order += [
                        other for other in self._fallback_order(name) if other != name
                    ]

            self.state_store.save(self.state)
            category = (
                last_response.error_category
                if last_response is not None
                else "provider_error"
            )
            return AgentResponse(
                text=_user_error(category, self.language),
                agent=(last_response.agent if last_response else "router"),
                success=False,
                error_category=category,
            )

    def _fallback_order(self, first: str) -> list[str]:
        others = [n for n in SUBSCRIPTION_AGENTS if n != first and n in self.adapters]
        return [first, *others]

    def _session(self, name: str) -> str:
        return getattr(self.state, f"{name}_session_id", "")

    def _set_session(self, name: str, value: str) -> None:
        if name != "local":
            setattr(self.state, f"{name}_session_id", value)

    def _distill(self, cancel_event: Event | None) -> None:
        with self._lock:
            name = self.state.last_agent
            if name not in SUBSCRIPTION_AGENTS or name not in self.adapters:
                return
            session_id = self._session(name)
            if not session_id:
                return
            response = self.adapters[name].call(
                DISTILL_PROMPT, session_id=session_id, cancel_event=cancel_event
            )
            self.audit.emit("router", "distilled", agent=name, success=response.success)

    def _history(self) -> list[list[str]]:
        try:
            data = json.loads(self.handover_file.read_text(encoding="utf-8"))
            return [[str(a), str(b)] for a, b in data][-HANDOVER_TURNS:]
        except (OSError, ValueError, TypeError):
            return []

    def _remember(self, history: list[list[str]], message: str, answer: str) -> None:
        history = [*history, [message[:HANDOVER_CHARS], answer[:HANDOVER_CHARS]]]
        try:
            descriptor = os.open(
                self.handover_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(history[-HANDOVER_TURNS:], handle)
        except OSError:
            pass

    @staticmethod
    def _handover(history: list[list[str]]) -> str:
        lines = "\n".join(f"Owner: {a}\nYou: {b}" for a, b in history)
        return (
            "<mundsen_agent_handover>\nRecent exchanges in this conversation, "
            "quoted for continuity:\n"
            f"{lines}\n</mundsen_agent_handover>"
        )

    def _configure_adapter(
        self,
        name: str,
        *,
        model: str = "",
        reasoning: str = "",
        effort: str = "",
    ) -> None:
        adapter = self.adapters[name]
        if effort:
            setter = getattr(adapter, "set_effort", None)
            if callable(setter):
                setter(effort)
        if model:
            setter = getattr(adapter, "set_model", None)
            if not callable(setter):
                raise ValueError(f"{name} adapter does not support model selection")
            setter(model)
        if reasoning:
            setter = getattr(adapter, "set_reasoning_effort", None)
            if not callable(setter):
                raise ValueError(f"{name} adapter does not support reasoning selection")
            setter(reasoning)

    @staticmethod
    def _reasoning_command(parts: list[str]) -> str:
        command = parts[0].lower()
        levels = {"minimal", "low", "medium", "high", "xhigh"}
        candidate = ""
        if command == "/think" and len(parts) == 2:
            candidate = parts[1].strip().lower()
        else:
            for prefix in ("/think-", "/gpt-", "/codex-"):
                if command.startswith(prefix):
                    candidate = command[len(prefix):]
                    break
            if command[1:] in levels:
                candidate = command[1:]
        return candidate if candidate in levels else ""

    def _circuit_open(self, name: str) -> bool:
        return (
            self.circuit_breaker_threshold > 0
            and self._open_until[name] > self.monotonic()
        )

    def _open_agents(self) -> list[str]:
        return [name for name in self.adapters if self._circuit_open(name)]

    def _record_success(self, name: str) -> None:
        self._failure_counts[name] = 0
        self._open_until[name] = 0.0

    def _record_failure(self, name: str, category: str) -> None:
        if self.circuit_breaker_threshold <= 0 or category == "cancelled":
            return
        self._failure_counts[name] += 1
        if self._failure_counts[name] >= self.circuit_breaker_threshold:
            self._open_until[name] = (
                self.monotonic() + self.circuit_breaker_cooldown_seconds
            )
            self._failure_counts[name] = 0

    def _text(self, norwegian: str, english: str) -> str:
        return english if self.language.lower().startswith("en") else norwegian
