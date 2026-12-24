> For the final TLS retirement, see [telemetry TLS retirement](telemetry-tls-retirement.md). The additive procedures below describe the earlier transition and rollback only.

# Non-home release and isolated qualification compatibility inputs

Production home uses only `../home-docker-compose.yml`, with every service defined
directly. This directory is not included or overlaid by home.

The existing edge/application release and disposable qualification inputs remain
here to preserve their separate callers and reviewed manifests. Private native
program configuration, env files and secrets remain in configs. No resolved
credentials or runtime data belong in this public repository.

See [source ownership and rollout](../docs/observability-repository-boundary.md).

## B1 application telemetry

Ramjet and GraphQL send OTLP HTTP directly to the authenticated
http://observability-edge:4319 listener on their existing private vps_default
Docker network. This listener must not publish a host port. The edge forwards
across Tailscale to the separate private Home receiver. Bearer authentication
and the existing bounded app queues/durable edge queue are unchanged; stdout
remains enabled.

Ramjet and GraphQL explicitly opt in with APP_LOG_OTLP_ALLOW_PRIVATE_HTTP=true,
retain the individual read-only /run/observability/edge-token bind, and do not
use an OTLP CA file. One API remains on the unchanged old authenticated HTTPS endpoint until its independently qualified release; do not modify its override or CA.

Before switching any app, publish and verify the additive HTTP listener and
an independently compatible app image. Keep the old HTTPS listener available
until all clients have migrated. Prepare B1's canonical vault reference using
the existing scripts/vps-materialize.py procedure (compose-files/b1.json);
verify the token's exact bytes, owner UID/GID 1000 and mode 0600 in the protected
directory. The edge uses the same canonical field in observability/b1-edge-server.env. Never disclose or rotate existing tokens as part of a transport change.

Validate the resolved Compose model privately. Select and recreate only one
service at a time in a coordinated maintenance window using its established
image release procedure. Do not restart unrelated services. After each service,
verify actual fresh logs, metrics/traces where applicable, receiver auth
rejection on missing token, queue health and the absence of unrelated container
changes. Do not remove legacy credentials, CA material or state until final
end-to-end acceptance.

### Acceptance and recovery

A historical VictoriaLogs query base was `http://100.69.166.78:19428`, with UI `/select/vmui/` and LogsQL API `/select/logsql/query`. Verify current endpoints and access before use; these are not evidence of current runtime state. Use an explicit recent time range and `service.name:="go-ramjet"` or `service.name:="graphql"`. Historically stored labels included `host.name` and `deployment.environment.name`, and Body appeared as `_msg`; verify the current schema. Acceptance must assert a known harmless original operational message and its fields, not only a row count. Do not expose request bodies or credentials while collecting evidence.

Application SDK queues are bounded and memory-only. The two services use `stop_grace_period: 30s` to allow the sequential 10-second HTTP drain and 10-second SDK flush plus margin. Docker Compose otherwise defaults to 10 seconds before SIGKILL ([Docker documentation](https://docs.docker.com/reference/compose-file/services/#stop_grace_period)). Normal process shutdown flushes within a finite deadline; abrupt exits and pre-collector-ACK loss remain possible. The documented go-fluentd design acknowledges durable admission and later replays accepted work to the persistent home gateway; verify the deployed version and configuration. Ambiguous acknowledgements can duplicate. A historical home retention setting was 100 years; verify the current setting and available disk space. Monitor queue storage, free bytes/inodes and oldest pending age independently.

If optional OTLP configuration prevents a healthy service start, follow the attended application rollback procedure for the affected service and validate the resulting logging path. Preserve private credential files, accepted collector state and all historical data. Do not roll back or delete shared collector queues. Actual image rollback follows each application's established approved release procedure; this change creates no local rollback tag or image.

Public logs ingress remains unchanged. Internal HTTP adds no public ingress or Tailscale DNS change.
