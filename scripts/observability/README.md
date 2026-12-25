# Active observability operations

The canonical Home services are managed by scripts/vps-compose home.
Use scripts/observability/edge-compose for the separate B1
observability-qualification project; supply the already qualified immutable
VPS_EDGE_IMAGE. It resolves only the B1 edge reference manifest.

health_check.py remains the B1 bounded live health/freshness probe. The
active cron uses both private-HTTP TLS-retirement flags and --persist.
Preserve its cadence, state and result semantics; migrate the script path
only after the canonical role deployment is accepted. The former internal
TLS renewal and disabled boot helpers are retired; their exact historical
source is in Git history and the preserved recovery worktrees. Do not
enable or run old installed disabled units or recreate stopped roles.

No credential values, generated certificates/keys, or runtime state belong
in this source tree. Use the canonical configs/home/observability and
configs/b1/observability source paths.
