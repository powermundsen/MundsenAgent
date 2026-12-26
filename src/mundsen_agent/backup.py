"""Backup of the personal instance. Tokens live outside it and are not included."""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from mundsen_agent.paths import MundsenAgentPaths

KEEP = 14
PREFIX = "instance-"


class BackupError(RuntimeError):
    """Raised when a backup cannot be written or restored safely."""


def _extract(bundle: tarfile.TarFile, destination: Path) -> None:
    """Unpack only plain files and folders that stay inside the destination."""
    if hasattr(tarfile, "data_filter"):
        bundle.extractall(destination, filter="data")
        return
    # Python releases without extraction filters.
    for member in bundle.getmembers():
        parts = Path(member.name).parts
        if member.name.startswith("/") or ".." in parts or not (member.isfile() or member.isdir()):
            raise BackupError(f"unsafe entry in the backup: {member.name}")
    bundle.extractall(destination)


def _openssl(source: Path, target: Path, passphrase_file: str, *, decrypt: bool) -> None:
    executable = shutil.which("openssl", path="/usr/bin:/bin")
    if not executable:
        raise BackupError("openssl is missing")
    command = [executable, "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000"]
    if decrypt:
        command.append("-d")
    command += ["-in", str(source), "-out", str(target), "-pass", f"file:{passphrase_file}"]
    if subprocess.run(command, capture_output=True, check=False).returncode != 0:
        raise BackupError("encryption or decryption failed")


def create_backup(
    paths: MundsenAgentPaths,
    *,
    destination: str = "",
    passphrase_file: str = "",
    stamp: str = "",
) -> Path:
    folder = Path(destination).expanduser() if destination else paths.backups_dir / "instance"
    if not folder.is_absolute():
        raise BackupError("the backup folder must be an absolute path")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{PREFIX}{stamp}.tar.gz" + (".enc" if passphrase_file else "")
    target = folder / name
    with tempfile.TemporaryDirectory(dir=paths.cache_dir if paths.cache_dir.is_dir() else None) as work:
        archive = Path(work) / "instance.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.add(
                paths.instance_dir,
                arcname="instance",
                filter=lambda item: item if item.isfile() or item.isdir() else None,
            )
        if passphrase_file:
            _openssl(archive, target, passphrase_file, decrypt=False)
        else:
            shutil.copyfile(archive, target)
    os.chmod(target, 0o600)
    old = sorted(folder.glob(f"{PREFIX}*"))[:-KEEP]
    for path in old:
        path.unlink()
    return target


def restore_backup(archive: Path, destination: Path, *, passphrase_file: str = "") -> Path:
    """Unpack into an empty folder. Never writes over the live instance."""

    if destination.exists() and any(destination.iterdir()):
        raise BackupError("restore into a new or empty folder")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        source = archive
        if archive.name.endswith(".enc"):
            if not passphrase_file:
                raise BackupError("this backup is encrypted, give the passphrase file")
            source = Path(work) / "instance.tar.gz"
            _openssl(archive, source, passphrase_file, decrypt=True)
        with tarfile.open(source, "r:gz") as bundle:
            _extract(bundle, destination)
    return destination / "instance"
