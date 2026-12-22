# MinIO credentials via 1Password

The home and fs services use their own 1Password `configs` vault items,
referenced by `home.env` and `fs.env`. Neither file contains a credential value.
Each deployment host needs its own authorized read-only service account.

From the public VPS checkout, select the relevant host:

```sh
op run --env-file=./minio/home.env --env-file=./observability/home-grafana.env --env-file=./observability/home-legacy-collector.env -- ./scripts/vault-compose-env.py docker compose -p vps -f home-docker-compose.yml config --quiet minio
op run --env-file=./minio/home.env --env-file=./observability/home-grafana.env --env-file=./observability/home-legacy-collector.env -- ./scripts/vault-compose-env.py docker compose -p vps -f home-docker-compose.yml up -d --no-deps minio

op run --env-file=./minio/fs.env -- ./scripts/vault-compose-env.py docker compose -p vps -f fs-docker-compose.yml config --quiet minio
op run --env-file=./minio/fs.env -- ./scripts/vault-compose-env.py docker compose -p vps -f fs-docker-compose.yml up -d --no-deps minio
```

The reference files must be resolved by `op run`, then passed through
`scripts/vault-compose-env.py`. Do not use Docker Compose's own
`--env-file` with these files: it does not resolve `op://` values. The
preflight rejects empty or unresolved inputs and clears stale mapped values;
the selected service guard requires its mapped values before creation.

The required envfile stops creation without credentials; unrelated selected
service operations can continue without MinIO injection. The original data
directories, endpoints, credentials, image/version, tuning and ports are
unchanged, so no bucket, user, or stored-object migration is needed. Keep old
private files until separate deployment approval; this PR changes no live host.
