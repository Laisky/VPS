# Accounting recovery on B1

Accounting uses the existing B1 Go Ramjet PostgreSQL backup schedule and private MinIO bucket. No second service or timer is needed. The Home manifest has no Accounting secret references. The new destination is only in the encrypted list, so older Ramjet images cannot silently produce a plaintext backup.

Before activating this manifest:

- Create the dedicated accounting_backup LOGIN role with no administrative roles, and grant only CONNECT on accounting, USAGE on its application schema and SELECT on existing and future owner-created tables and sequences. Do not grant global read roles. Verify that the role cannot write or access unrelated application records.
- Keep its credentials under the existing postgresql-b1 resource's accounting-backup section. Store the independent strong random archive passphrase (at least 32 characters) under the Accounting-specific recovery item with an authorized recovery audience. Never put secret values in Git or the bucket.
- Resolve the new B1-only references before synchronizing this manifest to B1; preflight the existing Go Ramjet environment and exact qualified release image. Never send these references to Home.
- Verify the expected backup/postgre/prod/accounting/accounting-YYYYMMDD.gz.age object through an authenticated private MinIO session, pin its immutable version (or verified ETag and ciphertext hash if versioning is unavailable), ensure anonymous access is denied, decrypt without persisting plaintext, and restore into an isolated disposable database. Verify expected synthetic records and login behavior. Do not ingest real records before recovery acceptance passes.
- On rollback, restore the previous Ramjet configuration; retain the database and every encrypted recovery object.

The standard daily schedule and retention stay unchanged. Existing backup entries retain identical configuration. Partial or invalid Accounting configuration fails preflight without printing credential values.
