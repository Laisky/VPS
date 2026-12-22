# Home observability gateway credential source

The gateway already supports HOME_TOKEN directly as an environment variable.
Its existing token is now supplied by the same verified credential in 1Password.
No change to TLS, certificates, upstreams, retention, limits or image. The
shared Home launcher includes the new reference automatically.

```sh
./scripts/vps-compose home config --quiet observability-gateway
./scripts/vps-compose home up -d --no-deps --no-build --pull never observability-gateway
```

Compare the actual effective Compose hash and token bytes to the live service
without logging them; identical configuration requires no restart. The generated
TLS secret directory is host-managed state and remains in place; move it only
with its renewal and consumer changes. The older edge/qualification overlay
still consumes its previous private input files; preserve them until that
separate migration, and do not rotate the shared token during this change.
