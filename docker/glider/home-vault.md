# Home Glider configuration migration

Both Home Glider proxies use the tested compatible versioned image
ppcelery/glider:0.16.3-vault.1 and the canonical component item glider-home
with individual private directive fields. The complete active configuration is tracked
in configs/home/glider; old commented credential examples remain private. Config is materialized only in
the required tmpfs via the entrypoint. Ordinary Docker metadata contains
the environment; do not log it. No private config bind, port, network, DNS,
restart, logging or upstream change.

```sh
./scripts/vps-compose home config --quiet
./scripts/vps-compose home pull glider glider-gfw
./scripts/vps-compose home up -d --no-deps --no-build --pull never glider
./scripts/vps-compose home up -d --no-deps --no-build --pull never glider-gfw
```

Cut over separately only when each existing service has no active connections
and passes baseline HTTP/HTTPS proxy behavior. Preserve existing image and
private file until exact native config, listener behavior and unaffected
services are accepted. If a service cannot resume, rollback only that service.
