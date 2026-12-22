# Legacy Home OpenTelemetry Collector credentials

This is the existing legacy collector on ports 4317/4318. It keeps its
pinned image, receivers, exporters, pipelines and PostgreSQL credentials,
but reads a public native YAML config with native `${env:...}` substitution.
The two exact database credential values come from 1Password. The old
private YAML remains untouched for rollback.

From the VPS checkout on home, add the new reference file to every full-host
Compose call, in addition to all other adopted Home service credential files:

```sh
set -- --env-file=./minio/home.env --env-file=./observability/home-legacy-collector.env
if [ -f ./observability/home-grafana.env ]; then
  set -- "$@" --env-file=./observability/home-grafana.env
fi
op run "$@" -- ./scripts/vault-compose-env.py docker compose -p vps -f home-docker-compose.yml config --quiet otel-collector
op run "$@" -- ./scripts/vault-compose-env.py docker compose -p vps -f home-docker-compose.yml up -d --no-deps --no-build --pull never otel-collector
```

Do not pass the reference file directly to Docker Compose. The native parser
must validate the candidate first. Compare all noncredential program fields,
credential values, image and existing listeners in memory; no values should be
logged. A selected-service recreation is needed to change the config mount.
Schedule this only when traffic can tolerate a brief reconnect, and check
receiver and exporter health after the change. Restore the old Compose
service definition if the collector cannot resume.
