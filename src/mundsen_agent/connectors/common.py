"""Shared plumbing for the bundled read-only connectors."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path


def run(argv: list[str], read: Callable[[dict[str, str]], str]) -> int:
    """``CONFIG context|health|notifications|ack``, as in docs/connectors.md."""

    if len(argv) < 2:
        return 2
    try:
        config = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        action = argv[1]
        if action == "context":
            sys.stdout.write(read(config)[:32_000])
        elif action == "health":
            read(config)
        elif action == "notifications":
            sys.stdout.write("[]")
        elif action != "ack":
            return 2
    except Exception as exc:  # the caller only needs to know that it failed
        print(f"connector failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0
