# Accounting: canonical release on B1

Accounting is a private financial-record application. The public HTTPS host serves
the authentication shell and authenticated application, never the raw database or
diagnostics. The service is part of the standard B1 Compose project and host credential manifest. Provision only the dedicated references before merging/synchronizing the source.

## Prerequisites (verify in order)

1. Build and accept the Accounting app CI at the exact source revision. Use its
   qualified `ghcr.io/laisky/accounting@sha256:...` digest, never a floating tag.
   Confirm registry read access to that exact image on B1. Do not add account-wide
   access or new credentials unnecessarily.
2. Provision the dedicated database and login role `accounting` on the existing
   B1 PostgreSQL cluster, with no superuser, create-role, create-database or
   cross-database grants. The role owns only its database/schema because the app
   runs Goose migrations during startup. Review default PUBLIC privileges and
   verify connection isolation without reading unrelated databases. Do not
   reinitialize the cluster. Check any existing Accounting data for migration
   before first startup; never silently replace an existing database.
3. Put database name, username and password in the **existing** postgresql-b1
   resource item, under its Accounting section; the app encryption key belongs
   only in the separate `vps-b1-accounting` resource. The checked-in env file
   contains references, not values. Verify nonempty exact references with the
   existing read-only B1 service account and do not echo them. Maintain the app
   encryption key independently of the DB password; do not regenerate on restart.
4. Verify the issuer's trusted public Ed25519 key using the established SSO
   configuration, and register the exact callback
   `https://accounting.laisky.com/api/v1/auth/sso/callback` for client ID
   `accounting`. The canonical `configs/b1/accounting/sso-client.json` is added at
   vault resolution to the existing issuer registry, preserving all other client
   entries; conflicts fail closed. Activate this single GraphQL configuration
   change under its normal guarded rollback/release procedure before the app.
   Verify public issuer metadata advertises the exact callback. The app uses
   registered authorization code + S256 PKCE and local signature validation.
   Local email/password login, registration, passkeys and TOTP are disabled in
   production; only trusted SSO identities are auto-provisioned. Verify TLS and
   DNS without touching other domains. The verified public Ed25519 key is pinned centrally at
   `configs/b1/sso/issuer-public-key.pem`; the launcher reads it directly, not
   an extra credential. Issuer rotation must update this public pin in a normal
   source review before changing signing authority; mismatched signatures fail
   closed. No automatic trust fallback.
5. Add an encrypted Accounting backup/restore acceptance to existing operator
   database backup scheduling and private MinIO storage before taking real financial
   data. Exercise an isolated restore with synthetic records and explicitly
   verify recovery of the app encryption key. Do not persist plaintext dumps on
   B1 or in Git, and do not change existing backup selection or retention.

## Selected-service rollout

From current canonical VPS source on B1, after all prerequisites and endpoint
port/network checks. For upgrades, retain the old image and create an encrypted,
quiescent backup using the existing Accounting backup role; verify a separate
restore before running migrations. Keep the existing SSO registration, DNS and
ingress unchanged unless the upgrade requires a separately reviewed change.

```sh
./scripts/vps-compose b1 config --quiet
./scripts/vps-compose b1 pull accounting
./scripts/vps-compose b1 up -d --no-deps accounting
./scripts/vps-compose b1 ps accounting
```

The exact immutable image and role must be verified. Confirm loopback
`http://127.0.0.1:18084/readyz` has `database: ok`, SPA and static assets serve,
and unauthenticated data routes deny. Do not test with real financial records.
The standard B1 project uses the existing default network for the dedicated PostgreSQL service and trusted edge. Trust only the verified host-side bridge gateway (172.19.0.1) for forwarded client identity; host-mode Nginx overwrites that header and the app remains loopback-published. Target only Accounting during initial deployment; do not recreate unrelated containers.

Only for a reviewed ingress change, validate **the actual running Nginx**
configuration and reload the existing container (no recreation). Test the apex
landing and previously advertised routes against their pre-release baseline; on
the Accounting host verify HTTPS, private/no-store response headers, diagnostic
denials, SSO beginning and exact callback acceptance with a synthetic identity.
Never log the authorization code, cookie or finance data. Do not publish the
Accounting card on the apex until its route and registered SSO are accepted.

In case of failure, stop only Accounting with `scripts/vps-compose b1 stop accounting`,
preserve the migrated database and encryption key, and restore the old image and
verified backup if rollback has no intervening user writes. Never discard user
writes or roll back the shared database cluster. Restore ingress only if it was
changed; verify old sibling behavior.

## Observability

The app exposes health and readiness on its private loopback address. Public Nginx rejects metrics/pprof. Native logs, RED and domain metrics, and traces use the authenticated B1 OTLP edge once (no duplicate Prometheus scrape). Logging is bounded, native request
logging uses sanitized SSO paths; Nginx never logs callback query strings. The existing authenticated B1 observations edge is the sole telemetry push destination. Its canonical 1Password reference is reused, not duplicated. Validate actual private log/metric/trace receipt with synthetic markers only; never export financial data, cookies, raw URLs or arbitrary identifiers.
