# From a fresh clone to your own assistant

Not a developer? Give [BUILD.md](../BUILD.md) to Claude Code or Codex instead.

This is the short path. You get an assistant in Telegram that runs on your own
computer, remembers what you tell it and uses the subscription you already have.
It starts completely empty. Everything it knows about you comes from you.

> **Read this first.** There is no finished release yet. The installation is
> tested with simulated providers, but not from start to finish with a real
> sign-in on a clean machine. Use a separate local user or a virtual machine,
> not an account with important files.

## What you need

- macOS or Linux with at least 1.5 GiB of free space
- a Claude or ChatGPT subscription, preferably both
- Telegram on your phone

You need no API key, and nothing is billed per message.

## 1. Get the code and start the installation

```sh
git clone https://github.com/powermundsen/MundsenAgent.git "$HOME/MundsenAgent-source"
bash "$HOME/MundsenAgent-source/installer/install.sh" "$HOME/MundsenAgent"
```

The first folder is source code. The second is your private assistant. Keep them
apart, and never put the private folder in a public repository.

## 2. Answer the questions

| Question | Advice |
|---|---|
| Name, language, timezone, tone, technical level | Choose what you like. The language is what the assistant speaks, for example `en`, `nb` or `de`. The timezone drives reminders |
| Preferred agent | `auto` is fine |
| Search older notes | Useful after a few weeks. Up to three short excerpts are then sent with the message to Claude or OpenAI |
| Photos and documents | Turn on if the assistant should be able to read what you send |
| Quiet hours | Default is 22 to 08. Reminders wait until they are over |
| Follow-ups | How many times you want to be reminded again until you say something is done. 0 is off |
| Telegram bot | Create a new one with `@BotFather` and paste the token when asked. It is not shown |
| Sign-in | Sign in with your own subscription in the browser |

Press Enter to keep the default. Everything optional is then off.

## 3. Get acquainted

The assistant opens with a conversation, not a form. It asks what you are
called, how you want answers, what you need help with and what it should stay
away from. Write `/skip` to skip it. The answers are stored as ordinary text
files in `instance/`, and you can read, correct and delete them whenever you
like.

## 4. Check that everything works

```sh
"$HOME/MundsenAgent/bin/mundsen-agent" health --network
```

Then try this in Telegram:

1. "Remember that I like short answers."
2. "Remind me to water the plants tomorrow."
3. `/new`, and then "What do you know about me?"

The answer to the last one should build on what you just said.

## What it can do

| Ability | Status | How to get it |
|---|---|---|
| Chat in Telegram, switch between Claude and Codex | On | `/claude`, `/codex`, `/auto` |
| Remember profile, open threads and today's notes | On | Tell it |
| Reminders by date | On | "Remind me to …". They have a date, not a time of day |
| `/done` and `/snooze` on reminders | On | `/snooze 3` waits three days |
| Quiet hours | On, 22 to 08 | `MUNDSEN_QUIET_HOURS` |
| Follow-up until something is done | Off | `MUNDSEN_REMINDER_FOLLOWUPS=2` |
| Search in older notes | Off | `features enable memory-search` |
| Photos and documents | Off | `features enable attachments` |
| Progress during long replies | Off | `features enable live-progress` |
| Your own recipes for recurring tasks | Ready | Put a skill in `instance/skills/<name>/SKILL.md` and restart the service. A skill that fails the security scan or has the same name as a bundled one is not switched on |
| Training analysis from Apple Health | Off | [local-health](local-health.md) |
| Voice messages | Needs your own program | [features](features.md) |
| Morning brief, weekly summary and other recurring jobs | Optional | Lines in `instance/schedule.md`, or ask the assistant to add them |
| Long tasks in the background | On | `/background <task>`, `/jobs` |
| Switch on a draft skill | On | `/skill <name>` |
| Grok, local model | Off | [BUILD.md](../BUILD.md), step 5 |
| Calendar and email (read-only) | Off | `mundsen-agent connect calendar` or `email` |
| Backup and system check | On | `/backup`, `/check` |
| Smart home and monitoring | Needs your own program | [connectors](connectors.md). Only the connection point is included |
| Web search, shopping, sending email and messages to others | Not built | |

The command to turn something on is for example:

```sh
"$HOME/MundsenAgent/bin/mundsen-agent" features
"$HOME/MundsenAgent/bin/mundsen-agent" features enable memory-search
"$HOME/MundsenAgent/bin/mundsen-agent" service restart
```

Settings in capital letters are changed in `config/runtime.env`.

## Setup for daily use in Telegram

Once the basic setup answers in Telegram, open `config/runtime.env` in your own
installation. Update these values. If you have already turned on other features,
keep them in the same comma-separated list.

```dotenv
MUNDSEN_FEATURES=live-progress,extended-commands,circuit-breaker
MUNDSEN_QUIET_HOURS=23-07
MUNDSEN_REMINDER_FOLLOWUPS=2
```

This gives you a progress message during long replies, model selection with
`/models`, a pause for an agent that fails repeatedly in auto mode, and
follow-up of open reminders. Use `/done` when a reminder is finished. Quiet
hours follow the timezone you chose during setup.

Add `memory-search` if you want older notes brought into the conversation.
Relevant excerpts then go to the agent that answers. Add `attachments` if you
also want to send photos and documents to the agent.

Run these commands as the user who installed Mundsen Agent:

```sh
"$HOME/MundsenAgent/bin/mundsen-agent" service restart
"$HOME/MundsenAgent/bin/mundsen-agent" health
```

Try `/models` in Telegram and create a reminder with a made-up task. To undo,
restore the previous values and restart the service.

Use your own Telegram bot and your own subscriptions. Build up profile and
memory in your own conversation. When sharing your setup, sharing this recipe is
enough. Keep `config/secrets.env`, `instance/`, logs and attachments in your
private installation. For your own calendars, smart home and notifications, use
the [connection point for local programs](connectors.md) with your own access.

## What is private

The notes stay on your computer. Your messages go through Telegram, and the
message plus relevant notes are sent to Claude or OpenAI when the assistant
answers (or to xAI if you set up Grok). The project has no server and receives
no copy.

Claude can reach only the notes folder and the attachments you send. Codex has
broader read access. Read the
[tool boundary](../SECURITY.md#tool-boundary-per-agent) before you choose, and
[privacy](../PRIVACY.md) for the whole data flow.

## When something does not work

| Problem | Try |
|---|---|
| No replies | `mundsen-agent health`, then `mundsen-agent service restart` |
| "The agent must sign in again" | `mundsen-agent auth all` |
| It has forgotten something | `mundsen-agent memory search <word>` shows what is stored |
| `health` complains about a note | The file can be read by others. Run `chmod 600` on it |
| A reminder did not arrive | `mundsen-agent health` shows lines it does not understand |

`mundsen-agent` is in `bin/` in the private folder.
