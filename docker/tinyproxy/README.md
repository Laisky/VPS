# B1 Tinyproxy

The `proxy_bbt` service reads its current authentication credentials from the
1Password `configs` vault. The service account on B1 requires read-only access
to that vault. From the public VPS checkout:

```sh
./scripts/vps-compose b1 --dry-run create proxy_bbt
./scripts/vps-compose b1 up -d --no-deps proxy_bbt
```

The reference files must be resolved by `op run`, then passed through
`scripts/vault-compose-env.py`. Do not use Docker Compose's own
`--env-file` with these files: it does not resolve `op://` values. The
preflight rejects empty or unresolved inputs and clears stale mapped values;
the selected service guard requires its mapped values before creation.

The host-wide launcher loads all adopted B1 reference files before Compose
interpolates even one selected service. The
Tinyproxy guard fails selected creation without credentials; unrelated selected
runtime operations still work. Authentication, allowed networks and ports are
unchanged. Do not delete the legacy source until separately approved rollout
and validation; no live modifications are made by this PR.
