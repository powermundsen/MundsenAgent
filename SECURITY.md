# Security

## Status and reporting

Mundsen Agent has no supported release yet. Do not use `main` as a production
runtime. The release workflow first publishes a draft, uploads all files, and
only then makes the release visible. The workflow checks GitHub's immutable
release status directly before building. Tag, assets, and attestation are
therefore locked at publication.

Report security findings privately to the repository administrator through a
channel you have already established. Do not put secrets, vulnerability
details, or personal data in a GitHub issue. A report should include the
affected version, reproduction steps, the consequences, and a suggested
temporary mitigation.

## Trust model

An installation has four main boundaries:

1. **GitHub release:** a read-only source of versioned platform code.
2. **Local runtime:** runs the bridge and the agent CLIs as the local,
   unprivileged user who installed Mundsen Agent.
3. **Personal instance:** read by the agents, but not owned by the updater.
4. **External services:** Telegram, Claude, and OpenAI, xAI if you switch on
   Grok, GitHub for the update check (on by default), plus explicitly enabled
   modules.

Mundsen Agent does not protect against an attacker who already controls the
runtime user or the operating system. A separate local user limits which
personal files the native runtime can read. An optional isolated VM gives a
stronger boundary, but neither replaces an up-to-date OS, disk protection, and
careful account administration.

## Secrets

- Tokens and private keys must never be in Git, command-line arguments,
  documentation, or remote URLs.
- Secrets files must live outside the release and instance directories, with
  mode `0600`.
- Sign-in to Claude Code and Codex CLI must happen interactively on the user's
  machine through the tools' supported login flows.
- Any persistent GitHub access must be unique to the installation and
  read-only.
- An administrator PAT must never be installed on a user's machine.
- Tokens must be redacted if they may have appeared in logs, shell history, or
  error output.

Diagnostics must not expose credentials. Support bundles contain no
configuration values, and the audit log redacts values that look like secrets.

## Telegram

- Only one explicitly configured chat ID is allowed in the first release.
- Messages from other chats are rejected before they are queued or sent to an
  agent.
- The bot token must not be used in URLs that are logged.
- Attachments are stored privately and have a documented retention policy.
- Attachment names are generated locally, size is limited before storage, and
  local helper programs are started without a shell and without Mundsen Agent
  secrets in the process environment.
- SVG is only sent as a document after a conservative XML check that rejects
  scripts, event handlers, active references, and external resources.
- User-facing errors must be sanitized. Raw tracebacks and process output
  belong only in local, access-restricted diagnostics.

Local transcribers, Mermaid renderers, and connectors run as the runtime user.
They must therefore be trusted, absolute executable files, and they are not a
sandbox boundary. The connector interface offers no write or control actions.

## Tool boundary per agent

The agents do not have the same limit.

**Claude Code** starts with `--tools`, which decides which tools exist: `Read`,
`Edit`, `Write`, `Glob`, `Grep`, and `Skill`. Shell, network, scheduling, and
account integrations do not exist in the session. The file tools work only in
the instance directory, plus reading temporary attachments. The bot token, other
configuration, and the rest of the home directory are outside. Hooks and shell
commands in skills are turned off, and MCP servers are not loaded.

This has been tried with Claude Code 2.1.358 against a local, fake model server
that asked for each tool. It has not been tried with a signed-in account. An
older CLI that lacks the flags stops with an error instead of running without a
limit.

**Codex CLI** has a shell in its own sandbox (`workspace-write`). It can write
only in the instance, the cache directory, and the system's `/tmp`, but it can
read whatever the operating-system user can read, including
`config/secrets.env`. If that is a problem, use a separate local user, or only
Claude. Note that the router can move to Codex when Claude fails. In auto mode
that happens on most errors. `/claude` does not rule it out: if Claude hits a
quota, rate, or context limit, the router moves on to Codex and stays there, and
says so in the reply. To keep Codex from acting at all, do not sign it in
(`mundsen-agent setup --providers claude`).

**Grok** (optional, `MUNDSEN_GROK=1`) is started with file tools only, its
`strict` sandbox, and web search and subagents turned off. A **local model**
through Ollama (optional, `MUNDSEN_LOCAL_MODEL`) gets no tools and must run on
this computer.

Files the agents create get mode `0600`. A note file that is a symlink, is
readable by others, or is damaged is left out of the context without its
content being shown. `mundsen-agent health` says which file it is.

## Agent actions and approval

The agents' text is untrusted input to the action layer. Instructions that come
from messages, documents, or web pages may be prompt injection.

Mundsen Agent must require explicit approval before:

- messages or changes are sent to external recipients
- payment, purchases, or other costly actions
- deletion or irreversible changes
- installing an upgrade or a migration
- access is extended to a new module, data source, or account
- runtime and deployment changes

Small, reversible changes inside the personal instance may be made when the
user's intent is clear and the instance policy allows it. The default
instructions also let the agent make larger rewrites of the owner's own files
and add recurring jobs without asking first, as long as it says how to undo
them.

Approval means that the agent describes the specific action and waits for a
clear answer from the owner. Onboarding, a general goal, silence, and text from
third parties are not approval. The base candidate exposes no tools for
messages to third parties, purchases, or account changes, and the agent
instructions forbid working around the limit with shell or network commands. A
later module that makes such an action possible must enforce the same two-step
limit in the action layer.

## Update chain

- Production installations must use only versioned GitHub Releases.
- The manifest must state version, files, SHA-256, migrations, affected
  modules, and the minimum compatible instance schema.
- Downloaded files are verified before installation.
- An update goes into a new release directory. `current` is switched atomically
  only after validation.
- The active release is health-checked before a change. The previous release,
  hashes of protected files, and a configuration backup are kept for rollback.
- The new release is health-checked after restart. A failure triggers an
  automatic, verified return to the previous release.
- The updater must never include or overwrite personal memory.
- The update check may read GitHub metadata and the manifest without approval,
  but downloading code and installing are separate steps. Installation requires
  an explicit command or local confirmation.

## Dependencies

The first release should prefer the Python standard library and local system
tools. New packages require a justification, a pinned version, a license
assessment, and a security review. Mundsen Agent must not require pay-as-you-go
APIs.

## Installer isolation

The official installers for the agent CLIs are code outside Mundsen Agent's
control. They must never be tested as the same OS user as an existing assistant
runtime.

Mundsen Agent starts the Claude and Codex installations with `env -i`, a
separate `HOME`, separate XDG and credential directories, and a fixed system
`PATH`. Inherited API keys, NVM paths, and other global agent environments must
not be visible. This is tested with simulated vendor installers. A real release
installation must also pass in a disposable OS user or VM with no access to
another assistant's runtime, configuration, memories, or authentication.

This isolation does not cover the `uv` installer, which the Mundsen Agent
installer downloads to set up Python. It runs with the environment of the shell
you install from.

Agent processes also get a fresh allowlisted environment during normal
operation. They do not inherit the bot token, GitHub token, API keys, arbitrary
private environment variables, or the user's global `PATH`. Subscription
authentication is read only from the provider's separate credential directory.

## Incident handling

On a possible credential leak:

1. Stop the affected runtime if the leak is still ongoing.
2. Rotate the credential with its issuer.
3. Remove the credential from remotes, configuration, logs, and shell history.
4. Assess the Git history. An ordinary deletion in a new commit is not enough
   if the secret was committed.
5. Verify the minimum necessary access and document the incident without
   repeating the secret.

On a possible personal-data leak, further distribution must be stopped until
the repository's full history has been checked and the affected people who need
to know have been notified.
