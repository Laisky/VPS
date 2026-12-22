# Home Grafana credentials

The existing Grafana image reads `GF_SECURITY_ADMIN_PASSWORD` from its environment. Use the same value from the configs vault; public Compose never contains the value. No new image or application change is needed.

From the VPS checkout on home:

```sh
./scripts/vps-compose home config --quiet observability-grafana
./scripts/vps-compose home up -d --no-deps --no-build --pull never observability-grafana
```

Never give the tracked op reference file directly to Docker Compose. It must be resolved by op run, then validated and renamed by the shared preflight. The host launcher supplies all adopted credential references. The original configs file remains for old callers until their separate migration.

Before deployment compare the actual resolved environment and Compose config hash to the running container without printing either. An identical model needs no restart. Verify Grafana readiness at /api/health, unchanged data mount and image, and existing login. Grafana only uses the admin password to initialize a fresh database; migrating its source does not reset existing passwords. Do not rotate the credential or remove data.
