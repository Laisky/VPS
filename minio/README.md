# MinIO credentials via 1Password

The home and fs services use their own 1Password `configs` vault items,
referenced by `home.env` and `fs.env`. Neither file contains a credential value.
Each deployment host needs its own authorized read-only service account.

From the public VPS checkout, select the relevant host:

```sh
op run --env-file=./minio/home.env -- docker compose -p vps -f home-docker-compose.yml config --quiet minio
op run --env-file=./minio/home.env -- docker compose -p vps -f home-docker-compose.yml up -d --no-deps minio

op run --env-file=./minio/fs.env -- docker compose -p vps -f fs-docker-compose.yml config --quiet minio
op run --env-file=./minio/fs.env -- docker compose -p vps -f fs-docker-compose.yml up -d --no-deps minio
```

The required envfile stops creation without credentials; unrelated selected
service operations can continue without MinIO injection. The original data
directories, endpoints, credentials, image/version, tuning and ports are
unchanged, so no bucket, user, or stored-object migration is needed. Keep old
private files until separate deployment approval; this PR changes no live host.
