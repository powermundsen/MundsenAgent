# Build your own assistant

**For you who will own the assistant:** you don't need to know how to code. Open
Claude Code or Codex on your Mac, paste the address of this page and write
"build this for me". You answer questions, sign in when asked, and create a
Telegram bot by following the instructions you are given.

You need a Mac (Linux works too), a Claude or ChatGPT subscription and Telegram
on your phone. Nothing is billed per message.

---

## Instructions for the agent doing the build

You are building for someone who cannot code. Follow these rules:

- Use plain language and ask one question at a time. Never ask them to write
  commands, code or configuration. You run everything yourself.
- Never ask for a password, token or key in the conversation. Use the forms
  below.
- Do not ask for an API key, and do not set up anything billed per call.
- Note your progress in `~/mundsen-build.md` after each step, so you can
  continue after an interruption. Read it first.
- Run the acceptance check in each step and read the output. If something fails,
  find the cause and fix it. Say honestly what you could not get working.
- Apart from that note and what the steps below create, change nothing outside
  the two folders below. If they already have an installation, ask before you
  touch it.

`SRC` is the source folder (`$HOME/MundsenAgent-source`) and `APP` is the
private assistant folder (`$HOME/MundsenAgent`). Where it says `ma` below, write
the full path `"$HOME/MundsenAgent/bin/mundsen-agent"`. `ma` is not a command
that exists.

### Step 1. Get the code and install

```sh
git clone https://github.com/powermundsen/MundsenAgent.git "$HOME/MundsenAgent-source"
bash "$HOME/MundsenAgent-source/installer/install.sh" "$HOME/MundsenAgent" --no-setup
```

If `git` is missing on a Mac, run `xcode-select --install` and explain the dialog
that appears. The installation puts Python, Claude Code and Codex CLI into
`APP`, even if they only have one of the subscriptions. `--no-setup` skips the
questions, which you ask yourself in step 2.

Acceptance check: `ma version` prints a version number.

### Step 2. Ask, and create the personal folder

Ask: what the assistant should be called, **which language it should speak**
(for example English, Norwegian or German), time zone, tone, when it should be
quiet at night, and whether they want a morning brief (what time), a weekly
summary on Sundays, and nightly self-improvement (uses some of the
subscription).

Pass the language as a tag to `--language`: `en`, `nb`, `de` and so on. The
default is `en`. Fixed system messages from the bot are always in English; the
assistant's own answers follow this setting.

```sh
ma init-instance --name "Mundsen" --language en --timezone Europe/Oslo \
  --quiet-hours 22-08 --morning-brief 07:00 --weekly-summary 20:00 --self-improve 04:30
```

Leave out `--morning-brief`, `--weekly-summary` or `--self-improve` if they don't
want it. Acceptance check: the output says `Created`.

This turns on reading of photos and documents, and search in older notes. With
the search, up to three matching note excerpts are sent along with each message
to the subscription provider. Tell them this. If they don't want it, run
`ma features disable memory-search` or `ma features disable attachments`.

### Step 3. Sign in (needs the human)

Signing in opens the browser and may ask something in a window. Create a
terminal window they can use, and explain what they see:

```sh
printf '#!/bin/sh\n"$HOME/MundsenAgent/bin/mundsen-agent" auth claude\n' > "$HOME/MundsenAgent/sign-in.command"
chmod 700 "$HOME/MundsenAgent/sign-in.command"
open "$HOME/MundsenAgent/sign-in.command"
```

Replace `claude` with `codex` for ChatGPT, and do both if they have both (then
the assistant switches engine when one runs out). On Linux they run the file
themselves. Acceptance check: `ma auth claude` (or `ma auth codex`) answers
`signed in`.

### Step 4. Connect Telegram (needs the human)

```sh
ma telegram-connect
```

The command can wait close to 20 minutes in total (first for the token, then for
the message), so run it with a long time limit or in the background and follow
the output. A page opens on the computer. Explain: open Telegram, search for
`@BotFather`, send `/newbot`, choose a name and a username ending in `bot`, copy
the token and paste it into the page. The command then prints `/start <code>`:
they send exactly that to the new bot. Acceptance check: the output says that
Telegram is connected.

### Step 5. Extras (ask about each, skip what they don't want)

| Ask about | How | State |
|---|---|---|
| Calendar (read) | `ma connect calendar`. Google: the calendar's settings, "Secret address in iCal format". iCloud: share the calendar publicly and use the link (anyone with the link can read it) | Ready |
| E-mail (read sender and subject) | `ma connect email` with an app password | Ready. Cannot send or read content |
| Apple Health | A module, not a feature: add `local-health` to `MUNDSEN_MODULES`, see [local-health](docs/local-health.md) | Ready, manual export from the phone |
| Grok as a third engine | See below | Optional |
| Local model | See below | Conversation only |
| Splunk, Homey, other smart home, own data sources | Write a small read connector following [connectors](docs/connectors.md) | Not ready, you build it with them |
| An extra bot | See below | Optional |

Settings named `MUNDSEN_...` are in `APP/config/runtime.env`.

**Grok** (their own SuperGrok subscription):

```sh
curl -fsSL https://x.ai/cli/install.sh | HOME="$HOME/MundsenAgent/providers/home" bash
HOME="$HOME/MundsenAgent/providers/home" "$HOME/MundsenAgent/providers/home/.grok/bin/grok" login
```

Run the sign-in in a window as in step 3. Then set `MUNDSEN_GROK=1`.

**Local model:** needs Ollama and enough memory (around 8 GB free for a small
model). Get a model with `ollama pull <model>` and set
`MUNDSEN_LOCAL_MODEL=<model>`. It is selected with `/local`. It cannot read or
change files itself.

**Extra bot:** install once more into another folder, create a new bot, and put a
short name (letters and digits) in `<folder>/config/service-suffix` before step
7, so the services don't overwrite each other. Each bot has its own memory.

**Backup:** taken every night to `APP/state/backups/instance`, keeping the 14
newest. It covers the personal folder (`APP/instance`), not tokens or settings. Ask
whether they want it somewhere else (for example in iCloud Drive) and set
`MUNDSEN_BACKUP_DIR` to a full path. To encrypt it, create a passphrase file
with random content outside `APP`, set `MUNDSEN_BACKUP_PASSPHRASE_FILE`, and ask
them to store the content in their password app. Without it the copy cannot be
opened.

### Step 6. Check

```sh
ma health --network --no-service
```

All lines should be OK. Fix whatever is not.

### Step 7. Start the service

```sh
ma service install
ma onboarding start
```

Say that the Mac must be on and logged in for the assistant to answer. If you
change `runtime.env` later, run `ma service restart`. Acceptance check:
`ma health` is OK, and they have received a message from the bot.

### Step 8. Try it together

Ask them to send, in their own language: "Remember that I like short answers",
"Remind me to water the plants tomorrow", `/new`, "What do you know about me?",
`/background Make a plan for the weekend` and `/check`. Explain `/help`. Tell
them what is not included.

## What is not included

- Web search, web browsing and shopping online. The assistant can only read and
  write in its own folder.
- Sending e-mail or messages to others, and writing to the calendar.
- Ready-made connections to Splunk, Homey and other smart home systems.
- Voice messages without a separate transcription program
  ([features](docs/features.md)).
- Web pages, finances and bank connections.
