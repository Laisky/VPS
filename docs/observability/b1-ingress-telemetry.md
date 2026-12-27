# B1 privacy-minimized ingress telemetry

The existing Nginx access logs are file-based. They were not visible in
VictoriaLogs when investigating a browser asset preload failure. This adds a
second, deliberately small record to each existing explicit HTTP access-log
context on B1, without changing the original log, routing, TLS or authentication.
Default/redirect-only contexts without explicit access logging and stream
protocols are outside this initial scope. SWAG continues handling public certs;
no changes to SWAG, public endpoints or Home are required.

The wildcard include is inert before the initial coordinated deployment.
The canonical B1 Compose model now retains both dedicated mounts and the private
collector for subsequent routine releases.
Each selected request emits a fixed server name, UTC timestamp, epoch,
status/upstream status, request and upstream elapsed seconds, and route family.
Generated static assets keep a bounded filename matching the existing asset
convention for deployment correlation; all other dynamic routes are classified.
No raw URI, query, IP, User-Agent, Referer, headers, body or credentials are
logged to the new file. Nginx JSON escaping is enabled. Static filename shapes
are not an authorization decision; they can be supplied by clients, so never
use this diagnostic store to hold sensitive asset names.

Go Fluentd's existing system accepts OTLP (durable admission), Fluent Forward
and best-effort Syslog; it does not tail local files. Use the same official
OpenTelemetry Collector Contrib family already operated on Home, with only
filelog, a persistent file cursor, bounded memory/CPU and authenticated
OTLP/HTTP to the existing B1 edge on `vps_default`, no host port or new
database. No raw legacy log directory, Docker socket, or other credential
mount is available to the collector. It reads only the dedicated file and
seven rotated siblings, and exports allowlisted fields. It uses the already
materialized UID1000/GID1000 read-only edge token, not a new secret or inline
environment credential.

## Activation prerequisites (do not perform during an unrelated maintenance)
- Existing authenticated private B1 edge must be healthy, canonical token
  must be present (mode0600 owner1000:1000), and launch checkout must include
  this exact source. Do not pull a newer Nginx image implicitly. Reconfirm the
  intended running Nginx container name and actual worker UID (the current
  image uses 101; collector UID/GID1000).
- Prepare dedicated host paths under `/var/lib/vps/observability/ingress/`
  (`logs` owner root:1000 mode0750, `state` owner1000:1000 mode0700).
  Create `logs/access.log` mode0640 owner101:1000 **only if absent**; never
  truncate existing state or logs. Verify the checked-in worker UID and exact
  Nginx container name. Use the canonical `b1-ingress.logrotate` and install
  the checked-in `vps-ingress-logrotate.service` and
  `vps-ingress-logrotate.timer` into /etc/systemd/system after validating
  with systemd-analyze verify and logrotate dry-run. Enable the dedicated
  hourly timer after the collector and Nginx are accepted. Its separate state
  file prevents interaction with the host's ordinary daily logrotate; do not
  install the same config into /etc/logrotate.d. Seven uncompressed rotations
  are intentionally retained to allow recovery after collector outages.
  Observe disk use and oldest unread file; capacity is finite, not a guarantee
  during unbounded outage or traffic.
- The canonical `compose/b1.yml` includes the ingress collector and both
  Nginx mounts. Privately validate the fully resolved model using the existing
  B1 manifest-aware launcher, with an exact existing Nginx image override when
  needed. Assert every existing service and Nginx credential/network mount is
  unchanged except the two dedicated mounts and new private collector. Start
  only the collector and validate its authenticated export before Nginx
  recreation. Recreate only Nginx with no dependencies or orphans after native
  syntax and ordinary-service preflight checks. Do not restart the B1 edge.
- Once accepted, normal `scripts/vps-compose b1` operations retain this
  telemetry configuration. A separate activation overlay is no longer required.

## Acceptance and recovery
Run `python3 tests/test_b1_ingress_native.py` on a test machine with
official image tags `nginx:1.30.8` and
`otel/opentelemetry-collector-contrib:0.161.0` already pulled. It uses synthetic
requests only; verifies absent/present optional include syntax, response/status,
original legacy logging, safe route classification, authenticated OTLP wire,
backpressure retry, persisted cursor, clean restart and file rotation.
The existing Nginx authentication tests should also pass before activation.

Live acceptance should query a narrow period for the known harmless synthetic
asset path, status and elapsed times in the existing private VictoriaLogs
query endpoint, service.name nginx-ingress. Verify normal requests and security
controls, old logs and sibling containers unchanged, no duplicated records in
the controlled restart/rotation test, and no sensitive fields in the new data.
The receiver retries downstream failure; no async exporter queue sits in front
of the edge's durable admission. Ambiguous ACK or abrupt crash can still
duplicate records, and files deleted after retention cannot be recovered.

If startup or health degrades, revert to the exact previous canonical
source and restore the original Nginx model/image. Stop only the new collector.
The wildcard include remains inert in the original model. Preserve the new sanitized file and collector state until accepted;
no old legacy logs, existing queues, secret files or data are deleted.

Primary references:
- [NGINX access log format and context](https://nginx.org/en/docs/http/ngx_http_log_module.html)
- [OpenTelemetry filelog collector receiver](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/receiver/filelogreceiver/README.md)
- [OpenTelemetry file storage](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/storage/filestorage)
- [Bearer token file authenticator](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/extension/bearertokenauthextension/README.md)
