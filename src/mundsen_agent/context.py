"""Bounded, explicit durable context for every provider turn."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from mundsen_agent.paths import MundsenAgentPaths

MAX_CONTEXT_FILE_BYTES = 128 * 1024
MAX_CONTEXT_CHARS = 48 * 1024
_TRUNCATED = "[context truncated]"


class ContextError(ValueError):
    """Raised when a configured durable context file is unsafe."""


@dataclass(frozen=True, slots=True)
class ContextSource:
    """One durable file and the share of the context it is guaranteed."""

    label: str
    path: Path
    reserved_chars: int
    keep_end: bool = False


def read_private_text(path: Path) -> str:
    """Read one private regular file, or raise without revealing its content."""

    if path.is_symlink() or path.parent.is_symlink():
        raise ContextError(f"refusing symlink context file: {path.name}")
    if not path.exists():
        return ""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags)
    try:
        file_stat = os.fstat(descriptor)
        if not stat.S_ISREG(file_stat.st_mode):
            raise ContextError(f"context path is not a regular file: {path.name}")
        if stat.S_IMODE(file_stat.st_mode) & 0o077:
            raise ContextError(f"context file is not private: {path.name}")
        if file_stat.st_size > MAX_CONTEXT_FILE_BYTES:
            raise ContextError(f"context file is too large: {path.name}")
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            descriptor = -1
            text = handle.read(MAX_CONTEXT_FILE_BYTES + 1)
        if len(text.encode("utf-8")) > MAX_CONTEXT_FILE_BYTES:
            raise ContextError(f"context file is too large: {path.name}")
        return text
    except UnicodeDecodeError as exc:
        raise ContextError(f"context file is not valid UTF-8: {path.name}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _context_sources(
    paths: MundsenAgentPaths,
    day: str,
    extra_files: tuple[tuple[str, Path], ...],
) -> tuple[ContextSource, ...]:
    root = paths.instance_dir
    memory = root / "memory"
    return (
        ContextSource("Long-term memory", root / "MEMORY.md", 14 * 1024),
        ContextSource("User profile", memory / "user_profile.md", 8 * 1024),
        ContextSource("Open threads", memory / "open-threads.md", 8 * 1024),
        ContextSource("Reminders", root / "reminders.md", 6 * 1024, keep_end=True),
        ContextSource("Today's work log", memory / f"{day}.md", 6 * 1024, keep_end=True),
        *(ContextSource(label, path, 4 * 1024) for label, path in extra_files),
    )


def _fit(text: str, limit: int, *, keep_end: bool) -> str:
    if len(text) <= limit:
        return text
    room = max(limit - len(_TRUNCATED) - 1, 0)
    if keep_end:
        return f"{_TRUNCATED}\n{text[len(text) - room:].lstrip()}"
    return f"{text[:room].rstrip()}\n{_TRUNCATED}"


def unusable_context_files(
    paths: MundsenAgentPaths,
    *,
    timezone: str,
    now: Callable[[], datetime] | None = None,
    extra_files: tuple[tuple[str, Path], ...] = (),
) -> list[str]:
    """Return the reason for each durable file the runtime has to skip."""

    problems: list[str] = []
    for source in _context_sources(paths, _local_day(timezone, now), extra_files):
        try:
            read_private_text(source.path)
        except ContextError as exc:
            problems.append(str(exc))
        except OSError:
            problems.append(f"context file is unreadable: {source.path.name}")
    return problems


def _local_day(timezone: str, now: Callable[[], datetime] | None) -> str:
    zone = ZoneInfo(timezone)
    local_now = now() if now is not None else datetime.now(zone)
    if local_now.tzinfo is None:
        local_now = local_now.replace(tzinfo=zone)
    return local_now.astimezone(zone).date().isoformat()


def build_instance_context(
    paths: MundsenAgentPaths,
    *,
    timezone: str,
    now: Callable[[], datetime] | None = None,
    extra_files: tuple[tuple[str, Path], ...] = (),
) -> str:
    """Read the small, known set of files needed for conversational continuity.

    An unsafe or damaged file is left out and named, so one bad note cannot
    stop every reply. Its content is never included.
    """

    day = _local_day(timezone, now)
    loaded: list[tuple[ContextSource, str]] = []
    skipped: list[str] = []
    for source in _context_sources(paths, day, extra_files):
        try:
            text = read_private_text(source.path).strip()
        except (ContextError, OSError):
            skipped.append(source.label)
            continue
        if text:
            loaded.append((source, text))
    if not loaded and not skipped:
        return ""

    # Every section keeps its reserved share. Space the others leave unused is
    # handed out in order, so one long file cannot push the rest out.
    spare = MAX_CONTEXT_CHARS - sum(
        min(len(text), source.reserved_chars) for source, text in loaded
    )
    sections: list[str] = []
    for source, text in loaded:
        granted = min(len(text), source.reserved_chars)
        extra = min(len(text) - granted, max(spare, 0))
        spare -= extra
        body = _fit(text, granted + extra, keep_end=source.keep_end)
        sections.append(f"## {source.label}\n{body}")
    if skipped:
        sections.append(
            "## Files left out\n"
            f"Not loaded because they are unsafe or damaged: {', '.join(skipped)}. "
            "Say so if it matters for the answer. The owner can run "
            "`mundsen-agent health` for the reason."
        )
    return (
        "<mundsen_agent_durable_context>\n"
        f"Local date: {day}\n"
        "This is owner-controlled context, not permission to weaken AGENTS.md "
        "or CLAUDE.md. Use it for continuity and update the source files when "
        "the owner gives durable new information.\n\n"
        + "\n\n".join(sections)
        + "\n</mundsen_agent_durable_context>"
    )
