# VPS deployment source

The canonical operational source is organized by **machine, application, and
purpose**, rather than by a collection of top-level app names.

| Directory | Purpose |
| --- | --- |
| `configs/<host>/<app>/` | Public native templates, reference-only env files, host-specific settings |
| `configs/common/<app>/` | Shared configuration when its behavior is identical |
| `compose/<host>.yml` | Host service model |
| `compose/overlays/<host>/` | Narrow service overlays |
| `compose/observability/` | Explicit independently deployed role definitions |
| `docker/<app>/` | Image build contexts |
| `scripts/` | Credential-aware release and operational entrypoints |
| `cmd/vpsctl/` | Typed Go operations and reviewed release contracts |
| `tests/` | Native behavior, model-parity and migration regressions |
| `docs/` | Service runbooks and historical migration records |

B1, Home, FS and dev use host-specific 1Password service accounts and the
canonical launcher. **Never commit credential values.** Only public settings
and `op://` reference placeholders belong in this repository. Data directories,
existing generated identity material and runtime credentials remain outside Git.

Use Docker Compose v2 or newer; preserve `bind.create_host_path: false` for
required native files. Never reset a live checkout to work around validation.
Only B1, Home, FS and dev are operational deployment targets. Historical host
definitions are inert records under [docs/historical/hosts](docs/historical/hosts/README.md).
Dev ARTEX is a dormant, vault-ready configuration; this does not authorize starting it.

This source contains no legacy root aliases. See
[canonical migration release plan](docs/canonical-layout-final-wave.md) for
ordered acceptance; do not remove a mounted source inode or force a blanket
recreation as part of a source move.

Canonical read-only syntax check from repository root, without secret injection:

```sh
docker compose -p vps --project-directory "$PWD" -f compose/b1.yml \
  config --no-interpolate --no-env-resolution --quiet
```

## Typed operations CLI

See [vpsctl](docs/vpsctl.md) for the host inventory, quiet validation, health,
storage, release planning and qualified immutable image operations. Mutating
commands default to plan-only. Existing specialized release contracts remain
authoritative until their typed adapters are qualified.

## Standard vault-aware Compose launcher

`./scripts/vps-compose <host> <compose args>` is the standard for dev, b1,
home and fs. It uses the canonical `configs/<host>/env-files.txt` manifest,
the host's individual 1Password service account and the shared fail-closed
preflight. Add new service reference files to that host manifest; commands
do not change. It preserves the project name `vps` and host Compose path.
For a selected service, use ordinary Compose arguments such as
`./scripts/vps-compose home up -d --no-deps <service>`. Use
`--compatibility` before the subcommand only when required by a legacy
underscore-named service. Never pass unresolved op references to Docker.

For native file-only consumers, run `./scripts/vps-compose <host> prepare-files`
explicitly before the initial migration. It reads the host's
`configs/<host>/files.json` manifest and creates exact, owner-controlled
durable files under `/var/lib/vps/credentials` so Docker restarts also work
without Git or a live vault session. Existing files are never silently
replaced; ordinary Compose commands do not write secret files. See
[FS Nginx instructions](configs/fs/nginx/README.md) for the first native consumer.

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

## Home and FS

Home MinIO, Grafana and the legacy OpenTelemetry Collector resolve their
declared references through the host's canonical 1Password manifest.
Use the wrapper for selected-service operations; inspect status without
recreating unrelated services:

```sh
cd /home/laisky/repo/laisky/VPS
./scripts/vps-compose home ps
./scripts/vps-compose home config --quiet
```

FS MinIO has its own [credential references](configs/fs/minio/credentials.env)
and canonical Compose model. See [MinIO runbook](docs/services/minio.md)
for selected-service deployment checks, and [collector runbook](docs/observability/legacy-collector-vault.md)
for independent observability acceptance.

## Dev machine: ARTEX

ARTEX's historical dev deployment is dormant; it is not part of the active
host migration. Its [canonical configuration contract](docs/dev/artex-historical.md)
is prepared for separately authorized future activation. Do not start it as
part of an unrelated dev service release.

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
