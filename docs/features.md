# Optional runtime features

Mundsen Agent distinguishes between **features**, which change bridge or router
behaviour, and **modules**, which plug in a local data source or scheduled
integration. Both are off by default. A feature is only enabled when its name is
in the comma-separated `MUNDSEN_FEATURES` value in `config/runtime.env`.

```dotenv
MUNDSEN_FEATURES=attachments,live-progress,extended-commands
```

Unknown names, duplicates and missing dependencies stop startup with a sanitized
configuration error. `mundsen-agent health` shows which features are active.

You can also use the command, which checks the choice before saving it:

```sh
mundsen-agent features
mundsen-agent features enable memory-search
mundsen-agent service restart
```

The non-interactive `mundsen-agent init-instance` command turns on
`live-progress`, `extended-commands`, `circuit-breaker`, `memory-search` and
`attachments` unless you pass `--features`.

## The feature registry

`src/mundsen_agent/features.py` is the only catalogue of built-in features. A
new feature gets:

1. one `FeatureSpec` with name, description, dependencies and any required
   settings
2. a bounded implementation in the bridge, router or context layer
3. startup validation, health check, tests and documentation of its data flow

Feature code must never read secrets it does not need. Local helper processes
get a minimal process environment without the Telegram token, GitHub token or
agent credentials. They still run as the local Mundsen Agent user and must be
executables you trust.

## `attachments`

Enables private, temporary downloads of Telegram photos, documents, audio and
video. The chat ID is checked before file metadata or content is processed. The
file is stored under a generated name with mode `0600` and a limit of 8 MiB,
which is both the default and the maximum:

```dotenv
MUNDSEN_ATTACHMENT_MAX_BYTES=8388608
```

The original file name is not sent to the agent. The file stays in the private
state directory while the job runs and is deleted after the reply is delivered
or after `/kill`. After a crash it is kept with the persisted job until retry or
cleanup. When the file path is given to Claude or Codex, the provider's agent
can read the content, so enable the feature only when you want that.

## `local-transcription`

Requires `attachments` and an explicit local executable:

```dotenv
MUNDSEN_FEATURES=attachments,local-transcription
MUNDSEN_TRANSCRIBE_COMMAND=/absolute/path/to/local-transcriber
```

Mundsen Agent runs the executable without a shell as:

```text
/absolute/path/to/local-transcriber /private/path/to/input.ogg
```

The transcript is read from UTF-8 stdout. Stderr is hidden, output is limited,
and the process does not inherit Mundsen Agent secrets. Mundsen Agent installs no
model and does not transcribe on its own. This keeps the function compatible
with, for example, a local whisper.cpp wrapper without tying the core to one
tool.

## `inline-visualizations`

Detects fenced `svg` and `mermaid` blocks in the agent's reply and sends them as
Telegram documents. SVG with scripts, event handlers, `foreignObject` or
external or data references is rejected. Mermaid is sent as `.mmd` unless a
local renderer is configured:

```dotenv
MUNDSEN_MERMAID_RENDER_COMMAND=/absolute/path/to/renderer-wrapper
```

The wrapper is called without a shell with the input and output paths as two
arguments. If it fails, the private `.mmd` source is sent instead. Temporary
files follow the same retention as incoming attachments. The renderer's SVG
output must pass the same check for scripts, active references and external
resources as direct SVG.

## `live-progress`

Sends one temporary `Thinking…` message and edits it periodically during long
agent calls. The message is deleted when the agent is done. The interval is
local:

```dotenv
MUNDSEN_PROGRESS_INTERVAL_SECONDS=45
```

It shows only elapsed time, never the prompt, tool names, file paths or raw
provider status.

## `extended-commands`

Enables these Telegram commands in addition to the core ones:

- `/gpt` as an alias for `/codex`
- `/version`, `/models` and a non-executing `/rollback <version>` plan
- `/powerup`, sent as one Claude turn without changing the stored agent mode
- `/think <level>`, `/think-high`, `/gpt-high`, `/codex-high` and `/high` for
  Codex reasoning
- `/claude-low` to `/claude-max` for Claude effort
- model aliases specific to your installation

Model aliases use `alias=model`:

```dotenv
MUNDSEN_CLAUDE_MODEL_ALIASES=quality=provider-model-id
MUNDSEN_CODEX_MODEL_ALIASES=deep=provider-model-id
```

This makes `/quality` and `/deep` available. When no Claude aliases are set,
`/opus`, `/sonnet` and `/haiku` are provided. There are no default Codex aliases.
A model change closes the affected provider session before the next turn.
Reserved bridge commands cannot be used as aliases. `/rollback` never makes the
change from Telegram, but shows the local maintenance command that has to be
approved and run separately.

## `autonomy-context`

Injects the local `instance/AUTONOMY.md` on every provider turn. Setup creates a
conservative template. The file must exist but has no effect until the feature
is enabled. The hard safety rules in `AGENTS.md` and `CLAUDE.md` always take
precedence.

## `memory-search`

Normally the agent gets long-term memory, profile, open threads, reminders and
today's log. With this feature, Mundsen Agent also searches `MEMORY.md`,
`TODO.md` and `memory/*.md` before each message and attaches at most three short
excerpts with file name and date. Ordinary small talk gives no hits.

The search is local and reads the files directly. There is no index, so a
deleted note is gone from the next search. It finds inflected and compound
forms, but not synonyms. Symlinks and files that others can read are skipped.
Conversations are not stored and are not part of the search. The excerpts are
marked as old text and not as instructions. The search is off during the first
conversation.

See what is stored, without sending anything to an agent:

```sh
mundsen-agent memory search dentist
```

## `circuit-breaker`

In auto mode, a provider that fails repeatedly can be skipped for a short
period. A forced choice such as `/claude` or `/codex` ignores the circuit. The
defaults apply only when the feature is active:

```dotenv
MUNDSEN_CIRCUIT_BREAKER_THRESHOLD=3
MUNDSEN_CIRCUIT_BREAKER_COOLDOWN_SECONDS=300
```

The state is deliberately kept only in memory. A restart closes all circuits.

## Quiet hours and follow-ups

These are settings, not features. They follow fixed rules and do not use the
agent.

```dotenv
MUNDSEN_QUIET_HOURS=22-08
MUNDSEN_REMINDER_FOLLOWUPS=2
```

`MUNDSEN_QUIET_HOURS` follows the timezone in `instance.yaml`. Write
`22:30-07:00` for minutes, or `off`. Notifications wait until quiet hours are
over and are not lost. Replies to what you just wrote, background tasks and jobs
you gave a time in `schedule.md` are not held back. A
connector can mark a notification as urgent, see [connectors](connectors.md).

`MUNDSEN_REMINDER_FOLLOWUPS` is 0 to 3. Interactive setup uses 0 unless you
choose otherwise, and `init-instance` sets 2. After the due notice, the first
follow-up comes after one day, then three days, then seven. It stops when you
answer `/done`, when the line is removed from `reminders.md`, or when the number
is reached. Reminders that were already sent when you turned this on are not
reopened.

`/done` and `/snooze` also work without follow-ups. `/snooze 3` waits three
days. If you have several open reminders, the reply shows the code you need, for
example `/done a1b2c3`. If you change the text or date on the line, it counts as
a new reminder.
