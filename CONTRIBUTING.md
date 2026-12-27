# Contributing to Mundsen Agent

All contributions must preserve the separation between platform code, personal
instance, and runtime.

## Before you change code

1. Describe the user need and which architectural boundary is affected.
2. Classify the feature as core, optional module, or personal instance feature.
3. Document new data flows and approval points.
4. Use made-up names and data in examples and tests.

Do not copy whole folders or Git history from a personal assistant repository.
Reuse happens file by file, after review.

## Definition of done

A change is not done until it has:

- tests that run with a temporary home, config, state, and cache
- updated relevant documentation
- an entry in `CHANGELOG.md`, and a new version number if installed files change
- an updated example configuration for configuration changes
- a migration note for schema or compatibility changes
- an assessment of `PRIVACY.md` and `SECURITY.md`
- a passed secrets scan, personal-data scan, and manual diff review

## Code requirements

- Python code must support the documented reference platform.
- Use the standard library when reasonable.
- Absolute user paths, private domains, internal IPs, and real identities are
  forbidden.
- All runtime paths must come from a central path configuration.
- All external integrations must be off by default. The weekly update check
  against GitHub is the existing exception.
- Errors shown to the user must be short and sanitized. Technical detail may be
  logged locally, without conversation content.
- Tests must not read or write the real home directory.

## Commits and history

- Use small, descriptive commits.
- Do not put credentials in a remote URL.
- Do not commit `.env`, secrets, a personal instance, runtime state, logs,
  attachments, backups, or editor caches.
- Do not use history import or a subtree from a personal repository.
- If sensitive data gets committed, stop and treat it as an incident.

## Release

A release requires:

- all tests in an isolated environment
- CI on the supported macOS/Linux and Python matrices
- agreement between changelog and manifest
- verified checksums
- tests of a fresh installation, an approved upgrade, a rejected upgrade, and a
  rollback
- a check that personal files are byte-identical after an upgrade
- a secrets and personal-data scan of the whole Git history
- GitHub release immutability enabled and verified by the release workflow
- a manual security and privacy review

The first pilot must be voluntary and isolated from other personal assistant
installations.

Run the working-tree scan on every change:

```sh
python3 installer/privacy-scan.py
```

Also check your commits before you push. Use an address of the form
`<id>+<user>@users.noreply.github.com`. The author address in a public commit
cannot be taken back.

```sh
python3 installer/privacy-scan.py --commits origin/main..HEAD
```

Before tagging, the whole history must also pass:

```sh
python3 installer/privacy-scan.py --history
```
