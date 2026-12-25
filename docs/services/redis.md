# B1 Redis configuration

The existing Redis configuration contains only persistence and data-directory
settings. It now lives in VPS, mounted read-only at the same container path.
Data bind mount, Redis image, command, ports and all active settings are
unchanged. No 1Password item is required for nonsecret configuration.

The host-wide Compose interpolation requires the B1 credential launcher even
for this nonsecret service. Run from the VPS root:

```sh
./scripts/vps-compose b1 --dry-run create redis
./scripts/vps-compose b1 up -d --no-deps redis
```

The required bind deliberately does not auto-create a missing file. The old
private source can remain until a separately approved rollout; no live changes
are made by this PR. Do not add credentials to the public Redis config.

## Acceptance

The default behavior test freezes the original service and all five persistence
settings. To additionally verify exact-image AOF restart persistence with a
disposable no-network container and a temporary Docker volume, run:

```sh
REDIS_ENGINE_TEST=1 python3 -m unittest discover -s tests -p test_redis_public_config.py
```
