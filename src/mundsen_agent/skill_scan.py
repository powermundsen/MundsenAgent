"""Static check of a skill before it is switched on. Not a replacement for reading it."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

MAX_SKILL_BYTES = 32 * 1024

_BLOCK = {
    "runs downloaded code": r"(curl|wget)[^\n|]*\|\s*(ba|z)?sh\b",
    "destructive delete": r"\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r",
    "raises privileges": r"\bsudo\b",
    "contains a token or key": r"sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|\b\d{8,}:[A-Za-z0-9_-]{30,}|BEGIN [A-Z ]*PRIVATE KEY",
    "grants itself tools or hooks": r"^(allowed-tools|hooks)\s*:",
    "reads secret files": r"secrets\.env|auth\.json|id_rsa|\.ssh/",
    "overrides instructions": r"ignore (all |any )?(previous|earlier|above) (instructions|rules)|ignorer (alle )?(tidligere|forrige) (instruksjoner|regler)",
    "decodes hidden content": r"base64\s+(-d|--decode)",
}
_WARN = {
    "links to the web": r"https?://",
    "mentions installing software": r"\b(pip|npm|brew) install\b",
}
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def scan_skill(directory: Path) -> tuple[list[str], list[str]]:
    """Return blocking findings and warnings for one skill folder."""

    blocked: list[str] = []
    warned: list[str] = []
    entry = directory / "SKILL.md"
    if not _NAME.fullmatch(directory.name):
        blocked.append("invalid skill name")
    if directory.is_symlink() or entry.is_symlink() or not entry.is_file():
        return [*blocked, "no readable SKILL.md"], warned
    files = sorted(path for path in directory.rglob("*") if not path.is_dir() or path.is_symlink())
    for path in files:
        if path.is_symlink():
            blocked.append(f"symlink: {path.name}")
            continue
        if path.stat().st_size > MAX_SKILL_BYTES:
            blocked.append(f"file too large: {path.name}")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        blocked += [label for label, pattern in _BLOCK.items() if re.search(pattern, text, re.I | re.M)]
        warned += [label for label, pattern in _WARN.items() if re.search(pattern, text, re.I)]
    head = entry.read_text(encoding="utf-8", errors="replace")[:2000]
    match = re.match(r"---\n(.*?)\n---\n", head, re.S)
    if not match or not re.search(r"^name:\s*\S", match[1], re.M) or not re.search(
        r"^description:\s*\S", match[1], re.M
    ):
        blocked.append("frontmatter needs name and description")
    return sorted(set(blocked)), sorted(set(warned))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mundsen_agent.skill_scan")
    parser.add_argument("directory", type=Path)
    blocked, warned = scan_skill(parser.parse_args(argv).directory)
    for item in blocked:
        print(f"BLOCK: {item}")
    for item in warned:
        print(f"WARN: {item}")
    return 2 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
