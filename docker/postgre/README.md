# PostgreSQL image

This image keeps the database on PostgreSQL major version 17 and pins the current compatible minor
release. Minor upgrades within 17 do not require `pg_upgrade` or dump/restore, but production still
requires a verified backup and the release-note preflight below.

## Observability defaults

The image enables low-overhead, parameter-safe diagnostics for new and existing data volumes:

- `pg_stat_statements` with query IDs, 10,000 entries, top-level tracking, persistence, and planning
  and utility statement tracking disabled;
- relation I/O timing after `pg_test_timing` measured sub-microsecond clock overhead on `b1`;
- complete logging for statements over one second and a 5% sample above 250 ms;
- parameter values omitted from statement and error logs;
- lock waits, checkpoints, temporary files over 10 MB, and autovacuum operations over one second;
- a 4 KiB activity query buffer and query IDs in the PostgreSQL log prefix; and
- a Docker health check based on `pg_isready`.

`auto_explain` is intentionally not globally preloaded. Enable it only for a bounded incident window
on a controlled role or session, with parameter logging and per-node timing disabled unless they are
explicitly required.

## b1 startup order

Compose starts GraphQL/MCP and One API only after PostgreSQL accepts TCP connections. The probe
checks whether the server accepts connections without using an application password. It must use
TCP because the image's temporary initialization server accepts only Unix sockets. Ramjet's
scheduled backup does not gate the unrelated tasks in the same container.

This ordering applies when Compose starts the dependent services. A Docker daemon restart can
start containers through their own restart policies without evaluating Compose dependencies.
Application startup must therefore still tolerate a temporarily unavailable database. Applying a
changed database health check requires recreating its container; do not recreate the production
database just to validate this change.

## Build and test

```sh
chmod +x docker/postgre/*.sh
POSTGRES_TEST_IMAGE=vps-postgres:17.12-qualification ./docker/postgre/test-image.sh
```

The test builds the image, waits for the real health check, verifies the server settings and bundled
extensions, creates a fixture query, and proves that `pg_stat_statements` captured buffer activity.
It then initializes a real 17.6 data volume, writes a checksum fixture, starts the candidate over that same
volume, and verifies the data and statement statistics. Temporary containers and volumes are removed
automatically.

## Historical production upgrade from 17.6 to 17.11 (not a 17.12 release runbook)

1. Verify a current logical and storage-level backup before replacing the container.
2. Inventory installed extensions and logical decoding slots:

   ```sql
   SELECT extname, extversion FROM pg_extension ORDER BY extname;
   SELECT slot_name, plugin, slot_type, active FROM pg_replication_slots ORDER BY slot_name;
   ```

3. If a non-core logical decoding plugin is used, add it to PostgreSQL 17.11's
   `output_plugin_libraries` allowlist before serving decoding traffic.
4. Review the PostgreSQL 17.11 release notes for `btree_gist`, `ltree`, and deprecated `pgcrypto`
   data. Perform the documented concurrent reindex or data cleanup when the inventory requires it.
5. Build and push `ppcelery/postgres:17.11-bookworm`, update the compose checkout, and recreate only
   the PostgreSQL service during a maintenance window. Do not delete or replace `PGDATA`.
6. Wait for the container health check, then enable the SQL view in each database that operators
   need to inspect. For One API:

   ```sh
   docker exec vps_postgre_1 enable-pg-stat-statements oneapi
   ```

7. Verify the runtime:

   ```sql
   SHOW server_version;
   SHOW shared_preload_libraries;
   SHOW compute_query_id;
   SHOW track_io_timing;
   SELECT extversion FROM pg_extension WHERE extname = 'pg_stat_statements';
   SELECT stats_reset, dealloc FROM pg_stat_statements_info;
   ```

8. Observe health, locks, checkpoints, autovacuum, and the top statements through at least one
   application steady-state interval before closing the maintenance window.

Do not grant application credentials access to unrestricted statement text. Operators should use a
separate monitoring role with `pg_read_all_stats`, and exported dashboards should retain normalized
query IDs and bounded labels rather than raw parameters.

The extension versions bundled here remain unchanged during the PostgreSQL minor upgrade. Upgrading
pgvector, VectorChord, VectorChord-bm25, or pg_tokenizer requires its own compatibility matrix,
`ALTER EXTENSION ... UPDATE` plan, and index validation.

## References

- [PostgreSQL minor-version policy](https://www.postgresql.org/support/versioning/)
- [PostgreSQL 17.11 release notes](https://www.postgresql.org/docs/17/release-17-11.html)
- [`pg_stat_statements` configuration](https://www.postgresql.org/docs/17/pgstatstatements.html)
- [Runtime statistics and I/O timing](https://www.postgresql.org/docs/17/runtime-config-statistics.html)


## B1 PostgreSQL: 1Password

The B1 shared PostgreSQL service reads the existing `Database/postgre-b1`
credentials from the `configs` vault. Neither login nor stored database data
is changed. From the VPS checkout, use:

```sh
./scripts/vps-compose b1 config --quiet postgre
./scripts/vps-compose b1 up -d --no-deps postgre
```

The reference files must be resolved by `op run`, then passed through
`scripts/vault-compose-env.py`. Do not use Docker Compose's own
`--env-file` with these files: it does not resolve `op://` values. The
preflight rejects empty/unresolved inputs and clears stale mapped values; the
selected service guard requires its mapped values before creation.

Use both envfiles and any other adopted B1 reference files for whole-host B1 Compose operations. A selected PostgreSQL
create/recreate fails if its credentials are missing; a selected unrelated
runtime operation does not need PostgreSQL credentials. Full Compose validation
resolves all service envfiles and therefore needs the injected credentials.
The original database mount and initialization behavior are preserved. No old
private-repository files need to be deleted to deploy this change.

The B1 credentials now resolve from canonical component item `postgresql-b1`, with database-specific sections. Old credential items are retained until all consumers migrate.

## 17.12 candidate (compatibility only; do not deploy)

The pinned upstream 17.12 base is a candidate, not the production image. B1 and Dev
Compose pins deliberately remain at their previously released image. The signed PGDG archive
supplies the exact historical PostGIS 3.6.4 version; the unpinned current repository
would otherwise silently introduce 3.7.1. No automatic extension SQL update is permitted.

**Security/release gate:** PostgreSQL 17.12 fixes CVE-2026-6460 in core, but
the release requires extension binaries using changed tuple-access interfaces to
be recompiled and, where needed, adapted. Historical PostGIS and precompiled Rust/pgrx
packages are not qualified as patched merely because their server starts or tests pass.
The PostgreSQL implementation discussion specifically identifies copied pgrx tuple
access logic. Verify upstream fixes and rebuild applicable components, or confirm from
authorized per-database extension/dependency metadata that an unused extension can be
retired without changing data or behavior. Do not publish or switch the runtime digest
until this is resolved.

To run the candidate acceptance with disposable fixture data:

    POSTGRES_TEST_IMAGE=vps-postgres:17.12-qualification ./docker/postgre/test-image.sh

The scripts test real SQL (Docker stdin must be attached), a 17.6 core update, the
released custom 17.11 image, existing extension indexes and rows, SQL-role/ACL restore,
separate verified physical rollback, and exact candidate extension versions. The PITR fixture verifies a streamed base
backup, named WAL recovery point, pre-target write retention, post-target exclusion,
and preserved custom tokenizer state. A
custom tokenizer is an important exception: a successful ordinary pg_restore
may not recreate its configuration. The synthetic regression demonstrates the actual
missing-tokenizer query failure, reconstructs the declared configuration and verifies
the same token/rank result. Real custom models/dictionaries require explicit
inventory and configuration/artifact recovery; the test is not a claim that production
uses them or that an arbitrary model can be recovered. Use full physical backup and
application-level restore validation for unknown extension state.

Run upgrade-preflight-17-12.sql separately in each authorized database.
It identifies unbounded bpchar B-tree keys (including expressions, excluding INCLUDE
and fixed-length char(n)) and GIN indexes for triage, not evidence of corruption.
Follow the release notes for affected REINDEX and TOAST conditions; don't blindly
reindex every production table. Preserve required lock/disk budget, and capture
a fresh verified full physical backup before an upgrade. Inspect extension dependencies,
backup restore and role separation; avoid raw row/credential access during catalog census.

Before release obtain an immutable fully qualified image digest, exercise every
extension actively used, test a restore on separate storage, and retain the original
image + pre-upgrade physical snapshot. Never downgrade a data directory whose
composite layouts or other schema DDL changed after upgrade. Keep write freeze/replay
and recovery criteria explicit; rollback to a snapshot does not preserve later writes.

For a future bounded PITR plan, use PostgreSQL full base backups plus continuous
WAL archival, encrypted private off-host object storage, manifest validation
and a periodic isolated time-target restore. Keep current per-database logical
archives as a complementary recovery route. Size retention by measured full backup,
WAL/day and recovery runtime; do not add extra infrastructure or claim an RPO/RTO
without measured restore evidence.

References:
- https://www.postgresql.org/docs/17/release-17-12.html
- https://www.postgresql.org/support/security/CVE-2026-6460/
- https://www.postgresql.org/message-id/E1xQQFr-000000003OT-3txh@gemulon.postgresql.org
- https://wiki.postgresql.org/wiki/Apt/FAQ
- https://www.postgresql.org/docs/17/continuous-archiving.html
- https://www.postgresql.org/docs/17/app-pgverifybackup.html
