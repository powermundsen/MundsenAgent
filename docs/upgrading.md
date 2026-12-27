# Upgrade and rollback

## Implementation status

The development candidate can discover the latest stable GitHub Release, fetch
and validate the manifest, download the archive with an explicit command, verify
SHA-256, switch `current` atomically and roll back. It takes a backup and hashes
protected files, requires a passing health check before any change, verifies the
active release after restart and goes back automatically on failure.

## Principle

Mundsen Agent is upgraded only from a versioned GitHub Release and only after
explicit approval. `main`, arbitrary commits and automatic self-updating are not
valid production sources.

## Weekly check

The running bridge checks once a week (retrying after 12 hours if GitHub cannot
be reached):

1. Fetch the latest release metadata and manifest.
2. Compare the version with the running one.
3. Verify that the manifest format is supported.
4. If there is a newer version, send one notification with the version, affected
   modules, personal-data impact and number of migrations.
5. Wait for a separate, explicit install command.

Set `MUNDSEN_UPDATE_CHECK=0` to turn the check off. It does not send your local
version, machine identity, module choices or usage data.

Manual check and download:

```sh
mundsen-agent update check
mundsen-agent update download
mundsen-agent update install
```

`check` fetches only the release JSON and manifest. `download` fetches and
verifies the archive without activating it. `install` shows version, affected
modules, personal-data impact and migrations before using the existing health,
backup and rollback flow. Without `--yes`, local confirmation is required.

A release you already have on disk is installed with
`mundsen-agent upgrade <path to release-manifest.json>`, and you go back with
`mundsen-agent rollback [version]`.

## Update from source

Until the first GitHub Release is published, `update check` has nothing to find.
An installation made from a clone is updated from the same clone. `SRC` is the
source folder and `APP` the private folder:

```sh
git -C "$SRC" pull --ff-only
bash "$SRC/installer/build-release.sh"
"$APP/bin/mundsen-agent" upgrade "$SRC/dist/release-manifest.json"
```

If the source was fetched without `git`, delete the source folder and fetch it
again as in [BUILD.md](../BUILD.md), step 1. The last command asks for approval
(`--yes` when it is already given), and uses the same health check, backup and
automatic rollback as a published release. If it says that the version does not
match the verified archive, there is no new version yet.

## Release manifest

`release-manifest.json` looks like this:

```json
{
  "manifest_version": 1,
  "version": "0.3.0",
  "minimum_instance_schema": 1,
  "maximum_instance_schema": 1,
  "files": [
    {
      "path": "mundsen-agent-0.3.0.tar.gz",
      "sha256": "<sha256>"
    }
  ],
  "modules_changed": ["telegram", "router"],
  "personal_data_impact": "none",
  "migrations": [],
  "rollback_supported": true
}
```

The manifest and published files are fetched from the same release. Checksums
are verified before anything is installed.

## Approved upgrade

The local updater:

1. Reads the manifest's version, affected modules, data impact and migrations.
2. Requires explicit approval.
3. Runs a health check against the active release before anything changes.
4. Records a hash of the personal files, configuration and secrets that must not
   change.
5. Backs up `instance.yaml`, the runtime configuration and the hash overview.
6. Verifies the local manifest, archive checksum and schema compatibility.
7. Rejects the release if it declares a migration. There is no migration engine
   yet.
8. Installs into `<Mundsen Agent>/releases/<version>` and stores a private file
   integrity manifest.
9. Switches `<Mundsen Agent>/current` atomically and restarts the service when it
   is installed.
10. Runs a new health check and verifies that protected files are unchanged.

On failure before the atomic switch, the old release stays active. On failure
after the switch, the previous release is activated and health-checked
automatically. The backup is kept for manual inspection. Because migrations are
rejected, an upgrade can never partially change personal data.

## Declined or postponed upgrade

A "no" or no answer does not change the runtime. The updater may record that the
version has been seen, but must not hide a later security update.

## Rollback

Rollback selects the given or the previously kept release and checks file
integrity, the rollback flag and compatibility with the current instance schema.
Before the change, a health check is run, protected files are hashed and a new
backup is taken. After the atomic switch the service is restarted and the same
checks are repeated.

Rollback requires explicit approval, unless the new release fails its first
health check right after an already approved upgrade. In that case the updater
can go back automatically to the version that was just active.

## Protected files

The following are never in a release package and must not be overwritten:

- `AGENTS.md` and `CLAUDE.md`
- `MEMORY.md`, `TODO.md` and `reminders.md`
- everything under the instance's `memory/` and private `skills/`
- secrets, sessions, attachments and conversation logs

A release may ship new templates next to existing files. The user can later
approve a concrete, visible merge.

## GitHub access

The public, sanitized repository needs no token for release discovery or
download. The repository owner's PAT or other shared credentials must never be
installed on a user's machine.

For a private fork, the user's own fine-grained credential can be added as
`MUNDSEN_GITHUB_TOKEN` in `config/secrets.env`. A personally owned private
repository does, however, give collaborators write access, not a separate
read-only collaborator role.

## Contributions from users

Users should be able to propose changes, but never push directly to `main`. Keep
the runtime token read-only (see above) and let contributions go through a
separate, explicit approval:

- **Public repository:** the user forks and opens a pull request without write
  access to the original's `main`.
- **Private fork:** invite only named GitHub accounts, protect `main` as far as
  the account plan allows, and use feature branch plus pull request. This still
  gives broader access than the intended end model.
- **If they will not or cannot use GitHub:** they send a patch
  (`git format-patch` or a diff) that the owner reviews and commits.

In all cases it is the owner who merges into Mundsen Agent. No user gets a shared
administrator credential.

## Retention

At least the active and the previous working release are kept. Upgrade backups
get a timestamp and version, and are deleted only under a documented retention
policy or by an explicit user action.
