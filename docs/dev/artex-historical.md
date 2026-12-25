# Dormant dev ARTEX deployment

ARTEX is not currently deployed. The canonical configuration contract is
available for a future separately authorized activation. Do not start it as
part of a shared dev PostgreSQL release.

The unified VPS project defines ARTEX and its dedicated PostgreSQL 16 in
`compose/dev.yml`. The sibling ARTEX checkout supplies build sources and
skills only. The dedicated database uses the existing external
`artex-local-pgdata` volume on the `artex` network; the shared `postgre`
service and its state are unrelated.

## Credentials and local state

- `configs/dev/artex/credentials.env` references the dedicated database item
  `postgresql-dev-artex` and application item `vps-dev-artex`; only op
  references, never credential values, are tracked.
- `configs/dev/artex/config.json` is a typed native template using the same DB
  tuple. `configs/dev/files.json` instructs the existing fail-closed
  materializer to prepare the native JSON and the exact existing JWT key under
  `/var/lib/vps/credentials/artex` (0600 files, owner-only directories).
- `/var/lib/artex/data` is persistent user data, not configuration or Git
  source. It must be copied and verified from the old dormant data directory
  before initial activation, without replacing an existing target. Keep the
  original as separate recovery material until expressly retired.
- The operator administrator password is in the app resource item and is not
  injected or mounted by Compose. Historical private backups remain untouched.

The pre-migration private files were locally ignored, not tracked in the old
configs repository. Never recover by checking out that repository; use the
canonical templates and the existing operator-owned state/recovery material.

## Read-only validation and future activation

From VPS repository root:

```sh
./scripts/vps-compose dev config --quiet
```

Before a separately authorized first activation, independently verify the
dedicated PostgreSQL volume and the existing durable data copy. Ensure
`/var/lib/vps/credentials` is a mode-0700 directory owned by the deployment
user (create it only if absent). Then explicitly materialize native files:

```sh
./scripts/vps-compose dev prepare-files
```

The materializer never overwrites existing credential bytes. The app data and
private file bind mounts deliberately reject missing source paths rather than
creating new directories. Only after all guards pass, scope operations to
the dedicated services:

```sh
./scripts/vps-compose dev up -d postgres artex
./scripts/vps-compose dev ps
./scripts/vps-compose dev logs --tail=100 artex
```

Never run the standalone ARTEX Compose against the same external database
volume or recreate the unrelated shared `postgre` service. Ports 8787 and 8788
remain bound only to the dev node's Tailscale interface.
