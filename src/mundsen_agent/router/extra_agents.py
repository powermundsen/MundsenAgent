"""Optional providers: Grok Build (subscription) and a local Ollama model."""

from __future__ import annotations

import json
import os
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from threading import Event

from mundsen_agent.context import read_private_text
from mundsen_agent.paths import MundsenAgentPaths, ensure_private_directories
from mundsen_agent.router.agents import (
    ProcessRunner,
    _bounded_response,
    classify_error,
    provider_environment,
)
from mundsen_agent.router.models import AgentResponse
from mundsen_agent.router.process import run_command

# File tools only. The strict sandbox keeps reads and writes inside the working
# folder, system paths and Grok's own folder.
GROK_TOOLS = "read_file,search_replace,write,list_dir,grep"


def grok_executable(paths: MundsenAgentPaths, configured: str = "") -> Path:
    if configured:
        return Path(configured)
    return paths.provider_home / ".grok" / "bin" / "grok"


class GrokAdapter:
    name = "grok"

    def __init__(
        self,
        paths: MundsenAgentPaths,
        *,
        executable: str | Path | None = None,
        model: str = "",
        timeout_seconds: int = 900,
        runner: ProcessRunner = run_command,
    ) -> None:
        self.paths = paths
        self.executable = str(executable or grok_executable(paths))
        self.model = model.strip()
        self.timeout_seconds = timeout_seconds
        self.runner = runner

    def set_model(self, model: str) -> None:
        value = model.strip()
        if len(value) > 120 or any(ord(character) < 32 for character in value):
            raise ValueError("invalid Grok model identifier")
        self.model = value

    def call(
        self,
        message: str,
        *,
        session_id: str = "",
        cancel_event: Event | None = None,
    ) -> AgentResponse:
        ensure_private_directories((self.paths.cache_dir,))
        descriptor, prompt_file = tempfile.mkstemp(
            prefix="grok-", suffix=".txt", dir=self.paths.cache_dir
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(message)
        command = [
            self.executable,
            "--prompt-file", prompt_file,
            "--cwd", str(self.paths.instance_dir),
            "--output-format", "streaming-messages-json",
            "--tools", GROK_TOOLS,
            "--disallowed-tools", "search_tool,use_tool",
            "--sandbox", "strict",
            "--permission-mode", "acceptEdits",
            "--disable-web-search",
            "--no-subagents",
            "--no-memory",
            "--no-auto-update",
        ]
        if self.model:
            command.extend(("--model", self.model))
        if session_id:
            command.extend(("--resume", session_id))
        env = provider_environment(self.paths)
        env["GROK_HOME"] = str(self.paths.provider_home / ".grok")
        try:
            result = self.runner(
                command,
                cwd=str(self.paths.instance_dir),
                env=env,
                timeout_seconds=self.timeout_seconds,
                input_text="",
                cancel_event=cancel_event,
            )
        except (FileNotFoundError, OSError):
            return AgentResponse("", self.name, False, error_category="binary_missing")
        finally:
            Path(prompt_file).unlink(missing_ok=True)
        session, final = session_id, None
        for line in result.stdout.splitlines():
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if event.get("type") == "system" and event.get("subtype") == "init":
                session = str(event.get("session_id") or session)
            elif event.get("type") == "result":
                final = event
        text = _bounded_response(str((final or {}).get("result") or ""))
        success = (
            result.status == "completed"
            and result.returncode == 0
            and final is not None
            and not final.get("is_error")
            and bool(text.strip())
        )
        if success:
            return AgentResponse(text, self.name, True, session, self.model)
        detail = f"{result.stderr}\n{(final or {}).get('result', '')}"
        if "402" in detail or "balance exhausted" in detail:
            category = "limit"
        else:
            category = classify_error(detail, status=result.status)
        return AgentResponse("", self.name, False, session, self.model, error_category=category)


Transport = Callable[[urllib.request.Request, float], bytes]


def _http(request: urllib.request.Request, timeout: float) -> bytes:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(2_000_000)


class OllamaAdapter:
    """Chat only: a local model that reads the given context but has no tools."""

    name = "local"

    def __init__(
        self,
        paths: MundsenAgentPaths,
        *,
        model: str,
        url: str = "http://127.0.0.1:11434",
        timeout_seconds: int = 900,
        transport: Transport = _http,
    ) -> None:
        if not url.startswith(("http://127.0.0.1", "http://localhost")):
            raise ValueError("the local model must run on this computer")
        self.paths = paths
        self.model = model
        self.url = url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def set_model(self, model: str) -> None:
        self.model = model.strip()

    def call(
        self,
        message: str,
        *,
        session_id: str = "",
        cancel_event: Event | None = None,
    ) -> AgentResponse:
        try:
            rules = read_private_text(self.paths.instance_dir / "AGENTS.md")[:8000]
        except (OSError, ValueError):
            rules = ""
        body = {
            "model": self.model,
            "stream": False,
            "messages": [
                {
                    "role": "system",
                    "content": rules
                    + "\nYou are a local model without tools. You cannot read or "
                    "change files, so never say that you saved or checked anything.",
                },
                {"role": "user", "content": message},
            ],
        }
        request = urllib.request.Request(
            f"{self.url}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            raw = self.transport(request, self.timeout_seconds)
            text = _bounded_response(str(json.loads(raw)["message"]["content"]))
        except (OSError, ValueError, KeyError, TypeError):
            return AgentResponse("", self.name, False, error_category="provider_error")
        if cancel_event is not None and cancel_event.is_set():
            return AgentResponse("", self.name, False, error_category="cancelled")
        return AgentResponse(text, self.name, bool(text.strip()), model=self.model)
