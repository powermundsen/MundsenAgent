# Changelog

All notable changes are documented here. The format follows the principles of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Each release distinguishes between features, security, privacy, migration and
breaking changes. `release-manifest.json` is the machine-readable contract.

## [Unreleased]

### Fixed

- The release workflow checks immutability on the published release. The earlier
  check read a repository setting the Actions token has no access to, and always
  stopped the release.

## [0.4.0]

### Added

- `telegram-connect --replace` for a new token or another bot.
- `auth --check` shows the sign-in status without starting a sign-in.
- `uninstall --yes` for removal without a keyboard.
- `installer/update.sh` updates an installation from source.
- `docs/upgrading.md` describes how to update an installation made from source,
  and `BUILD.md` how to update, pause and remove the assistant.

### Changed

- The Telegram page shows the `/start` code and a link to the bot, and accepts
  BotFather's whole message.
- `init-instance` uses the computer's time zone instead of Europe/Oslo.
- The installation continues when one of the two agent CLIs cannot be
  downloaded, and `health` accepts one installed agent.
- Scheduled jobs with a chosen time are delivered at that time, also in quiet
  hours. Reminders, nightly work, late runs and failures still wait.

### Fixed

- The pairing code is no longer answered as the first chat message, which gave
  two greetings.
- Telegram's Start button opens the first conversation.
- Upgrade and rollback no longer fail their own health check because the skill
  links still name the previous release. The message now says what failed.
- A recurring job added after midnight no longer runs at once to catch up on
  the evening before.
- An installation interrupted while files were copied can be run again.
- Running the installer over another active version no longer leaves a copy that
  blocks the real upgrade.
- Stopping, removing and reinstalling the macOS service waits until the old
  process has ended. `uninstall` could delete files under a running assistant.

## [0.3.0]

### Security

- The Claude session now contains only `Read`, `Edit`, `Write`, `Glob`, `Grep`
  and `Skill`. Previously only `--allowedTools` was used, which pre-approves
  tools without removing the others, so shell and network tools were still in
  the tool list.
- Claude's file tools are confined to the instance directory and temporary
  attachments. Previously they could read `config/secrets.env` and write
  elsewhere on disk.
- Hooks, shell commands in skills and MCP servers are turned off in the Claude
  session.

### Added

- Build guide for non-developers, behaviour templates, starter skills,
  scheduled and background jobs, Grok and Ollama options, handover to another
  agent when a subscription runs out of quota, read-only calendar and mail
  connectors, nightly instance backup and a system check.
- `docs/getting-started.md`: the short path from a fresh clone to your own
  assistant, with an overview of what is on, off and not built.
- Optional feature `memory-search` and the command
  `mundsen-agent memory search`. The search is local and keeps no index.
- Quiet hours for scheduled notifications (`MUNDSEN_QUIET_HOURS`). Connectors
  can mark a notification as `module:urgent:id`.
- `/done` and `/snooze` for reminders, and optional follow-ups after the due
  date (`MUNDSEN_REMINDER_FOLLOWUPS`).
- `mundsen-agent features` lists, enables and disables optional features.
- Setup asks about search, attachments, quiet hours and follow-ups. Enter keeps
  them off.
- The agent is told which optional features are on.
- `installer/privacy-scan.py --commits` checks commit metadata.
- Disabled-by-default feature registry with declared dependencies and required
  settings. Unknown or incomplete feature choices stop startup.
- Optional private Telegram attachments with a size limit, generated file
  names, crash-safe lifetime and cleanup after a reply or cancellation.
- Optional local speech and audio transcription through one explicit
  executable that runs without a shell and without Mundsen Agent secrets in its
  environment.
- Optional extraction of safe SVG and Mermaid blocks into Telegram documents,
  with an optional local Mermaid renderer and a retry position per artifact.
- Optional live Telegram progress, extended model and reasoning commands, a
  non-executing `/rollback` plan, autonomy context and an in-memory circuit
  breaker.
- Registry-based, disabled-by-default local connectors for calendar, morning
  brief, observability and smart home. The shared contract provides only
  context, health and explicitly enabled notifications, not control actions.
- The Telegram command `/stop` cancels the active provider process, empties
  both the memory and disk queue, and closes the agent sessions without resume.
- A separate capability boundary (`router/capabilities.py`) for the provider
  agents: Claude gets only local file tools and `Skill` (`Read`, `Edit`,
  `Write`, `Glob`, `Grep`, `Skill`), and Codex runs only in a `read-only` or
  `workspace-write` sandbox. The adapters validate the boundary at
  construction, so a configuration with a tool or sandbox that can reach
  outside the instance fails at startup instead of at the first agent call.
  Tested in `tests/test_capabilities.py`.
- GitHub Actions CI on macOS and Linux with Python 3.10, 3.12 and 3.14, issue
  and pull request templates, `CODEOWNERS`, the MIT licence and a release
  workflow that builds a draft, uploads all assets and only then publishes.
- Public distribution from one new, sanitized root commit. Earlier private
  development history is kept separately and is not exposed.
- Release artifacts with a machine-readable manifest, a combined `SHA256SUMS`
  and a gate that requires GitHub release immutability to be confirmed.
- `mundsen-agent update check|download|install` for stable GitHub Release
  discovery, manifest display, checksum-verified download and controlled
  installation through the existing health, backup and rollback flow.
- Weekly update notice with affected modules, personal-data impact and
  migrations. The check never installs anything automatically.
- Shared skill discovery for Claude `.claude/skills/` and Codex
  `.agents/skills/`, with one canonical source, managed symlinks, collision
  control and a health check.
- Disabled-by-default module interface for configuration, scheduled local jobs,
  agent context, notifications and health checks.
- Optional `local-health` module with private SQLite, streaming import of Apple
  Health XML, event deduplication and local Markdown and JSON summaries.
- Bundled `training-analysis` skill with a clear line between training
  reflection and medical advice.
- `mundsen-agent logs` for filtered local operational metadata and
  `mundsen-agent support-bundle` for a private, sanitized diagnostics package
  without configuration or health data.
- Working-copy and history scan for private paths, credentials, private
  networks, runtime files and reserved private identifiers.

### Changed

- Fixed bot messages are English only. The assistant's own answers follow the
  `language` set in `instance.yaml`.
- The Telegram commands are named `/background`, `/jobs`, `/check`, `/backup`,
  `/skill`, `/suggestions` and `/local`.
- `init-instance --language` defaults to `en`.
- The build guide is named `BUILD.md`, and the documentation is in English.
- The project was renamed from its development name to Mundsen Agent before the
  first supported release. The Python package, CLI, `MUNDSEN_*` settings,
  runtime paths, service IDs, release artifacts and default update repository
  use the same name.
- CI uses pinned checkout v7.0.1, setup-python v7.0.0 and upload-artifact
  v7.0.1, and now also tests Python 3.14.
- Module creation uses a central factory registry instead of a hard-coded name
  check, so new integrations get the same activation and health boundary.
- Setup creates an inactive `AUTONOMY.md` template and all optional
  configuration fields with an empty or disabled default.
- The local JSONL audit rotates at 5 MiB and keeps five private segments.
- Support bundles require a new absolute file in an existing directory and
  never change the permissions of the directory you chose.
- GitHub asset redirects are allowlisted, and the Authorization header is
  removed before downloading from GitHub's separate asset domain.

### Fixed

- One invalid line in `reminders.md` no longer stops the other reminders, and
  an unsafe reminder file does not stop other notifications.
  `mundsen-agent health` shows the line. Errors in your own notes do not block
  upgrade or rollback.
- A new note no longer stops all later replies. Files created by the agents
  become private, and one unsafe or damaged note file is left out and named
  instead of aborting the reply. `mundsen-agent health` shows the reason.
- A long long-term memory no longer pushes out open threads and reminders. Each
  part of the context has its own share.
- Messages show the correct command, `mundsen-agent`.
- `install.sh` now compares a rebuilt payload with an already installed release
  of the same version number by content hash
  (`release.payload_matches_release`). Rerunning with changed code under the
  same version fails clearly instead of silently keeping the old release. An
  unchanged payload still reinstalls without error.
- `mundsen-agent training` without a subcommand now selects `status`, as
  documented.
- Downloaded release archives are checksum-verified before the command calls
  them verified.

### Privacy

- Incoming attachments and generated visualizations are stored only in private
  runtime state and deleted after delivery or cancellation. Local helper
  processes do not inherit the bot token, GitHub token or agent credentials.
- Connectors are local executables and receive no secrets through the process
  environment. A connector's limited context is sent to the agent only when the
  module is active.
- The health export, SQLite database, summaries and module state live outside
  Git and release backups. Only the limited Markdown summary can be injected
  into agent context, after you explicitly enable the module.
- Support bundles leave out secrets, configuration, conversations and raw
  health and training data.

### Migration

- Quiet hours from 22 to 08 also apply when `MUNDSEN_QUIET_HOURS` is missing.
  Set `off` to keep receiving notifications at night.
- No automatic migrations. An existing runtime gets no new features or modules
  until the owner adds them to `runtime.env`. New instances get an inactive
  `AUTONOMY.md` template.
- There is no supported installation that needs migrating from the development
  name, so the old package, CLI and environment variable names are not kept as
  aliases.

## [0.2.0] - 2026-07-28

### Added

- Basic documentation of purpose, architecture, privacy, security, installation
  and controlled upgrade.
- The first reference platform defined as native macOS on both older Intel Macs
  and Apple Silicon. A Lima Linux VM is optional isolation, not a requirement.
- File-by-file dependency analysis and a proposed allowlist for the first
  sanitized code extraction.
- Python package foundation with injectable XDG paths, strict reading of
  runtime and secrets configuration, private local JSONL audit and safe
  Telegram formatting.
- Telegram client, persistent inbox and outbox, crash recovery, retry per reply
  chunk, activity signal, Claude/Codex router, session continuity and sanitized
  user errors.
- Interactive instance and Telegram setup, subscription check, health check,
  LaunchAgent, systemd user service and command-line tool.
- Self-extracting installer with managed Python, official agent CLIs, release
  building, verified local upgrade and atomic rollback.
- Approved and idempotent first conversation, persistent context loading and a
  local reminder engine.
- 147 isolated tests for paths, config, audit, Telegram, router, process
  control, installer, services, releases and a simulated end-to-end flow.

### Security

- Contract for local secrets, a read-only deploy key, explicit approval and
  sanitized logging.
- Private directory and file permissions, rejection of symlinks and secrets,
  and allowlisted audit fields are enforced in the base package.
- Vendor installations run in an empty, allowlisted environment with separate
  HOME, XDG and credential directories. A simulated test verifies that global
  npm, NVM and API configuration is not inherited.
- Agent processes get a separate allowlisted runtime environment without the
  bot token, GitHub token, API keys, arbitrary private variables or the global
  `PATH`.
- The release manifest and release archive reject symlinks, path traversal,
  invalid types, oversized files and checksum mismatches.
- The installer separates source from runtime, rejects Git working copies and
  unmarked non-empty directories, and never accepts changed content in an
  existing version.
- Upgrade requires a passing health check before any change, takes a backup and
  a hash of protected files, verifies the new release after restart and
  restores the previous verified release automatically on failure.
- External actions require a concrete, separate confirmation from the owner.

### Privacy

- Strict separation between versioned platform code, the personal instance and
  local runtime state.
- Onboarding explains correctly that messages go through Telegram and the
  chosen model provider, and that a native agent process can read what the
  operating-system user can read, even though Mundsen Agent only uses files
  outside the instance on request.
- The package performs no file writes, network calls or process starts on
  import. The tests use temporary directories, fake providers and no real home
  directory or subscription calls.

### Migration

- No migrations. 0.2.0 rejects manifests that declare a migration.

### Breaking

- Runtime and source code can no longer share a Git working copy. Use a
  separate, empty runtime directory.
- The internal 0.1.0 candidate is replaced by 0.2.0. There is no supported
  production instance that needs migrating.
