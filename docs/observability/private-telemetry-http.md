> **Historical additive transition:** final TLS retirement and backward-compatible rollback are specified in [telemetry TLS retirement](telemetry-tls-retirement.md). Do not use this historical procedure to recreate the final configuration.

# Private telemetry HTTP transition (Home receiver phase)

The Tailnet is the transport security boundary. The existing Home gateway
continues to accept HTTPS on 100.69.166.78:14318. Add a second authenticated
OTLP/HTTP receiver published **only** at 100.69.166.78:14328. Both receivers
share exact memory limiter, processors, persistent exporter queues,
backend destinations, existing HOME_TOKEN and storage mount. No parallel
gateway or second data copy. Native nonsecret gateway YAML is now in VPS.
Neither public SWAG nor other user traffic changes.

Only B1's Tailnet address 100.122.41.16 may send plaintext remote OTLP
to the new port. Before publishing it on Home, install the two verified
rules in the dedicated nftables table from home-private-ingress.nft:
exact IPv4 destination TCP14328, drop non-tailscale0 ingress and drop
non-B1 source. The table runs before Docker DNAT; it neither flushes the
system ruleset nor affects existing TLS or other ports. Install the
reviewed root-owned files once, without replacing unrelated existing files:

- /etc/vps/observability-home-private-ingress.nft (0644 root)
- /etc/systemd/system/home-private-ingress.service (0644 root)

Enable/start only this oneshot guard and verify the exact two rules before
publishing HTTP. It is ordered before Docker at boot but does not make
global Docker startup depend on a telemetry-specific guard; no daemon
restart or global UFW/Tailscale setting changes. Primary exposure boundary
remains literal Tailnet host bind, plus bearer authentication. If the
guard is absent, hold the new plaintext listener; do not deploy it until
the guard is restored and validated. The old TLS listener remains available.
Any later unit failure is a scoped alert/safety issue; never enable broader
listening as fallback.

Test a disposable synthetic authenticated listener on the exact new
Tailnet port with the guard already loaded: B1 positive and missing/wrong
token negative, uninvolved source denied, other interfaces cannot reach
it. No production token in that fixture. Remove the fixture and retain
guard. Before production cutover, verify actual current legacy HTTPS/auth,
queue/state path and service identity, same exact image, other services
unchanged, native full candidate parser. Require a suitable idle ingress
window using actual container namespace as well as host port. Recreate only
the existing gateway, no dependencies/pull, preserve the original data
directory. Check old HTTPS and new private HTTP both authenticated, missing
token 401, B1 reachable and uninvolved source denied; verify actual pipeline
health and siblings unchanged. If not, restore exact previous selected
service/config/image and existing state; guard can remain because it
matches only the new port and does not break old TLS.

Next B1 edge keeps existing HTTPS listener during transition and adds
token-authenticated HTTP on vps_default Docker network (explicit
observability-edge alias, no public/host HTTP publish). Switch B1 edge
outbound to new Home Tailnet endpoint only after it passes acceptance;
switch individual apps independently once B1 HTTP is reachable. Existing
Go Fluentd queue and native credentials unchanged. Remove legacy TLS
listeners, CA/cert mounts and telemetry-only renewal dependencies after all
clients are verified and no TLS traffic remains. No MagicDNS/issuer settings
or public SWAG changes.

Native opt-in test_gateway_private_http.py uses the exact existing
collector image and screened public config, isolated synthetic same-auth
TLS/HTTP requests and real shared persistent export pipeline; authenticates
negative/positive requests and confirms both markers forwarded exactly once
without production data. Actual port and guard acceptance are separate
deployment gates.

## One API final producer
The dual-mode One API image has already been published and deployed; preserve
the exact running immutable image, without pulling or rebuilding. Keep the
original TLS override until the pending GraphQL guarded cutover and both
prequalified B1/FS Nginx maintenance guards are accepted. This change adds
exec-with-env to scripts/vps-compose, a file explicitly checked by those
guards; do not change or bypass the guard. Revalidate current native selected
models, images, and client/queue health before a future scoped cutover.
The existing guarded workflow selects oneapi only and retains all source
config and previous image for rollback. No automatic deployment is intended
from this VPS source change.

For the release, require exact protected Compose render and edge alias/auth
preflight (401 without token, 415 empty authenticated POST), preserved SQL,
usage, trace and queue policy, no accepted active request sockets, verified
immutable old image/override rollback, and no concurrent service recreation.
Use the existing guarded one-service deploy; never run a general Compose up.
Verify health, exact image revision, log/span/metric acceptance and sibling
container IDs; retain old HTTPS listener and old config/CA until acceptance.
