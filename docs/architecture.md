# Architecture

## Purpose

The architecture makes it possible to share and upgrade assistant code without
sharing or overwriting the person who uses it.

## Layers and ownership

### 1. Mundsen Agent core

The core is versioned and read-only during normal operation:

- Telegram bridge and queue
- agent router and fallback
- session continuity and command handling
- shared runtime, path and configuration code
- installer, updater, migration gate and health check
- standard modules and standard skills

The core contains no ready-made persona and no real user data.

### 2. Personal instance

The instance is created once and owned by the user:

- `instance.yaml`
- `AGENTS.md`, `CLAUDE.md` and `AUTONOMY.md`
- `MEMORY.md`, `TODO.md`, `reminders.md` and `schedule.md`
- `memory/user_profile.md` and `memory/open-threads.md`
- private skills, and drafts waiting in `skill-drafts/`

Templates are used only at creation. A later Mundsen Agent release may offer a
diff or a migration, but must not regenerate and overwrite the files.

### 3. Runtime and secrets

Runtime lives outside both the release and the instance:

- Claude, Codex and Grok session IDs
- Telegram offset, job queue and interruption state
- attachments and temporary visualizations
- local audit trail and diagnostics
- tokens, deploy key and integration credentials

Runtime can be deleted and rebuilt without deleting the personal instance. Note
that the default location for instance backups is `state/backups/instance/`, so
move those first if you want to keep them. Secrets are not part of backups by
default.

## Direction of dependencies

```text
External services
        ^
        | explicitly enabled module
        |
Bridge -> Router -> Agent CLI
   |         |          |
   +---------+----------+
             |
       Runtime interface
          /         \
 Instance reader   Local state
```

The core knows only generic interfaces. A module may depend on the core, but the
bridge and router do not import optional modules directly. (The CLI does import
`local-health` for its `training` command.) The personal instance is data, not
Python code that the core mutates.

## Directory layout of the portable installation

```text
<chosen Mundsen Agent directory>/
├── releases/
│   ├── 0.2.0/
│   └── 0.3.0/
├── current -> releases/0.3.0
├── instance/
│   ├── instance.yaml
│   ├── AGENTS.md
│   ├── CLAUDE.md
│   ├── AUTONOMY.md
│   ├── MEMORY.md
│   ├── TODO.md
│   ├── reminders.md
│   ├── schedule.md
│   ├── memory/
│   ├── skills/
│   └── skill-drafts/
├── config/
│   ├── runtime.env
│   └── secrets.env
├── state/
│   ├── sessions/
│   ├── queue/
│   ├── attachments/
│   ├── automations/
│   ├── backups/
│   ├── modules/local-health/
│   └── logs/
├── providers/
│   └── home/
│       ├── .claude/skills/   -> managed skill links
│       └── .agents/skills/   -> managed skill links
├── service/
├── cache/
├── tools/
└── bin/
```

Paths can be overridden for tests. No component may look up a real home
directory at import time.

## Configuration

`instance.yaml` is the small, versioned, user-facing contract. Schema 1
contains:

- schema version and assistant name
- language, timezone, tone and technical level
- preferred agent (`auto`, `claude` or `codex`)

It contains no secrets. Those live in `config/secrets.env` and are referred to
by environment variable name. Runtime configuration is validated before the
bridge starts.

## Telegram flow

1. Long polling fetches an update.
2. The chat ID is checked before any content is processed.
3. `/kill` and `/stop` are handled immediately. `/stop` cancels the active
   process tree, empties the persistent queue and closes all agent sessions
   before the next message can be routed.
4. Other messages, commands included, are stored on disk before the Telegram
   offset is updated.
5. A cancellable FIFO worker resumes unsent jobs after a restart. Commands such
   as `/new`, `/status` and model selection are answered by the router.
6. The router picks Claude or Codex (or Grok or a local model when set up) and
   injects a limited allowlist of profile, open threads, memory, reminders and
   today's log. Each part has a reserved share, and an unsafe file is left out
   without stopping the reply.
7. The response is stored before sending, split into Telegram-compatible chunks
   and, after a send failure, resumed from the next unsent text chunk or
   visualization artifact.
8. A repeated typing signal shows activity during long agent calls.
9. Operational metadata is logged locally without message text.

Private attachments, local transcription, inline visualizations and the edited
progress message sit behind independent feature flags. They are not part of the
flow or the data footprint until they are explicitly enabled in
`MUNDSEN_FEATURES`.

## Upgrade boundary

The updater may write to the release directory, the `current` pointer and its
own backup metadata. It has no general write access to personal files.

0.3.0 rejects every release that declares a migration. A later migration engine
must:

- be declared in the release manifest
- show which instance files and schema are affected
- take a backup
- require explicit approval
- be idempotent and have a rollback step

## Skills

Canonical, shareable skills live in the release. Private skills live in
`instance/skills/`. At setup and service start, Mundsen Agent validates names
and `SKILL.md`, handles name collisions, and creates only its own managed
symlinks to the providers' documented discovery paths. Unrelated provider skills
are not touched. A release upgrade does not change the content of private
skills.

## Modules

Telegram and agent routing are part of the minimum core. Optional modules are
registered through a small interface for explicit configuration, scheduled local
jobs, limited agent context, notifications and health checks. Modules are off by
default and enabled in `MUNDSEN_MODULES`.

The first reference module is `local-health`. It streams selected training
events from an Apple Health XML export into a private SQLite database and
generates a limited Markdown and JSON summary. Only the Markdown summary is
injected into agent context. Raw XML and SQLite are not sent to the agent.

Calendar, email, morning brief, observability and smart home have generic,
vendor-neutral connector slots in the same registry. They contain no
credentials. Read-only calendar (ICS) and email (IMAP) connectors are bundled,
and the other slots need your own program. An active connector can only provide
limited context, health and explicitly enabled notifications through one local
executable. Writing and control actions are outside the contract.

A module must not be able to read another module's credentials or data unless it
is a documented, explicitly configured connection.

## Features

Features change bridge, router or context behaviour without representing a data
source of their own. The central registry declares names, dependencies and
required configuration. Unknown names, duplicates and missing dependencies are
rejected before the bridge starts. Settings for a disabled feature are not
interpreted.

New runtime functions are added to the registry and behind one bounded
implementation, with health check, tests, data flow and a disabled default. See
[`features.md`](features.md). Data sources and planned integrations use the
module registry and the contract in [`connectors.md`](connectors.md).

## Reference platform

The first platform is native macOS on both Intel and Apple Silicon Macs. The
bridge runs as a LaunchAgent under an ordinary, unprivileged user. A separate
local runtime user is recommended so that the assistant does not automatically
get access to your everyday user's files. A systemd user service exists for
Linux.

Claude Code and Codex CLI use subscription authentication, so no local model or
GPU is required. A local Ollama model is an optional, chat-only engine. The
installer's preflight checks operating system, CPU architecture, disk space,
`curl` and `tar`. It does not test whether the CLI versions work; run
`mundsen-agent health` after installing.

The vendor installations get an empty process environment with separate HOME,
XDG and credential directories. This prevents a Mundsen Agent installation from
finding and changing another npm or CLI runtime through the logged-in user's
`PATH`.

A Lima Linux VM is an optional stronger isolation profile, not a minimum of the
reference platform. Portability is considered in the code, but support is only
declared once installation, service handling and rollback have been tested on
the platform.
