# B1 PCCS configuration and data migration

The existing PCCS image and port are unchanged. The native default.json
retains all non-secret settings; node-config reads seven required string values
through custom-environment-variables.json from the existing component vault
item. The original TLS certificate and key are materialized with the shared
scripts/vps-compose b1 prepare-files command. The protected host parent
directory is mode 0700; the two PEM files are mode 0644 because PCCS runs as
UID 65333/GID 1000 and must read them inside its container. The individual
bind mounts are read-only.

SQLite used to live in the disposable container at
/opt/intel/pccs/pckcache.db. The new application-owned durable directory is
/var/lib/pccs/data, with the database at pckcache.db. A missing target
directory deliberately fails closed. Do not create an empty directory and
recreate the service: an existing database must be migrated first.

## Existing deployment

1. Verify the actual running image and application identity, native config
   values and PEM bytes against the vault-backed equivalents. Prepare the
   credential files and render the selected service through vps-compose.
   Do not pull an image as part of this migration.
2. Wait for an idle maintenance window: no active HTTPS connections or
   database transactions/writes. Obtain a consistent SQLite online backup
   with the installed sqlite3 driver. Validate integrity and logical contents
   without logging any database rows. Keep that backup protected.
3. Freeze the original service only after the idle checks. Recheck that
   connections and writes are drained. Copy the original main SQLite file and
   any WAL/SHM sidecars from the frozen container into a protected staging
   directory. Verify integrity and compare the complete logical database with
   the online backup. If any check fails, unfreeze the original service and
   stop; do not recreate it. PCCS runs Node as PID 1 without a graceful signal
   handler, so do not presume a Docker stop can cleanly flush the database.
4. Only with a verified final consistent snapshot, stop the frozen container
   and confirm it remains stopped. Verify the final stopped database and
   sidecars against the preceding snapshot. Use SQLite's backup operation to
   consolidate the database into a fresh staging directory rather than copying
   stale sidecars; verify integrity and exact logical contents again. Install
   the directory atomically without overwriting an existing target. It belongs
   to UID 65333/GID 1000 (directory 0750, database 0640).
5. Recreate only PCCS with the identical local image (--pull never, no
   dependency restart). Check native config, image identity, TLS certificate,
   HTTPS response, database integrity and logical contents, and other
   containers' identities. Keep the original private files, original snapshot
   and online backup until global migration acceptance. A normal future image
   upgrade is separate.

If the new configuration is rejected, the old native config and SSL directory
can be restored via temporary Compose override, with NODE_CONFIG set to
    {"sqlite":{"options":{"storage":"/opt/intel/pccs/data/pckcache.db"}}}
and the same durable data bind. This uses precisely the validated database
instead of creating an empty container-layer cache. The original sources and
snapshot must remain available until the new service is healthy.

## Verification

    python3 -m unittest discover -s tests -p test_b1_pccs_vault.py -v

This checks the complete service model, vault contract and unresolved-reference
rejection. PCCS_ENGINE_TEST=1 adds an isolated exact-image native HTTPS and
SQLite migration/rescue test, including committed and uncommitted WAL rows and
restart persistence. It requires the exact cached image, Docker and OpenSSL,
and does not use real credentials, publish a port or send network traffic.
