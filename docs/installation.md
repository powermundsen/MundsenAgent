# Installation

## Status

The installer, setup, agent authentication and local service are implemented in
the development candidate. `main` should still not be used as a production
runtime until a fresh installation has been verified in a separate OS user or VM
without access to an existing assistant.

## First reference platform

- macOS on Intel or Apple Silicon
- `curl`, `tar` and at least 1.5 GiB of free disk space
- access to the public Mundsen Agent repository or a versioned installer package
- a Claude and/or ChatGPT subscription for the agents you want to use
- your own Telegram bot and one approved private chat

The installer fetches managed Python 3.12 and the official Claude Code and Codex
CLI installations into the chosen Mundsen Agent directory. The computer needs no
local model, GPU or Apple Silicon.

Native macOS is the default. A separate local runtime user is recommended to
limit file access. A Lima Linux VM may become an optional isolation choice for
machines with enough resources. The installer and service handling also run on
Linux, but plain Linux is not considered supported until installation, service
handling and rollback have been tested there.

## Access you need to create

The user or administrator needs:

1. Their own Telegram bot from BotFather.
2. Access to the public Mundsen Agent repository or a controlled installer
   package. Ordinary reading needs no GitHub sign-in.
3. A Claude subscription if Claude is to be used.
4. A ChatGPT subscription if Codex is to be used.

An administrator PAT must not be installed on a user's machine. Private keys and
tokens must never be sent in chat or stored in the repository.

## Two commands from the repository

```sh
git clone https://github.com/powermundsen/MundsenAgent.git "$HOME/MundsenAgent-source"
bash "$HOME/MundsenAgent-source/installer/install.sh" "$HOME/MundsenAgent"
```

A versioned, self-extracting installer package will replace the clone once the
isolated pilot gate has passed. `main` is still only a development source.

The source clone and the runtime directory must never be the same directory. The
installer rejects a runtime inside a Git working copy, unmarked directories that
already contain files, and an invalid Mundsen Agent root marker. This keeps the
instance, configuration and provider sign-in from ending up in the source
repository by accident.

## The installation flow

The installer:

1. Checks operating system, CPU architecture, disk space, `curl` and `tar`.
2. Requires an empty or previously marked Mundsen Agent root and sets mode
   `0700`.
3. Puts Mundsen Agent in a versioned release directory.
4. Installs managed Python 3.12 locally.
5. Runs the official Claude Code and Codex CLI installers in an empty,
   allowlisted environment with their own HOME, XDG and credential directories.

It then starts setup (skip this with `--no-setup`), which:

6. Asks for assistant name, the language the assistant should speak (for example
   `en`, `nb` or `de`), timezone, tone, technical level and preferred agent. It
   then asks about search in older notes, attachments, quiet hours and reminder
   follow-ups. Enter keeps the default.
7. Creates the personal instance without overwriting existing files.
8. Reads the Telegram token hidden, verifies the bot and pairs exactly one
   private chat with a random code.
9. Starts interactive subscription sign-in for the chosen agents.
10. Asks separately whether the assistant may send the first Telegram message.
11. Offers a LaunchAgent on macOS or a systemd user service on Linux.

The installer can be run again, also after an interruption. If one of the two
agent CLIs cannot be downloaded, the installation continues with the other.
Existing personal files are kept. An existing
release with the same version must pass its stored integrity check and is never
silently overwritten or approved anew. An optional Lima installation would be
documented as a separate profile and must not make native hardware an indirect
requirement.

## Installed paths

| Content | Path under the chosen root | Permission |
|---|---|---|
| Mundsen Agent releases | `releases/<version>` | `0700` |
| Active release | `current` | atomic symlink |
| Personal instance | `instance/` | `0700` |
| Runtime configuration | `config/runtime.env` | `0600` |
| Secrets | `config/secrets.env` | `0600` |
| State and logs | `state/` | `0700` |
| Claude runtime and sign-in | `providers/home/` | `0700` |
| Codex runtime and sign-in | `providers/bin/`, `providers/codex/` | `0700` |
| Python and tools | `tools/` | `0700` |

## Personal instance

The first installation creates:

```text
<Mundsen Agent>/instance/
├── instance.yaml
├── AGENTS.md
├── CLAUDE.md
├── AUTONOMY.md
├── MEMORY.md
├── TODO.md
├── reminders.md
├── schedule.md
├── memory/
│   ├── user_profile.md
│   ├── open-threads.md
│   └── setup-wishlist.md
├── skills/
└── skill-drafts/
```

Setup also creates managed provider links:

```text
<Mundsen Agent>/providers/home/.claude/skills/
<Mundsen Agent>/providers/home/.agents/skills/
```

They point to Mundsen Agent's bundled skills and any private skills in
`instance/skills/`. Mundsen Agent handles name collisions and does not touch
unrelated provider skills.

No file contains facts about a real person until the user or the assistant adds
them locally.

## Secrets template

Minimum fields:

```dotenv
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

The public repository needs no token for update discovery. An optional GitHub
credential for a private fork goes in the same private file as
`MUNDSEN_GITHUB_TOKEN`, and must belong to the user.

Non-secret choices live in `config/runtime.env`. Some of the fields:

```dotenv
MUNDSEN_FEATURES=
MUNDSEN_QUIET_HOURS=22-08
MUNDSEN_REMINDER_FOLLOWUPS=0
MUNDSEN_MODULES=
MUNDSEN_UPDATE_CHECK=1
MUNDSEN_UPDATE_REPOSITORY=powermundsen/MundsenAgent
```

`MUNDSEN_MODULES` is empty by default. See [local-health](local-health.md) for
explicitly enabling local health import, and [connectors](connectors.md) for
module settings. The installer never writes a secret value to terminal output.

## Verification

`mundsen-agent health` should show, after a successful installation:

- an active, verified Mundsen Agent release
- a valid instance schema
- private file permissions
- at least one agent CLI installed and signed in
- the Telegram API reachable (with `--network`)
- an active LaunchAgent on macOS or systemd user service on Linux

An unprompted welcome message is only sent after you have confirmed it
separately. Without approval, the first conversation starts when you write.

## Safe test boundary

A changed `HOME` alone is not a safe installation test. A vendor installation
program can still find and change global tools through `PATH` or other inherited
environment variables. Mundsen Agent therefore runs both vendor installations
with `env -i` and a small allowlist.

Developers must never run these installations against a user that already runs
an assistant. Simulated tests can be run locally. Real installation, update and
uninstall must be tested in a disposable OS user or VM without access to an
existing runtime, configuration, memories or sign-in.

## Uninstall

```sh
mundsen-agent uninstall
mundsen-agent uninstall --purge-runtime
```

Add `--yes` to the second when it runs without a keyboard.

The first removes the background service and keeps everything else. The second
also removes, after confirmation, releases, provider programs, tools, cache and
the launch wrapper. The instance, configuration, state and logs are preserved.
Deleting those, including secrets and backups, and revoking any read-only GitHub
access, are separate manual actions. The personal instance is never deleted
implicitly.
