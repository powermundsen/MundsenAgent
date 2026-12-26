# Dependency analysis and extraction proposal

> Historical planning document from before the first code was written. It
> describes the starting point and the plan, not the current code. For how
> Mundsen Agent works now, see [architecture](architecture.md).

## Purpose

This document maps the reviewed source files of an earlier private assistant
without importing source history or personal data. The analysis decides what can
be reused, what must be rewritten and what should be left out.

No whole source file and no source history was copied into Mundsen Agent. The
base package was implemented as new, sanitized code following the contracts in
this document.

## Method

The mapping combined:

- Python AST for imports, top-level definitions and environment variables
- text search for absolute paths, identities, integrations and credentials
- review of process calls, state files, logs and network flow
- a baseline run of the source's isolated test suite

The baseline tests passed. They verify useful behaviour, but several fixtures and
test groups are personal or tied to specific integrations and are therefore not
copied directly.

## Dependency graph of the source

```text
bridge script
├── environment loader
├── agent router
│   └── audit helper
├── audit helper
└── bridge utilities

message sender
└── environment loader

bridge tests
├── agent router
├── bridge utilities
├── bridge script, imported dynamically
└── a private integration, imported dynamically
```

All runtime files used only the Python standard library. External runtime
dependencies were the Telegram Bot API, Claude Code CLI, Codex CLI and Git. An
old VM prototype also used Lima, Ubuntu and systemd, which native operation does
not need.

## Assessment by component

### Bridge script

**Role:** Long polling, chat control, attachments, formatting, queue,
cancellation, progress messages, callbacks, notifications, network recovery and
process lifecycle in one file.

**Allowed logic after rewriting:**

- rejection of unknown chats before queue and agent calls
- FIFO queue with one active job
- cancellation token for `/kill` and the emergency stop `/stop`
- `/new`, `/stop`, `/status`, agent selection and model selection
- Telegram client for JSON calls, HTML replies and document attachments
- reply context and callback choices
- sanitized error response
- controlled signal handling

**Must be removed or split out:**

- reading secrets and creating real runtime directories at import time
- direct reading of an agent vendor's settings file
- hard-coded persona, chat ID, model and personal language
- logging of message text or text previews
- direct coupling to an observability backend
- operating-system-specific network control
- media download commands
- model-specific context pricing and cost text
- global state files under a specific agent's directory

**Conclusion:** Hybrid. The file is not copied. Reuse the logic at function level
and split it into a Telegram client, bridge runtime and command adapter.

### Agent router

**Role:** CLI process control, parsing, routing, fallback, circuit breakers,
models, continuity, context building, Git versioning and special commands mixed
together.

**Allowed logic after rewriting:**

- shared `AgentResponse` and `RouterState`
- controlled subprocess with timeout and cancellation
- parsing of Claude stream JSON and Codex NDJSON
- session resume and detection of resume mismatch
- fallback classification and circuit breakers
- local continuity for short follow-ups
- `/claude`, `/codex`, `/auto`, `/status`, `/new` and `/stop`
- sanitized user errors

**Must become configurable:**

- binary paths, working directory, timeouts and state directory
- model catalogue, aliases, default model and fallback order
- language and text templates
- the agents' CLI arguments and supported reasoning levels
- which local context providers are active

**Must be removed or moved:**

- personal names and person-specific answer guidance
- calendar reading from the host operating system
- private repository paths and live-sync instructions
- Git rollback of source code from chat
- integration commands tied to one owner
- model price tables and currency conversion
- direct forwarding to an observability backend
- topic-specific classification for private integrations

**Conclusion:** Hybrid. Reuse algorithms and test contracts, but write a new
router split into CLI adapters, models, continuity, commands and orchestration.

### Bridge utilities

**Role:** Markdown and HTML conversion, table rendering, chunking and extraction
of SVG and Mermaid.

**Allowed directly after light sanitization:**

- escaping and allowlisting of Telegram HTML
- markdown, code blocks and tables
- chunking by finished HTML length

**Moved out of the minimum:**

- writing visualization files, which needs its own attachment and retention
  policy

**Conclusion:** Core. The cleanest first extraction candidate.

### Environment loader

**Role:** Reads environment variables and falls back to a vendor-specific
settings file in the home directory.

**Allowed idea:** one central configuration layer in which environment variables
can override file configuration.

**Must be rewritten:**

- Mundsen Agent reads its own configuration and secrets files
- paths are injected and can point to a temporary test environment
- no agent vendor's settings file is used as a general secrets source
- validation returns structured errors and does not mutate the environment at
  import time

**Conclusion:** Core idea, new implementation.

### Audit helper

**Role:** Writes JSONL to hard-coded locations.

**Allowed idea:** best-effort local JSONL audit with defensive serialization and
field limits.

**Must be rewritten:**

- generic name and injected state directory
- no hostname, chat ID, session ID, message text or raw errors by default
- explicit allowlist of audit fields
- private file permissions and safe rotation
- forwarding to any external system is a later, optional module

**Conclusion:** Local audit is core. Forwarding is not.

### Message sender

A separate command line tool that sends one Telegram message. It overlaps with
the Telegram client and is not needed in the first runtime commit.

**Conclusion:** Postponed.

### Bridge tests

**Test contracts that can be recreated with fake data:**

- fallback patterns and circuit breakers
- agent commands and model selection
- continuity, pending interaction, `/new` and `/stop`
- secret sanitization
- parsing of Claude and Codex output
- CLI arguments and session resume
- Telegram formatting, reply context, queue and cancellation
- empty agent reply and user-facing error handling

**Not copied:**

- real names, chat IDs, paths or vendor tokens
- tests for private webhooks or domain integrations
- model prices and currency calculation
- person-specific prompts and texts
- tests that require or can find a real home directory

**Conclusion:** Use as a behaviour reference. Write new tests with an isolated
`HOME` and XDG config, state and cache.

### Design principles and the old VM prototype

The principles for dual-agent fallback, continuity, queue, `/kill` and `/stop`
are generic and can be rewritten. The old prototype gave useful experience with
Lima, interactive CLI sign-in, systemd and idempotent file creation.

These patterns are not carried forward:

- cloning a personal repository
- credentials in a Git remote URL
- automatic installation from `main`
- in-place copying of new runtime files
- automatic restart without an approved release
- private endpoints and personal service names

## Planned code layout

```text
src/mundsen_agent/
├── config.py
├── paths.py
├── audit.py
├── bridge/
│   ├── telegram_client.py
│   ├── telegram_format.py
│   └── runtime.py
├── router/
│   ├── models.py
│   ├── ...
│   └── router.py
├── release.py
└── updater.py
```

The intended direction of dependencies:

```text
paths <- config <- bridge/runtime
  ^         ^          |
  |         |          v
audit <-----+------ router

telegram_format <- telegram_client <- bridge/runtime
```

No module may write files, make network calls or start processes on import.

## Order of extraction

The first code commit contained only the safe leaf modules (`paths`, `config`,
`audit` and `telegram_format`) with their tests, and no Telegram networking,
agent process, instance template, installer, updater or optional module.

After that, the plan was:

1. Router data models, CLI parsers and subprocess control.
2. Sessions and continuity with XDG state and atomic file writing.
3. Routing, fallback and a generic command catalogue.
4. Telegram client and queue runtime.
5. `instance.yaml`, generation of an empty personal instance, and instructions
   connected as data.
6. Native macOS installer and LaunchAgent, with Lima and systemd as a separate,
   optional isolation profile later.
7. Release manifest, metadata check, approval, atomic upgrade and rollback.

Each step has its own tests and privacy gate before the next one.
