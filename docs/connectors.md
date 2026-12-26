# Optional local connectors

Calendar, email, morning brief, observability and smart home differ between
installations. Mundsen Agent therefore contains no private endpoints, account
names, device names or credentials. Instead, five functional but disabled
connector slots are ready in the module registry:

| Module | Local executable |
|---|---|
| `calendar` | `MUNDSEN_CALENDAR_COMMAND` |
| `email` | `MUNDSEN_EMAIL_COMMAND` |
| `morning-brief` | `MUNDSEN_MORNING_BRIEF_COMMAND` |
| `observability` | `MUNDSEN_OBSERVABILITY_COMMAND` |
| `smart-home` | `MUNDSEN_SMART_HOME_COMMAND` |

Activation is explicit:

```dotenv
MUNDSEN_MODULES=calendar,observability
MUNDSEN_CALENDAR_COMMAND=/absolute/path/to/calendar-connector
MUNDSEN_OBSERVABILITY_COMMAND=/absolute/path/to/observability-connector
```

The executable must be an absolute, non-symlinked file. It is started without a
shell and with a minimal environment that does not contain the Telegram token,
GitHub token or provider credentials. It still runs as the local Mundsen Agent
user, so it must be an executable you trust.

Two ready-made read-only connectors are included:

- `mundsen-agent connect calendar` takes a secret ICS link and gives the agent
  the next 8 days. Moved or cancelled single occurrences of a repeating event
  are not handled.
- `mundsen-agent connect email` uses IMAP and gives the date, sender and subject
  of up to 20 unread messages, never the body.

You enter the values in a form on your own computer, and they are stored in
`config/connectors/` with mode 0600. The bundled connectors send no
notifications.

## Command contract

The same executable supports four operations:

```text
connector context
connector health
connector notifications 2026-08-18T06:30:00+00:00
connector ack module:key
```

- `context` writes at most 64 KiB of UTF-8 context to stdout. The content is
  injected into the chosen agent, so it must be a deliberate, limited summary.
  The context from all modules together is cut at 32,000 characters.
- `health` returns exit code 0 when the local backend is ready.
- `notifications` writes a JSON list of `{ "key": "module:id", "text": "..." }`.
  At most 20 notifications are accepted per check. The key must start with the
  module name and use only lowercase letters, digits and `_ . : -`. The text is
  limited to 4000 characters.
- `ack` records that one notification has been delivered. The connector must
  then not return the same notification again.

Each call times out after 30 seconds.

Notifications are held back during quiet hours and fetched again afterwards, as
long as the connector still returns them. Use a key of the form
`module:urgent:id` for something that must get through at once, such as a water
leak.

Notifications are off even when the module is active. They are enabled per
connector:

```dotenv
MUNDSEN_CALENDAR_NOTIFICATIONS=1
MUNDSEN_EMAIL_NOTIFICATIONS=1
MUNDSEN_MORNING_BRIEF_NOTIFICATIONS=1
MUNDSEN_OBSERVABILITY_NOTIFICATIONS=1
MUNDSEN_SMART_HOME_NOTIFICATIONS=1
```

The connector boundary offers only context, health and notifications. It offers
no calendar writing, messaging, smart home control or other actions. A later
action module must have a separate two-step approval contract.

## Adding a new connector

A new built-in connector needs one registration in
`builtin_module_registry()` and its settings in `RUNTIME_DEFAULTS`. Use
`connector_factory()` when the contract above is enough. A Python implementation
of its own is only needed when the module needs other local state or data
processing. Every module must document its data source, agent context, local
storage, notifications, deletion and any external recipients before it can be
enabled.
