# Active observability operations

The canonical Home services are managed by scripts/vps-compose home.
Use scripts/observability/edge-compose for the separate B1
observability-qualification project; supply the already qualified immutable
VPS_EDGE_IMAGE. It resolves only the B1 edge reference manifest.

health_check.py remains the B1 bounded live health/freshness probe. The
current private-only deployment uses --persist. Both internal TLS listeners
have retired; no certificate, CA file, or legacy configuration checkout is
required. Existing cron commands with --retired-tls edge/home remain valid
during the independent code rollout; remove those no-op flags when updating
the cron command. Preserve its cadence, state and private-check result
semantics. The former internal TLS renewal and boot helpers are retired;
do not enable or run them or recreate stopped roles.

No credential values, generated certificates/keys, or runtime state belong
in this source tree. Use the canonical configs/home/observability and
configs/b1/observability source paths.
