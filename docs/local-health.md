# Local health and training analysis

`local-health` is an optional module for training trends without a server or a
paid API. The module is off by default.

## Data flow

1. You export Apple Health data from the Health app on your iPhone.
2. You unpack `export.zip` locally and hand `export.xml` explicitly to Mundsen
   Agent.
3. Mundsen Agent streams selected workouts and numeric measurements into a
   private SQLite database.
4. The module writes `training-summary.md` and `training-summary.json` with mode
   `0600` in the module's private state directory.
5. Only the Markdown summary is added to agent context. Raw XML, SQLite and
   import IDs are not sent to Claude or OpenAI.

Mundsen Agent never changes or deletes the export file. The import deduplicates
both whole export files and individual events.

## Enabling

Add the module to `config/runtime.env`:

```dotenv
MUNDSEN_MODULES=local-health
```

If other modules are already listed, separate them with commas. Then restart the
service and check the status:

```sh
mundsen-agent service restart
mundsen-agent training status
```

Enabling is explicit consent that the generated summary may be sent to the
chosen agent provider when the assistant answers. To disable, remove
`local-health` from `MUNDSEN_MODULES` and restart the service. Local data is not
deleted automatically.

## Import and summary

```sh
mundsen-agent training import /absolute/path/to/export.xml
mundsen-agent training summarize
mundsen-agent training status
```

Import requires an absolute, regular file. Symlinks, invalid XML, reversed time
intervals and exports over the size limit (8 GiB) are rejected. The database
holds workouts and a limited set of numeric Health measurements: active energy,
exercise time, walking, running and cycling distance, heart rate, HRV, resting
heart rate, steps, body mass and VO2 max.

## Agent analysis

The bundled `training-analysis` skill uses only
`<mundsen_agent_module_context>`. It separates observation from interpretation,
says when data is missing and treats heart rate, HRV, resting heart rate, VO2
max and body mass as trends, not diagnoses.

## Backup and deletion

The health module's database and summaries are not part of a Mundsen Agent
release, instance backup or support bundle. Any encrypted local backup of them
is your own choice. Full deletion is an explicit action on the module's private
state directory (`state/modules/local-health/`) and never happens on ordinary
uninstall or disabling.
