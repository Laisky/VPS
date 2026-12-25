# Dev machine: shared PostgreSQL

The shared `postgre` service obtains its existing username and password from
the 1Password `configs` vault. The tracked `configs/dev/postgre/credentials.env` stores references,
not values. Run with a 1Password service account authorized for that vault:

```sh
./scripts/vps-compose dev config --quiet postgre
./scripts/vps-compose dev up -d --no-deps postgre
```

The reference files must be resolved by `op run`, then passed through
`scripts/vault-compose-env.py`. Do not use Docker Compose's own
`--env-file` with these files: it does not resolve `op://` values. The
preflight rejects empty/unresolved inputs and clears stale mapped values; the
selected service guard requires its mapped values before creation.

The checked-in `configs/common/postgre/required.env` makes direct creation without injected
credentials fail closed. Use the shared host launcher for full Compose
configuration validation as well. The original
database directory, network binding and existing login credentials are unchanged;
no initialization, password rotation or data migration is needed. The unrelated
ARTEX services still use their existing configuration until their own migration.
