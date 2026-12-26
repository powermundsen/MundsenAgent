# Privacy

## Basic principle

Mundsen Agent distributes code, not people. A personal instance belongs to the
user and must not be uploaded to Mundsen Agent, a central service, or another
user's installation.

## Data categories

Mundsen Agent distinguishes between:

| Category | Examples | Storage |
|---|---|---|
| Platform code | bridge, router, installer, standard skills | versioned Mundsen Agent release |
| Personal instance | persona, profile, memory, open threads, reminders | local instance directory, never Mundsen Agent Git |
| Secrets | bot token, chat ID, deploy key, integration tokens | local secrets file or the tool's own credential store |
| Runtime state | session IDs, queue, recent exchanges, job results, attachments, temporary files | local state directory |
| Operational logs | time, component, result, error category | local log directory |

No example configuration or test fixture may contain data from a real person or
installation.

## Data flow

When the Telegram module is active:

1. Telegram delivers a message to the local bridge.
2. The bridge rejects every chat ID that is not explicitly allowed.
3. The router sends the message to Claude Code or Codex CLI, or to Grok or a
   local model if you have switched one on. It adds context from the instance:
   long-term memory, user profile, open threads, reminders, today's work log,
   and the output of enabled modules.
4. The reply is sent back through Telegram.
5. Local memory is updated only when the agent and the user's instructions
   require it.

With automatic fallback, the same message may be sent to more than one agent
provider if the first one fails. This also happens when you have chosen an agent
and it hits a usage limit. To keep continuity, the router stores the last six
exchanges (shortened) locally and sends them along to an agent that takes over
or has no session. `/new` and `/stop` delete them.

Scheduled and background jobs, including the optional nightly self-improvement,
send the same kind of context to an agent provider without an incoming message.

Claude, OpenAI, xAI, and Telegram process data under the terms of your own
accounts. Mundsen Agent runs no intermediary cloud service and receives no copy.

Optional modules may add more local or external data flows. Each module must
document its data sources, recipients, storage, and deletion before it can be
enabled. The bundled connectors fetch your calendar from its ICS link, or the
sender, date, and subject of unread mail over IMAP, and that text goes to the
agent provider as context.

When `local-health` is enabled, the Apple Health XML and the SQLite database
stay local. Mundsen Agent generates a limited training summary, including
workouts and the latest values of selected health metrics. This summary is sent
to the chosen agent provider when the agent replies, like other explicit
instance context. Mundsen Agent does not send the raw database, export file, or
import ID. An agent with a shell can still read local files, see
[the tool boundary](SECURITY.md#tool-boundary-per-agent).

When `attachments` is enabled, an allowed Telegram attachment is downloaded to
private runtime state after the chat check. The original filename is replaced
with a generated name (only the extension is kept). The file may be passed to
the chosen agent as a local file path and is deleted after the reply has been
delivered or the job is cancelled. After a crash or a failed delivery, it is
kept only together with the persisted job until a retry or an explicit queue
clear.

`local-transcription` sends audio to a trusted local executable and injects
only the transcription into the agent. `inline-visualizations` stores generated
SVG or Mermaid files in the same temporary state area and deletes them after
delivery. Neither of these two is on by default.

When `memory-search` is enabled, up to three short excerpts from older notes
are sent along with the message to the chosen agent provider, also on fallback
to the other. The search itself is local and stores no index. Messages and
replies are not searched. `mundsen-agent init-instance`, used by the build
guide, enables `memory-search` and `attachments` unless you pass another
`--features` list. `mundsen-agent setup` asks about both and leaves them off by
default.

The agent is also told which optional features are on, so that it does not
promise something that is off. It does not get the configuration values.

The status of reminders (notified, snoozed, or done) is stored locally with a
derived code and dates, without the reminder text.

## Local storage

The portable installation keeps all Mundsen Agent data under the directory the
user chooses:

- personal instance: `<Mundsen Agent>/instance`
- configuration and secrets: `<Mundsen Agent>/config`
- runtime state and logs: `<Mundsen Agent>/state`
- cache and downloaded tools: `<Mundsen Agent>/cache` and `<Mundsen Agent>/tools`
- separate CLIs, their credential storage, and their own session history:
  `<Mundsen Agent>/providers`

The operating system's service registration lives in the user's ordinary
LaunchAgents or systemd directory and contains only command and runtime paths,
not secrets or personal notes.

The instance is backed up every night to `<Mundsen Agent>/state/backups`, or to
a folder you choose with `MUNDSEN_BACKUP_DIR`. The 14 newest copies are kept.
Backups do not include tokens. They are **not encrypted** unless you set
`MUNDSEN_BACKUP_PASSPHRASE_FILE`.

The instance directory may be its own private Git repository if the user
chooses. The installer and updater must never do this automatically.

Secret files must have mode `0600`. Directories containing secrets, runtime
state, or attachments must have mode `0700`.

## Logs and audit

The standard audit log must contain only what is needed for operations:

- timestamp
- component and event type
- chosen agent, model, and mode
- duration, result, and sanitized error category
- counts such as tokens, queue depth, and number of attachments, and HTTP status

Message text, prompts, replies, attachment content, tokens, and personal
profile fields must not be logged by default. Debug logging with conversation
content must be explicit, time-limited, and explained to the user before it is
enabled.

This applies to logs. Runtime state does hold content: queued messages and
replies until delivered, the recent exchanges described above, and the answers
of scheduled and background jobs, which stay in
`<Mundsen Agent>/state/automations/results` until you delete them.

## Updates

The weekly update check fetches GitHub release metadata and the small,
machine-readable release manifest from a controlled GitHub Release. Mundsen
Agent does not send the local version, module choices, machine identity, or
usage data back. Set `MUNDSEN_UPDATE_CHECK=0` to turn the check off.

Updating is one-way:

- new platform code can be downloaded
- personal configuration and data are not uploaded
- an upgrade is not installed without explicit approval

## Telemetry

Mundsen Agent has no central telemetry, analytics, crash reporting, or user
tracking. An optional observability module must point to a recipient the user
controls and be off by default.

## Export and deletion

The user can export the personal instance directory as ordinary text files.
Complete local deletion requires removing the instance, secrets, state, cache,
logs, the `providers` directory, and any backups. Telegram, Claude, OpenAI, and
xAI may have their own retention rules that are outside Mundsen Agent's
control.

## Contributions and test data

Before commit and release, the repository and history must be scanned for:

- names, addresses, email, phone numbers, and chat IDs
- absolute local paths and usernames
- hostnames, private domains, internal IPs, and device names
- tokens, passwords, OAuth data, and credential-bearing URLs
- conversations, memories, attachments, and logs

`installer/privacy-scan.py` covers only part of this list: home-directory paths,
GitHub and Telegram tokens, private IPv4 addresses, some runtime file names, and
a few reserved identifiers. Scanning files does not see commit metadata, so also
run `python3 installer/privacy-scan.py --commits origin/main..HEAD`, which
checks author, committer, and message for private email addresses.

Automated scanning does not replace manual review.
