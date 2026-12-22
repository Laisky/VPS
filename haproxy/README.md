# B1 HAProxy

Public routing configuration now lives in VPS. Backend address/port combinations
are private deployment topology, so `b1.env` holds only 1Password references
in the `configs` vault and HAProxy expands them natively. The required
envfile stops selected creation if any backend input is missing.

```sh
op run --env-file=./haproxy/b1.env -- ./scripts/vault-compose-env.py docker compose -p vps -f b1-docker-compose.yml --dry-run create haproxy
op run --env-file=./haproxy/b1.env -- ./scripts/vault-compose-env.py docker compose -p vps -f b1-docker-compose.yml up -d --no-deps haproxy
```

Resolve op references only through `op run`, then the shared
`scripts/vault-compose-env.py` preflight. Docker Compose's own `--env-file`
does not resolve references; direct use fails the separately mapped guard.
The preflight rejects empty/unresolved inputs and clears stale mapped values.

B1 needs its separate read-only service account. Full Compose config validation
requires all adopted B1 reference envfiles. Native routing rules, backend
endpoints, timeouts, image, networking and command are preserved. The old
private file can remain until separate rollout approval and verification.
