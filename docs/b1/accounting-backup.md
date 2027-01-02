# Accounting recovery on B1

Accounting uses the existing B1 Go Ramjet PostgreSQL backup schedule and private MinIO bucket. No second service or timer is needed. The Home manifest has no Accounting secret references. The new destination is only in the encrypted list, so older Ramjet images cannot silently produce a plaintext backup.

Before activating this manifest:

- Create the dedicated accounting_backup LOGIN role with no administrative roles, and grant only CONNECT on accounting, USAGE on its application schema and SELECT on existing and future owner-created tables and sequences. Do not grant global read roles. Verify that the role cannot write or access unrelated application records.
- Keep its credentials under the existing postgresql-b1 resource's accounting-backup section. Store the independent strong random archive passphrase (at least 32 characters) under the Accounting-specific recovery item with an authorized recovery audience. Never put secret values in Git or the bucket.
- Resolve the new B1-only references before synchronizing this manifest to B1; preflight the existing Go Ramjet environment and exact qualified release image. Never send these references to Home.
- Verify the expected backup/postgre/prod/accounting/accounting-YYYYMMDD.gz.age object through an authenticated private MinIO session, pin its immutable version (or verified ETag and ciphertext hash if versioning is unavailable), ensure anonymous access is denied, decrypt without persisting plaintext, and restore into an isolated disposable database. Verify expected synthetic records and login behavior. Do not ingest real records before recovery acceptance passes.
- On rollback, restore the previous Ramjet configuration; retain the database and every encrypted recovery object.

The standard daily schedule and retention stay unchanged. Existing backup entries retain identical configuration. Partial or invalid Accounting configuration fails preflight without printing credential values.

## Verified recovery procedure

A PostgreSQL per-database logical dump retains object owners and ACLs but does not
export cluster roles or their password verifiers. Before replay, create the
required role shells in an isolated recovery cluster, with no administrative
privileges and no usable credentials:

```sql
CREATE ROLE accounting NOLOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;
CREATE ROLE accounting_backup NOLOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;
CREATE DATABASE accounting_recovery OWNER accounting;
REVOKE ALL ON DATABASE accounting_recovery FROM PUBLIC;
```

Use `vpsctl accounting-restore-check` for the isolated Dev restore qualification of a verified owner-private .age archive; the command authenticates the entire bounded archive before replay and verifies scoped data/schema parity when an independent quiescent source fingerprint is available. Use the procedure below for the complete independent recovery proof, including role/ACL verification not inferred by the fingerprint.

Fetch the exact authenticated object VersionId and compare its normalized
HEAD/GET ETag and a ciphertext SHA-256; never substitute a newly generated dump
for the accepted immutable object. A reverse proxy may omit HEAD Content-Length
or return a weak ETag; require the exact VersionId, match normalized ETags,
measure retrieved bytes, and verify ciphertext authentication. Confirm anonymous
read is denied. Decrypt and decompress via an anonymous pipe directly into
`psql -X -v ON_ERROR_STOP=1 -d accounting_recovery`; never persist plaintext.
Verify expected schema and Goose migration version, data reconciliation for the
actual recovery scope, and SELECT privileges on all owner-created app tables for
the dedicated backup role. An incorrect archive passphrase must fail.

For authorized production recovery use the existing 1Password Accounting app
key and dedicated role fields independently from the archive passphrase. Set
new or restored role LOGIN credentials with native `psql \password` over
protected input and keep them out of commands/logs; do not export the cluster's
role password verifiers or grant unrelated roles. The isolated qualification
uses NOLOGIN shells because it does not require a production login or real data.

First live acceptance recovered the actual immutable encrypted schema-only
archive in an isolated PostgreSQL 17.12 fixture: all 17 app tables, applied
Goose version 3 and backup SELECT ACL preserved. SQL replay plus verification
took 1.437 seconds; authenticated exact-object retrieval, decryption, isolated
fixture startup, replay and verification took 23.71 seconds. These are
schema-only measured recovery durations, not a full-data RTO. Verify against
the expected version and actual data scope on every future recovery.
