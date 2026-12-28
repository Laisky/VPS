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
POSTGRES_TEST_IMAGE=vps-postgres:17.11-legacy-contract ./docker/postgre/test-image.sh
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

## B1-only PostgreSQL 17.12 candidate (source-only, not deployed)

The new Dockerfile.b1 builds a minimal image from the immutable official PostgreSQL
17.12 base. It recompiles the existing pgvector 0.8.1 upstream commit
778dacf20c07caf904557a88705142631818d8cb against the exact 17.12 dev headers.
The upstream portable build flag OPTFLAGS="" prevents native instruction selection
from causing illegal instructions on B1. Core modules, including pgcrypto and pg_stat_statements, remain available; the
runtime preload list is vector,pg_stat_statements. No Rust/PGRX or PostGIS binaries
are included. The legacy full 17.11 Dockerfile remains unchanged for possible
other/dev consumers; do not assume this minimal image can replace another cluster.

B1 metadata census (all ten connectable DBs, including template1) found
only vector 0.8.1 installed in MCP, pgcrypto 1.3 in two shared-host databases,
and core modules. No Rust/PostGIS extension membership or dynamic C-function
references, no DB/role library overrides, and no local/session preload. template0
is intentionally nonconnectable and was not modified or opened. The old image
preloaded dormant Rust libraries at cluster level; that is not installed extension
data. No DROP EXTENSION is needed. This is a B1-specific decision, not an
authorization to remove libraries from any other host. Current B1 and Dev Compose
image references deliberately remain unchanged.

**Security gate:** PostgreSQL 17.12 fixes CVE-2026-6460. Installed applicable
C extension source must be rebuilt with fixed headers; historical pgrx-based
binaries additionally require the upstream corrected tuple access code.
All three legacy Rust packages use pgrx0.16.1 and official prebuilt releases predate
the fixed pgrx0.19.4/0.20.0 releases. Exact source confirms composite access in
VectorChord and BM25. We do not port, install, or preload them on B1 because live
metadata found no dependency. Signed PGDG PostGIS3.7.1 package references the
new upstream symbols and passed separate synthetic SQL migration tests, but B1
has no installed PostGIS; importing it would add an unnecessary package/extension
upgrade. If future users need these extensions, qualify their separate maintained
build and schema/data compatibility before enabling them.

Run the B1 acceptance with only disposable synthetic fixture data:

    POSTGRES_TEST_PROFILE=b1 POSTGRES_TEST_IMAGE=vps-postgres:b1-17.12 ./docker/postgre/test-image.sh

The corrected Docker stdin tests exercise a fresh image and actual 17.6 core upgrade,
released custom 17.11 image -> B1 17.12, exact vector0.8.1/pgcrypto1.3, HNSW/IVFFlat/
GIN index queries, composite/JSONB/bytea row hash, role/ACL, independent logical restore,
verified online physical backup, independent clean cold rollback that retains a\ncommit made after the online backup, and native named-point WAL recovery.
Historical tokenizer custom configs were previously reproduced as missing from plain
pg_dump, despite successful restore; explicit fixture configuration reconstruction
or physical PITR recovered their behavior. B1 does not install tokenizer, so this is
a noted general full-image recovery caveat, not a claim of actual B1 data loss.

Before releasing, rerun b1-image-preflight.sql in each connectable database, inspect
preload and C-function library dependencies, and classify any unknown dependency.
The B-tree unbounded bpchar key candidates (including expressions, excluding INCLUDE
and fixed-length char(n)) and GIN candidates are triage, not proof of corruption.
Follow upstream conditional REINDEX/TOAST guidance and reserve lock/disk budget.
Prove fresh full physical backup and isolated restore; never downgrade modified
PGDATA to the earlier minor after new composite/schema DDL. Preserve old image plus
a clean cold snapshot taken after the final pre-stop commit; the native test
proves that a prior online base backup omits a later commit, while this cold
snapshot retains it. Before serving new writes, validate the candidate under
an approved write-hold boundary. Rollback to the cold snapshot after accepting
new writes loses those writes; never make that decision automatically.
This candidate does not alter production DDL, images, or runtime.

For bounded PITR, use full base backups and continuous WAL archival to encrypted
private off-host storage, manifest validation and an isolated time-target restore.
Keep current per-database logical archives as complementary recovery. Size retention
from measured base backup, WAL/day and restore runtime; do not claim production RPO/RTO
without evidence.

References:
- https://www.postgresql.org/docs/17/release-17-12.html
- https://www.postgresql.org/support/security/CVE-2026-6460/
- https://www.postgresql.org/message-id/E1xQQFr-000000003OT-3txh@gemulon.postgresql.org
- https://github.com/pgcentralfoundation/pgrx/pull/2503
- https://github.com/pgcentralfoundation/pgrx/releases/tag/v0.19.4
- https://www.postgresql.org/docs/17/continuous-archiving.html
- https://www.postgresql.org/docs/17/app-pgverifybackup.html
