# Observability source ownership and ordered rollout

## Per-machine production configuration

All home services are defined directly in `home-docker-compose.yml`. Home has no
Compose include, extends, overlay or shared YAML anchor. Repeated settings are
intentional for this small fleet. The five canonical observability services and
four offline rollback definitions keep their existing names, image digests,
paths, ports, limits, networks and approved seven-day retention.

configs holds private program configuration and existing env/secret inputs, not
Compose definitions. Grafana, the Collector, Prometheus and the edge collector
consume different native file formats; keeping those program files separate is
not a Compose layering requirement. There is no Python source-path resolver.

Home MinIO and Grafana now receive credentials through 1Password. The checkout
directory gives the existing project name `vps`:

```sh
cd /home/laisky/repo/laisky/VPS
op run --env-file=./minio/home.env --env-file=./observability/home-grafana.env --env-file=./observability/home-legacy-collector.env -- ./scripts/vault-compose-env.py docker compose -f home-docker-compose.yml config --quiet
op run --env-file=./minio/home.env --env-file=./observability/home-grafana.env --env-file=./observability/home-legacy-collector.env -- ./scripts/vault-compose-env.py docker compose -f home-docker-compose.yml up -d
```

The home Compose file uses a service-specific required env file to fail closed
if a vault reference was not resolved through the shared preflight. Each service that
needs credentials reads only its own credential input:

| Service | Env file | Keys |
|---|---|---|
| `observability-gateway` | `/opt/configs/env/home/observability-gateway.env` | `HOME_TOKEN` |
| `observability-grafana` | `observability/home-grafana.env` (vault reference) | `GF_SECURITY_ADMIN_PASSWORD` |
| `minio` | `minio/home.env` (vault references) | `MINIO_ROOT_*` |

Home Grafana and MinIO credentials are supplied by the `configs` vault. Home gateway still uses its existing private file. Preserve the original Grafana file until any older non-home qualification/release callers are independently retired. `/opt/configs/observability/.env`
no longer holds `HOME_TOKEN` or the Grafana password; the non-home entrypoint
`observability/compose.yml` reads the original home files as additional include
env files, so b1's edge uses the same `HOME_TOKEN`. Rotate it in one place. Pull
VPS and configs together: either side alone fails closed at Compose resolution
without touching running containers. Grafana applies its admin password only
when initializing a new database. Do not point a service at the shared
`/opt/configs/observability/.env`: that would expose unrelated credentials to
the container. Never print resolved configuration to shared logs.

## Compatibility exception outside production home

`observability/` retains the existing non-home edge/application release inputs
and isolated qualification overlays. These are not part
of the home production command. They preserve existing b1 release manifests and
disposable failure tests; removing them would change unrelated callers. No new
production abstraction or blanket migration of other hosts is introduced here.

## Ordered apply after separate deployment approval

1. Stage the paired VPS revision first without resetting dirty host checkouts.
2. Compare old/new native models using synthetic env files. Validate default and
   rollback profiles, existing project-env precedence, private paths, image pins,
   security/resources and unique active ports. The private test rejects actual
   listener, state, credential-reference or retention drift.
3. Update callers to the direct home command above. Keep the existing project
   name. Reconcile any reviewed manifest hashes explicitly.
4. Only then apply configs source removals. Preserve old live Compose files for
   rollback until all callers use VPS; source removal is not a live deletion.
5. Identical effective models require no service restart. These Drafts perform
   no live path movement, recreation, upgrade, data transfer or security change.

## Dedicated nginx configuration

`configs/nginx/conf.d/b1/logs.conf` versions the existing dedicated host block.
TLS, Basic Auth credential-file reference and the `/select/` VictoriaLogs upstream
are unchanged. The file contains no username, password or hash; htpasswd remains
ignored. Synthetic checks are not a live login or nginx reload.

## Rollback

Keep previous source revisions, live files, pinned images, accepted state and
coherent backups. Restore source selection and original arguments only; never
restore old WAL over fresh data. Preserve seven-day retention: changing flags
cannot recover expired history. No down/prune/remove-orphans or backup deletion.

## Small-repository CI

Automatic checks include YAML syntax and the inexpensive Compose behavior
contracts with synthetic values. Default CI neither pulls an acceptance image
nor starts production services. Run the separate repository-boundary and
opt-in engine checks manually for the relevant change.
Full paired-model, nginx request and telemetry integration campaigns run locally
from the private configs checkout; configs has no CI.
