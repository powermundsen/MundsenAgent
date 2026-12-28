# Release process

Mundsen Agent is installed in production only from a versioned, immutable GitHub
Release. `main` and loose Actions artifacts are never production sources.

## One-time setup on GitHub

1. Enable **Settings → Releases → Enable release immutability**.
2. Publish only the clean, scanned Mundsen Agent history. Personal source history
   stays in a separate private archive.

The Actions token cannot read that setting. The release workflow therefore reads
the status of the release right after publishing it. If GitHub does not confirm
that the release is immutable, the workflow turns it back into a draft and fails.

## Candidate gate

Before tagging:

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 -m compileall -q src tests installer/privacy-scan.py
bash -n installer/install.sh installer/build-release.sh installer/publish-release.sh installer/update.sh
python3 installer/privacy-scan.py
python3 installer/privacy-scan.py --history
python3 installer/privacy-scan.py --commits origin/main..HEAD
git diff --check
```

The working-copy scan covers both tracked and untracked files that Git does not
ignore. The history scan goes through all reachable blobs. Both block known
private identifiers, credential patterns, private network addresses and absolute
user paths. An automated scan must be followed by manual review.

Every merge to `main` that changes the installed files needs a new version
number. Installations made from source cannot be updated without one.

## Publishing

1. Update the version in `src/mundsen_agent/__init__.py`, `pyproject.toml` and
   `MUNDSEN_BUNDLE_VERSION` in `installer/install.sh`, and update the changelog.
2. Build locally with `installer/build-release.sh <version> dist`.
3. Verify `release-manifest.json`, `SHA256SUMS` and the installer package
   checksum.
4. Run a fresh installation, Telegram dialogue, update, rollback and uninstall
   in a disposable OS user or VM without access to an existing agent.
5. Create and push an annotated tag `v<version>`.
6. Actions creates a draft, uploads all assets and publishes last. GitHub then
   locks the tag and assets and generates a release attestation. The workflow
   confirms the lock before it succeeds.

A release must not be published if the isolated installation journey, the
history scan or the immutable-release check is missing.

## Artifacts

Each release contains:

- `mundsen-agent-<version>.tar.gz`
- `release-manifest.json`
- `MundsenAgent-<version>-installer.sh`
- `MundsenAgent-<version>-installer.sh.sha256`
- `SHA256SUMS`

The release manifest is the machine contract for the updater. `SHA256SUMS` is
the human-readable check of the archive and installer.
