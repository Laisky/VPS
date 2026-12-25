# Historical dev ARTEX deployment

Dormant historical instructions retained for recovery reference only. Do not activate without separately migrating and qualifying its private inputs.

## Dev machine: ARTEX

`compose/dev.yml` directly defines the dev services, including ARTEX and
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
on the `artex` network. The existing shared `postgre` service remains separate. [Shared PostgreSQL credential setup](../../docker/postgre/dev.md) is independent of ARTEX.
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
the sibling ARTEX checkout manual `docs/manuals/local-setup.md` (historical).

