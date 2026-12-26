# Observability source ownership and deployment

Active Home services use compose/home.yml and configs/home/observability/.
The B1 edge is its own stable observability-qualification project defined by
compose/observability/b1-edge.json and configs/b1/observability/edge-private.json.
Use the host accounts and canonical reference manifests; the B1 edge-role
launcher explicitly resolves only configs/b1/observability/edge-server.env.

- Home service operations: scripts/vps-compose home, selected service only.
- B1 edge operations: scripts/observability/edge-compose with the already
  qualified immutable VPS_EDGE_IMAGE, selected service only.
- Home gateway and edge private HTTP preserve the existing bearer tokens and
  Tailscale/private Docker encryption. Public SWAG HTTPS is separate.
- Metric scrape and Grafana provisioning/dashboard source is public, canonical
  and byte-identical to the accepted historical deployment. Stateful data,
  queue/WAL paths and generated identity material remain outside Git.
- The root-installed Home private ingress unit and nft rules remain intact,
  source tracked under configs/home/observability. Do not restart it for a
  source-only move.

The old standalone root observability project, internal TLS renewal and
disabled boot helper were superseded by the audited active #56 role delivery.
Their original source remains available in parent Git history 53b5554 and
persistent recovery worktrees, not as runnable legacy deployment paths. Keep
old stopped containers/durable state and owner-only backups for separately
authorized recovery; never restart retired roles simply to validate cleanup.
The active B1 health cron must point at the verified canonical health script
with both retired-TLS flags, preserving cadence and state, before retiring
its old role-source dependency.

Run the native behavior suite and canonical boundary checker without secrets:

    python3 .github/scripts/check_observability_boundary.py
    python3 -m unittest discover -s tests

The role mounts, exact selected images, state paths, auth and all sibling
container identities are acceptance gates. On any unexpected degradation,
restore the selected prior exact service first.
