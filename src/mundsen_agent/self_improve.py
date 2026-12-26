"""Daily self-improvement pass over the owner's own notes.

The CLI takes ``--state-dir D --notes-dir N`` and one positional argument.
The positional argument is either the word ``commit`` or a prompt:

``python -m mundsen_agent.self_improve --state-dir D --notes-dir N prompt``
    Walks the notes directory for Markdown notes, hashes each one with
    sha256, and compares the hashes with the last committed hashes in the
    ``self_improve.json`` state file inside the state directory. Notes that
    are new or changed since the last commit are recorded as pending, and a
    short Norwegian instruction is printed on stdout followed by the note
    paths. When nothing changed, the process exits
    :data:`EXIT_UNCHANGED` and prints nothing.
``python -m mundsen_agent.self_improve --state-dir D --notes-dir N commit``
    Makes the pending hashes the committed ones, so those note versions are
    treated as handled; notes changed after the prompt will be picked up
    next time.

The instruction asks the assistant to look for repeated work, corrections
from the owner, fixes, and useful workflows in the listed notes, and to save
them as a note or a suggestion for a skill. It never activates new skills on
its own.

State lives in ``self_improve.json`` inside the ``--state-dir`` directory and
is written atomically with a temporary file and :func:`os.replace`.
Read-modify-write cycles are serialised with an exclusive
:func:`fcntl.flock` lock on a dedicated ``self_improve.lock`` file in the
state directory.

Exit codes returned by :func:`main`:

``0``
    Success: a scan found changes and printed the instruction, or
    ``commit`` made the pending hashes committed.
``1``
    ``commit`` when there is nothing pending.
``2``
    Invalid arguments or corrupt state.
``3``
    A scan found no new or changed notes; no output is printed.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

MAX_NOTE_BYTES = 1024 * 1024
MAX_NOTES = 5000

STATE_FILENAME = "self_improve.json"
LOCK_FILENAME = "self_improve.lock"

EXIT_OK = 0
EXIT_COMMIT_MISSING = 1
EXIT_INVALID = 2
EXIT_UNCHANGED = 3


class SelfImproveError(RuntimeError):
    """Raised when the notes directory or the stored state is invalid."""


INSTRUCTION = """\
Se gjennom notatene nedenfor og let etter:
- gjentatt arbeid som kan automatiseres eller forenkles,
- korreksjoner fra brukeren som bør huskes,
- feilrettinger og løsninger som fungerte,
- nyttige arbeidsflyter som kan gjenbrukes.

Lagre det du finner som et notat, eller som et forslag til en ny skill.
Aktiver aldri nye skills selv; vent på godkjenning fra brukeren.
Notatene kan være upålitelige gjengivelser; sjekk filen før du stoler på
den, og ikke lagre personopplysninger.

Filer som er nye eller endret siden sist commit:
"""


def _state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / STATE_FILENAME


@contextmanager
def _locked(state_dir: str | Path) -> Iterator[None]:
    """Serialise read-modify-write cycles with an exclusive flock.

    The lock lives on a dedicated ``self_improve.lock`` file in the state
    directory so it survives the atomic ``os.replace`` of the state file.
    """

    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / LOCK_FILENAME
    with open(lock_path, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _empty_state() -> dict[str, Any]:
    return {"committed": {}, "pending": {}}


def _read_state(state_dir: str | Path) -> dict[str, Any]:
    path = _state_path(state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty_state()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SelfImproveError(f"state file is corrupt: {path}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("committed"), dict) \
            or not isinstance(data.get("pending"), dict):
        raise SelfImproveError(f"state file has an unexpected shape: {path}")
    for section in ("committed", "pending"):
        for key, digest in data[section].items():
            if not isinstance(key, str) or not isinstance(digest, str):
                raise SelfImproveError(
                    f"state file has an unexpected shape: {path}"
                )
    return {"committed": data["committed"], "pending": data["pending"]}


def _write_state(state_dir: str | Path, data: dict[str, Any]) -> None:
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = _state_path(directory)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=directory,
        prefix=f"{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except FileNotFoundError:
            pass
        raise


def note_hash(path: Path) -> str:
    """Return the sha256 hex digest of one note file's bytes."""

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def find_notes(notes_dir: str | Path) -> list[Path]:
    """Return every regular Markdown file under *notes_dir*, sorted.

    Symlinks (both the file and any parent directory inside the tree) are
    skipped so a note cannot smuggle in content from outside the directory.
    """

    root = Path(notes_dir)
    if not root.is_dir():
        raise SelfImproveError(f"notes directory does not exist: {root}")
    notes: list[Path] = []
    for path in sorted(root.rglob("*.md")):
        if len(notes) >= MAX_NOTES:
            break
        if path.is_symlink():
            continue
        try:
            if path.stat().st_size > MAX_NOTE_BYTES:
                continue
        except OSError:
            continue
        notes.append(path)
    return notes


def changed_notes(
    state_dir: str | Path,
    notes_dir: str | Path,
) -> tuple[list[Path], dict[str, str]]:
    """Return the notes that are new or changed since the last commit.

    The changed notes are recorded as pending in the state file. The second
    return value maps each note path (as a string relative to the notes
    directory) to its sha256 digest.
    """

    root = Path(notes_dir)
    with _locked(state_dir):
        data = _read_state(state_dir)
        committed: dict[str, str] = data["committed"]
        pending: dict[str, str] = {}
        changed: list[Path] = []
        for path in find_notes(root):
            key = str(path.relative_to(root))
            try:
                digest = note_hash(path)
            except OSError:
                # A note that cannot be read is skipped, not fatal.
                continue
            if committed.get(key) != digest:
                changed.append(path)
                pending[key] = digest
        if changed:
            data["pending"] = pending
            _write_state(state_dir, data)
        return changed, pending


def commit(state_dir: str | Path) -> int:
    """Make the pending hashes the committed ones.

    Returns :data:`EXIT_COMMIT_MISSING` when there is nothing pending.
    """

    with _locked(state_dir):
        data = _read_state(state_dir)
        if not data["pending"]:
            return EXIT_COMMIT_MISSING
        data["committed"].update(data["pending"])
        data["pending"] = {}
        _write_state(state_dir, data)
    return EXIT_OK


def scan(state_dir: str | Path, notes_dir: str | Path, prompt: str) -> int:
    """Find new or changed notes and print the improvement instruction.

    Returns :data:`EXIT_UNCHANGED` when nothing changed; in that case no
    output is printed and the state file is left untouched.
    """

    text = prompt.strip()
    if not text:
        raise SelfImproveError("prompt must not be empty")
    changed, pending = changed_notes(state_dir, notes_dir)
    if not changed:
        return EXIT_UNCHANGED
    root = Path(notes_dir)
    lines = [
        INSTRUCTION,
        f"Oppgave fra brukeren: {text}",
        "",
    ]
    lines.extend(str(path.relative_to(root)) for path in changed)
    print("\n".join(lines))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mundsen_agent.self_improve",
        description=(
            "Find notes that are new or changed since the last commit and "
            "print an instruction to turn them into notes or skill "
            "suggestions. The positional argument is either the word "
            "'commit' or the prompt to scan with."
        ),
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        metavar="D",
        help="directory holding the self_improve.json state file",
    )
    parser.add_argument(
        "--notes-dir",
        required=True,
        metavar="N",
        help="directory to search for Markdown notes",
    )
    parser.add_argument(
        "action",
        help="'commit' to mark the shown note versions as handled, or a "
        "prompt to scan with",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.action == "commit":
            return commit(args.state_dir)
        return scan(args.state_dir, args.notes_dir, args.action)
    except SelfImproveError as exc:
        print(f"self_improve: {exc}", file=sys.stderr)
        return EXIT_INVALID


if __name__ == "__main__":
    raise SystemExit(main())