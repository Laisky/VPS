# B1 Tinyproxy

The `proxy_bbt` service reads its current authentication credentials from the
1Password `configs` vault. The service account on B1 requires read-only access
to that vault. From the public VPS checkout:

```sh
op run --env-file=./tinyproxy/b1.env -- docker compose -p vps -f b1-docker-compose.yml --dry-run create proxy_bbt
op run --env-file=./tinyproxy/b1.env -- docker compose -p vps -f b1-docker-compose.yml up -d --no-deps proxy_bbt
```

For full B1 configuration validation, provide all migrated B1 credential
reference files as additional `--env-file` arguments to `op run`. The
Tinyproxy guard fails selected creation without credentials; unrelated selected
runtime operations still work. Authentication, allowed networks and ports are
unchanged. Do not delete the legacy source until separately approved rollout
and validation; no live modifications are made by this PR.
