# Mundsen Agent

Mundsen Agent is a reusable kit for personal assistants built on Claude Code and
Codex CLI. The platform provides the shared code. Each user owns their own
persona, configuration, memory, conversation history and secrets locally.

> **Status:** The development candidate now has an installer, first-time setup,
> a Telegram bridge, Claude/Codex routing, a background service, health checks
> and local rollback. CI, release building, controlled update discovery, shared
> Agent Skills, local diagnostics and the optional health module are
> implemented. The candidate is not a supported release until a fresh
> installation has been verified in a separate OS user or VM.

**Want your own assistant without knowing how to code?** Open Claude Code or
Codex, give it the address of this repository and write "build this for me". The
agent follows [BUILD.md](BUILD.md). If you want to do the steps yourself, they
are in [from fresh clone to your own assistant](docs/getting-started.md).

What you get: an assistant in Telegram with its own personality and firm rules
for honesty and initiative, memory and search, skills with a security scan,
reminders, recurring and background jobs, a morning brief, backup, system check,
Claude and Codex (and Grok if you have it) with switching when the quota runs
out, and optional reading of calendar and e-mail.

## Goals

A Mundsen Agent instance should be able to:

- hold a Telegram conversation through Claude Code and Codex CLI
- choose an agent, handle fallback and keep session continuity
- store profile, open threads, reminders and working memory locally
- stop active jobs and start a new conversation in a controlled way
- be upgraded and rolled back without overwriting personal files
- use optional modules only when the user has enabled and configured them

Mundsen Agent must not contain real users' data. The platform has no central
memory service, no telemetry and no dependency on APIs billed per call.

## Architecture

Mundsen Agent keeps three layers strictly apart:

1. **Core:** versioned bridge, routing, runtime and upgrade code.
2. **Personal instance:** the user's instructions, profile, memory, reminders,
   module choices and local skills.
3. **Runtime and secrets:** sessions, tokens, attachments, queue, logs and
   authentication outside Git.

The core can read the personal instance while running, but an upgrade can never
overwrite personal files without an explicit migration that the user has
approved first. See [the architecture](docs/architecture.md).

## First reference platform

The first tested installation path is native macOS, on both older Intel machines
and Apple Silicon. Mundsen Agent runs the bridge, files and CLI processes
locally, while the models are used through the Claude Code and Codex CLI
subscriptions. This does not require Apple Silicon, a local model or a GPU.

The installer requires:

- macOS or Linux with `curl`, `tar` and at least 1.5 GiB of free space
- access to the Mundsen Agent source or a versioned installation package
- a Claude or ChatGPT subscription for the agents you want to enable
- a LaunchAgent on macOS or a systemd user service on Linux
- Telegram as the only required chat module

Python 3.12, Claude Code and Codex CLI are installed under the chosen Mundsen
Agent directory. The official CLI installers run with a separate home directory
and an empty, allowlisted environment. Sign-in happens interactively afterwards.

A dedicated local macOS user is recommended for file isolation. A Lima/Linux VM
could be offered as an optional, stronger isolation layer on machines with
enough resources, but is not an installation requirement. Plain Linux will be
supported once installation, service handling and rollback have been tested
there.

## New since the v0.3.0 baseline

- behaviour rules in the instance (persona, honesty, proactivity, zones,
  follow-up)
- ten general skills, drafts of new skills, and `/skill <name>` with a security
  scan
- recurring jobs from `schedule.md`, `/background` and `/jobs`, nightly
  self-improvement
- Grok and a local Ollama model as choices, handover of the conversation when
  the engine changes
- saving what matters before `/new`
- calendar (ICS) and e-mail (IMAP, subject and sender only), entered through a
  local form
- nightly backup, `/check`, `/help`

## Implemented in the v0.3.0 candidate

- text-based Telegram bridge with an allowlisted private chat
- Claude/Codex routing, subscription check, fallback and session continuity
- persistent inbox and outbox with retry, crash recovery, activity signal and the
  commands `/new`, `/kill`, `/stop`, `/status`, `/auto`, `/claude` and `/codex`;
  `/stop` aborts the process, empties the queue and closes both provider sessions
- idempotent creation of a personal instance and an approved, idempotent first
  conversation
- loading of profile, open threads, memory and reminders on every agent turn
- local reminder engine with separate advance and due notifications, quiet hours,
  `/done`, `/snooze` and optional follow-up
- optional local search in older notes, without an index or an extra model
- sanitized error handling and a private local audit log
- rotated local JSONL audit log, filtered `mundsen-agent logs` and a support
  bundle that contains only sanitized operational metadata
- self-extracting installer with managed Python and isolated CLIs
- LaunchAgent and systemd user service
- integrity-verified releases, health check before and after upgrade, hashing of
  protected files, backup and automatic rollback
- weekly metadata-only GitHub Release check without auto-installation; manifest
  and archive checksum are verified before installation
- one shared skill source exposed to Claude under `.claude/skills/` and to Codex
  under `.agents/skills/`, with collision checking
- a disabled module interface for configuration, scheduler, context and health
  check
- optional `local-health` module with a private SQLite database, streaming import
  of Apple Health XML and local Markdown/JSON summaries
- `training-analysis` skill that analyses the summary, never the raw database
- central, disabled feature registry for private Telegram attachments, local
  transcription, inline SVG/Mermaid, live progress message, extended commands,
  autonomy context and circuit breaker
- disabled connector registry for calendar, e-mail, morning brief, observability
  and smart home through one sanitized local command contract
- GitHub Actions for macOS/Linux CI and draft-before-publish of immutable release
  files

All optional features and modules, including `local-health` and the connector
slots, are off unless chosen. Interactive setup leaves them off. `init-instance`,
used by [BUILD.md](BUILD.md), turns on `live-progress`, `extended-commands`,
`circuit-breaker`, `memory-search` and `attachments`. The connector slots contain
no private endpoints, credentials or provider-specific configuration.

## Privacy and security

- Personal data and runtime state must never be committed.
- Conversation content goes through Telegram and is sent to the chosen agent
  provider. With fallback configured, the same message can go to the other
  provider if the first one fails.
- Audit logs contain event metadata, not conversation text by default.
- The weekly update check only fetches GitHub release metadata and the small
  release manifest. It sends no local data back.
- Upgrades require explicit approval.
- With a private fork, the user must authenticate with their own GitHub
  identity. The repository owner's credential must never be copied to a user's
  machine.

Read [PRIVACY.md](PRIVACY.md) and [SECURITY.md](SECURITY.md) before installing or
contributing.

## Installation and upgrading

The development candidate can be fetched from the public, sanitized repository:

```sh
git clone https://github.com/powermundsen/MundsenAgent.git "$HOME/MundsenAgent-source"
bash "$HOME/MundsenAgent-source/installer/install.sh" "$HOME/MundsenAgent"
```

The source clone and the private runtime directory must be different. The
installer rejects a runtime directory inside a Git working copy, and an unmarked,
non-empty directory. It runs the official installers for missing CLIs and then
moves on to Telegram setup, subscription sign-in and the optional local
background service. See:

- [From fresh clone to your own assistant](docs/getting-started.md)
- [Installation](docs/installation.md)
- [Upgrading and rollback](docs/upgrading.md)
- [Local health and training analysis](docs/local-health.md)
- [Optional runtime features](docs/features.md)
- [Optional local connectors](docs/connectors.md)
- [Release process](docs/releasing.md)

Do not use the development candidate as a production installation before the
isolated fresh installation in the release gate has passed.

Do not clone a private personal assistant repository as a substitute for Mundsen
Agent. That can expose personal data and tie the user's upgrades to another
person's runtime.

## Development

Code should only be brought in file by file after documented dependency analysis
and sanitizing. History from a personal source repository must not be imported.

The tests run without provider installations or external services:

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 installer/privacy-scan.py
```

The repository is published with one clean history after a full privacy review.
The release workflow fails and withdraws the release unless GitHub confirms that
it is immutable. No personal source history is part of the public
repository.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the privacy gates that apply to all
changes, [the dependency analysis](docs/dependency-analysis.md) for the approved
extraction boundary and [CHANGELOG.md](CHANGELOG.md) for the change format.
