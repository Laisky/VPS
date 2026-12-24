# VPS Compose operations

Use the Docker Compose plugin (`docker compose`, version 2 or newer).
The legacy `docker-compose` v1 executable does not support all options used by
existing host configuration, including `bind.create_host_path: false`.
Do not remove that safeguard or convert its mount to short syntax: a missing
config file must fail rather than silently become an empty directory.

New public configuration templates belong in `configs/<host>/<app>/` (or
`configs/common/<app>/` for identical shared settings). The legacy private
`/opt/configs` paths remain only for services not yet migrated. Preserve
host-local changes and inspect `git status` before updating either checkout.
Never reset a live Compose file to work around validation.

## Repository layout

- `compose/<host>.yml`: canonical host Compose definitions.
- `configs/<host>/env-files.txt`: explicit vault-reference env file list.
- `configs/<host>/files.json`: explicit native file materialization manifest,
  where needed. App-specific templates belong below that host directory.
- `docker/<app>/`: canonical image build contexts, with original context
  directories retained as relative aliases.
- `scripts/`, `tests/`, and `docs/`: deployment entrypoints and validation.

The previous root `<host>-docker-compose.yml`, `compose-env/<host>.txt`, and
`compose-files/<host>.json` names are relative compatibility symlinks, not
independent copies. Existing callers and the vault-aware launcher keep their
current entrypoints while deployment scripts are migrated. Never remove or
recreate containers just because these tracked files moved. Preserve the
repository root as Compose's project directory. A read-only diagnostic using
the canonical path, without resolving credentials, is:

```sh
docker compose -p vps --project-directory "$PWD" -f compose/b1.yml \
  config --no-interpolate --no-env-resolution --quiet
```

Use the vault-aware launcher for normal deployment. Pure image build contexts have moved as complete directories, rather than
individual Dockerfile symlinks (which native BuildKit cannot reliably load
from outside a context). Old context commands remain valid; files and
build inputs are unchanged. Stable mixed PostgreSQL, PCCS and Tinyproxy contexts also retain their old
paths while public app configuration has its own canonical source. The specialized Derper and Glider builds retain their root-context commands;
COPY sources are now canonical and Derper's explicit ignore allowlist still
excludes unrelated content. Glider's pending service migration is separate;
its legacy config references remain available. One API overlays belong under
`compose/overlays/b1/`, and tunnel JSON materialization points directly to
canonical files, not their compatibility symlinks.

See [live directory cutover plan](docs/canonical-layout-final-wave.md) before
any future Nginx directory move. The current layout intentionally keeps both
whole-directory live binds unchanged.

## Standard vault-aware Compose launcher

`./scripts/vps-compose <host> <compose args>` is the standard for dev, b1,
home and fs. It uses the canonical `configs/<host>/env-files.txt` manifest through its stable legacy alias,
the host's individual 1Password service account and the shared fail-closed
preflight. Add new service reference files to that host manifest; commands
do not change. It preserves the project name `vps` and host Compose path.
For a selected service, use ordinary Compose arguments such as
`./scripts/vps-compose home up -d --no-deps <service>`. Use
`--compatibility` before the subcommand only when required by a legacy
underscore-named service. Never pass unresolved op references to Docker.

For native file-only consumers, run `./scripts/vps-compose <host> prepare-files`
explicitly before the initial migration. It reads the host's
`configs/<host>/files.json` manifest through its stable legacy alias and creates exact, owner-controlled
durable files under `/var/lib/vps/credentials` so Docker restarts also work
without Git or a live vault session. Existing files are never silently
replaced; ordinary Compose commands do not write secret files. See
[FS Nginx instructions](nginx/fs/README.md) for the first native consumer.

## Validate without changing services

From the VPS checkout on b1:

```sh
docker compose version
./scripts/vps-compose b1 config --quiet
```

Keep secret injection in the existing approved route. Do not print rendered
configuration or copy production environment files to a development machine.
Successful validation proves parsing only, not deployed health.

## Update one application

The intended flow is to publish the application's `latest` image, pull it, then
recreate only that application. A moving tag does not update an existing
container automatically. For example, after the specific GraphQL rollout is
approved:

```sh
./scripts/vps-compose b1 pull graphql
./scripts/vps-compose b1 up -d --no-deps --no-build --pull never --force-recreate graphql
```

Check the selected service's status and application health after recreation.
Compare its running image ID with the pulled image's config ID; container
`Created` age and an untagged image display alone do not prove staleness.

Do not add `--remove-orphans` to a per-service release or run a blanket
`up --force-recreate`: other applications and override-only services may be
affected. Keep the existing Compose project identity; do not rename containers
or alternate between v1 and v2 commands. This GraphQL example matches its
existing V2 naming. Some other services deliberately use `--compatibility` to
retain underscore names; preserve their existing helper flags rather than
applying that flag globally on this mixed host. Review active deployment work
before any change.

Use each application's existing release workflow/helper when it provides
secret injection, graceful shutdown, health checks or rollback. Preserve an
intentional rollback image override until that application's separate release
is authorized. Do not replace those controls with the generic example.
Database and infrastructure version pins are intentional and are not candidates
for a blanket `latest` upgrade.

## Go Ramjet configuration migration (B1 and Home)

Go Ramjet must already support explicit environment-only configuration
(go-config v2.1.0, Go Ramjet PR #132 or later) before adopting these Compose
changes. The legacy file-based configuration remains supported in the
application. Do not deploy this Compose version with an older image.

The full human-readable configuration template is tracked in
[configs/common/go-ramjet/settings.json](configs/common/go-ramjet/settings.json). The accompanying
[reference manifest](configs/common/go-ramjet/credentials.env) contains only 1Password references
for individually named sensitive fields. A whole configuration blob is not
stored in the vault. The launcher resolves only declared whole-leaf
references and serializes typed JSON without text substitution, so quotes,
dollars, newlines and structured values survive. The verified current B1 and
Home configurations are identical,
including the existing encrypted PostgreSQL backup configuration (preserving
its explicit empty password). Both hosts use one template. The existing B1
private telemetry settings are unchanged.

Validate the full model with the normal vault-aware launcher using
`config --quiet`. Do not print resolved values. Before recreation, validate the
exact already-qualified immutable application image with its native
`--check-config` path in a disposable no-network container, including the
effective environment only. Preserve the existing task flags, mounts, image,
network and logging configuration. Recreate only Go Ramjet on one host at a
time after confirming the correct image supports environment-only mode; check
health and task initialization before moving to the other host. Do not pull
an unrelated moving image tag during this configuration-only cutover.
Retain the original protected YAML and immutable previous image until the
migration has been accepted. If native preflight, health or parity fails,
keep or restore the previous file-based service. Do not delete configuration
files or old vault references as part of this change.

## Home machine

Home MinIO and Grafana now read credentials from 1Password through the tracked
`minio/home.env` and `observability/home-grafana.env` references. Other services retain their own configuration
until migrated; see [observability source ownership](docs/observability-repository-boundary.md).

```sh
cd /home/laisky/repo/laisky/VPS
./scripts/vps-compose home up -d
./scripts/vps-compose home ps
```

For fs MinIO, use `minio/fs.env` and `fs-docker-compose.yml` instead. See
[minio/README.md](minio/README.md) for selected-service deployment checks.

The legacy Home OpenTelemetry Collector also uses vault credentials. See
[legacy collector instructions](observability/legacy-collector-vault.md) for
its independent selected-service rollout.

## Dev machine: ARTEX

`dev-docker-compose.yml` directly defines the dev services, including ARTEX and
its dedicated PostgreSQL 16. It does not import any other Compose file.
The sibling ARTEX checkout supplies build sources and skills only.

Private configuration lives under `/opt/configs`:

| Path | Purpose |
|---|---|
| `/opt/configs/env/dev/artex.env` | Model API settings and keys; application env_file |
| `/opt/configs/env/dev/artex-postgres.env` | Database environment and password; database env_file |
| `/opt/configs/artex/dev/config.json` | Database connection; read-only application mount |
| `/opt/configs/artex/dev/jwt.key` | Existing JWT signing key; read-only mount |
| `/opt/configs/artex/dev/admin-password` | Operator's administrator password; not mounted |
| `/opt/configs/artex/dev/data/` | Private workspaces, sessions and traffic |
| `/opt/configs/artex/dev/backups/` | Private migration and database backups; not mounted |

Credential files are mode `0600`, the private directory is `0700`, and these
paths are locally excluded from the configs repository. Environment files use
`format: raw`: write raw `KEY=value` entries without surrounding quotes.

The dedicated `postgres` service uses the external volume `artex-local-pgdata`
on the `artex` network. The existing shared `postgre` service remains separate. [Shared PostgreSQL credential setup](postgre/dev.md) is independent of ARTEX.
Ports 8787 and 8788 bind only to this host's Tailscale IPv4, `100.75.198.70`.

Run from this directory:

```sh
./scripts/vps-compose dev up -d postgres artex
./scripts/vps-compose dev ps
./scripts/vps-compose dev logs --tail=100 artex
```

After editing `/opt/configs/env/dev/artex.env`:

```sh
./scripts/vps-compose dev up -d --no-deps --force-recreate artex
```

After editing source code:

```sh
./scripts/vps-compose dev build artex
./scripts/vps-compose dev up -d --no-deps artex
```

Use this unified project for the dev host. Do not start the standalone ARTEX
Compose against the same database volume. When operating ARTEX alone, specify
its services so other dev services are not restarted. Full operating and
recovery notes are in
[`../ARTEX/docs/manuals/local-setup.md`](../ARTEX/docs/manuals/local-setup.md).

## Regression acceptance

CI checks YAML syntax and the isolated Compose behavior regressions in a short,
path-filtered job. Superseded runs are canceled automatically. The default
suite uses synthetic configuration, not production credentials or data; it
does not replace image-specific engine or deployment acceptance.

Run the separate observability repository-boundary checks manually before
relevant changes are deployed:

```sh
python3 -m pip install 'PyYAML==6.0.3'
python3 .github/scripts/check_observability_boundary.py
```


Run parser acceptance with a modern Compose plugin:

```sh
python3 -m unittest discover -s tests -v
```

For isolated bind-engine acceptance on a development daemon, supply an already
available image. These bind tests create and remove only their uniquely named
containers; they do not start the image, expose ports, read production config,
or mount a persistent data directory. Other service-specific engine tests
document their own opt-in commands:

```sh
COMPOSE_ENGINE_TEST=1 COMPOSE_TEST_IMAGE=busybox:1.37.0 \
  python3 -m unittest discover -s tests -v
```

The missing-source control must fail without creating the source directory.
The existing-file control must create a read-only bind without modifying it.

### Home Stirling PDF state

Stirling PDF's /configs is mutable application state: settings, its internal
database, backups and generated keys. It lives at /var/lib/stirling-pdf/configs,
alongside the existing PDF data directories, not in the private Git checkout.
The Compose bind refuses to create a missing state directory.

For the one-time migration, drain requests and stop only the PDF service;
preserve the complete old /opt/configs/stirling-pdf directory intact. Copy it
while stopped to a previously nonexistent target, preserving file contents,
ownership, modes and metadata. Verify the complete copy before using the new
mount with the same image. Confirm health and key persistence before retiring
the old copy. Do not copy a running database or initialize empty replacement
state. This relocation is not an application or database upgrade.
If the local latest tag is not the image currently running, use a temporary
local tag of the running image via a one-time Compose override. Do not pull
or apply an image upgrade during the state relocation. A later normal image
upgrade is a separate operation.

### Home Python Ramjet configuration

The complete typed configuration structure is in
[configs/home/ramjet-python/settings.json](configs/home/ramjet-python/settings.json).
The [credentials manifest](configs/home/ramjet-python/credentials.env) contains
individual canonical 1Password references, not a stored complete settings blob.
The [runtime env file](configs/home/ramjet-python/runtime.env) retains the
application's existing native environment contract; the shared typed resolver
serializes only explicit whole-leaf references. Start it through the existing
vps-compose launcher after the guarded migration checks.
