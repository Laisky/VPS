# B1 Redis configuration

The existing Redis configuration contains only persistence and data-directory
settings. It now lives in VPS, mounted read-only at the same container path.
Data bind mount, Redis image, command, ports and all active settings are
unchanged. No 1Password item is required for nonsecret configuration.

```sh
docker compose -p vps -f b1-docker-compose.yml --dry-run create redis
docker compose -p vps -f b1-docker-compose.yml up -d --no-deps redis
```

The required bind deliberately does not auto-create a missing file. The old
private source can remain until a separately approved rollout; no live changes
are made by this PR. Do not add credentials to the public Redis config.
