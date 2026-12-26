"""Enforced capability boundary for provider agent processes.

Mundsen Agent promises that an action reaching outside the machine needs a separate,
concrete owner confirmation. The base runtime keeps that promise by never
handing an agent a tool that can send messages, spend money, change accounts,
or reach the network on its own. Prompt text alone cannot enforce that, so the
boundary lives here: one place that defines which capabilities exist, and
validation that fails loudly if an adapter is ever configured beyond them.

Widening the boundary is therefore a deliberate change to this module with a
failing test, not an edit hidden inside one adapter's argument list.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

# Tools that work on local files. None of them can reach another person,
# service, or account. ``claude_settings`` keeps them inside the instance.
# ``Skill`` only loads instructions, because the same settings stop a skill
# from running shell commands while it loads.
LOCAL_ONLY_CLAUDE_TOOLS = frozenset(
    {
        "Edit",
        "Glob",
        "Grep",
        "Read",
        "Skill",
        "Write",
    }
)

# The exact set that exists in a Claude session, in the order passed to the CLI.
CLAUDE_TOOLS: tuple[str, ...] = ("Read", "Edit", "Write", "Glob", "Grep", "Skill")

# Tools approved without a path check. File tools are left out on purpose:
# ``acceptEdits`` already covers the working directory, while approving "Read"
# or "Write" by name would approve every file the operating-system user can
# reach, including the bot token.
CLAUDE_PREAPPROVED_TOOLS = frozenset({"Skill"})

# Codex sandboxes that keep the agent inside its own workspace without
# network access. "danger-full-access" is deliberately absent.
LOCAL_ONLY_CODEX_SANDBOXES = frozenset({"read-only", "workspace-write"})
CODEX_SANDBOX = "workspace-write"


class CapabilityError(RuntimeError):
    """Raised when an agent would be granted an unconfirmed external capability."""


def claude_available_tools(tools: Iterable[str] = CLAUDE_TOOLS) -> str:
    """Return the validated --tools value for the Claude adapter."""

    selected = tuple(tools)
    if not selected:
        raise CapabilityError("at least one tool must be granted")
    for tool in selected:
        if not isinstance(tool, str) or not tool.strip():
            raise CapabilityError("tool names must be non-empty strings")
        if tool not in LOCAL_ONLY_CLAUDE_TOOLS:
            raise CapabilityError(
                f"tool {tool!r} can act outside the instance and needs a"
                " separate owner confirmation flow before it may be granted"
            )
    if len(set(selected)) != len(selected):
        raise CapabilityError("tool names must be unique")
    return ",".join(selected)


def claude_boundary_arguments(
    tools: Iterable[str],
    *,
    readable_directory: Path,
) -> list[str]:
    """Return the CLI arguments that define what a Claude session can do.

    ``--tools`` decides which tools exist. ``--allowedTools`` only skips the
    permission prompt and never removes a tool, so it is not a boundary.
    """

    selected = tuple(tools)
    arguments = [
        "--tools",
        claude_available_tools(selected),
        "--strict-mcp-config",
        "--settings",
        claude_settings(readable_directory),
    ]
    preapproved = [tool for tool in selected if tool in CLAUDE_PREAPPROVED_TOOLS]
    if preapproved:
        arguments.extend(("--allowedTools", ",".join(preapproved)))
    return arguments


def claude_settings(readable_directory: Path) -> str:
    """Return session settings: no hooks, no skill shell, one extra read path.

    ``readable_directory`` holds temporary Telegram attachments, which live
    outside the instance.
    """

    settings: dict[str, object] = {
        "disableAllHooks": True,
        "disableSkillShellExecution": True,
    }
    # The CLI checks both the path the agent asks for and where it leads, so a
    # root reached through a symlink needs both spellings.
    targets = dict.fromkeys((str(readable_directory), str(readable_directory.resolve())))
    # A path with pattern characters could match more than intended. Without
    # the rule the attachments stay unreadable, which is the safe outcome.
    if not any(set(target) & set("*?[]{}()!\\") for target in targets):
        settings["permissions"] = {
            "allow": [f"Read(/{target}/**)" for target in targets]
        }
    return json.dumps(settings, sort_keys=True, separators=(",", ":"))


def codex_sandbox(sandbox: str = CODEX_SANDBOX) -> str:
    """Return the validated --sandbox value for the Codex adapter."""

    if sandbox not in LOCAL_ONLY_CODEX_SANDBOXES:
        raise CapabilityError(
            f"sandbox {sandbox!r} can act outside the instance and needs a"
            " separate owner confirmation flow before it may be used"
        )
    return sandbox
