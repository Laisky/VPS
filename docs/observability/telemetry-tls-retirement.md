# Retire obsolete internal TLS listeners

> Historical migration procedure. Both roles have now retired. The active B1
> health checker performs only private-HTTP/freshness checks, without a CA
> file or legacy checkout. Existing retirement flags are accepted as no-ops
> for independent cron migration. Use the current operational README.

This final stage assumes the already-deployed dual-transport transition (#42/#45)
and native private receivers, plus **actual** completed #50 and all producers
using the private Docker alias. It is not permission to recreate either service
while legacy ingress exists. Do not enable MagicDNS, request or renew certificates,
modify public SWAG, change firewall rules or export credential values.

- Edge retains precisely the private receiver 172.19.255.250:4319, existing
  Docker bridge identity, existing Home destination URLs and bearer references,
  WAL generation/path/CAP/resource limits, and the existing metrics management
  port. The native image requires a primary listener; bind it on
  127.0.0.1:0 (ephemeral loopback only) without TLS. No host OTLP port is
  published and the legacy secret directory is no longer mounted.
- Home retains authenticated 100.69.166.78:14328/4319, existing B1-only
  Tailscale pre-DNAT rules, metrics port, bearer reference, existing named
  persistent queues/exporters and state path. Only the TLS receiver and its
  pipeline references, old 14318 publication and whole secret bind are removed.
  The existing config resolver reads the same canonical opaque 1Password
  references. No new items, tokens, or credential files are introduced.

## Serial deployment and rollback

1. Confirm all three B1 app producers are actually on the private alias, no
   unclassified/legacy callers (including stopped rollback services and external
   hosts), private empty unauthenticated POST returns 401 on both receivers,
   current B1-to-Home traffic and durable queue recovery healthy, no in-flight
   unbounded export; confirm no other operations active. Preserve exact previous
   source revision, resolved protected models, immutable image IDs and state.
   Do not print resolved Compose or environment. Retain old TLS keys and old
   model as untouched private rollback material, without renewing.
2. Render candidate and rollback under the existing read-only op service
   accounts. Compare all unchanged fields including auth and queues in memory.
   Recreate only B1 edge from its standalone project using exact existing image
   and wrapper prefix in the historical edge document. Stop gracefully, preserve
   existing /state, no deps/pull, check exact new bind and private-only listener,
   unauthenticated refusal, normal fresh organic logs/metrics/traces and bounded
   WAL recovery. If any failure restore original edge with exact previous
   source/image/state; no broad Compose invocation. Retired port must refuse.
3. Only after edge accepted and no Home legacy callers, apply selected Home
   gateway with scripts/vps-compose home and exact running collector image,
   maintaining the current state bind and pre-DNAT guard. Verify old port closed,
   private refusal and organic queue processing; restore exact old gateway
   source/image/model if not accepted. Other containers remain unchanged.
4. The existing B1 health checker accepts repeated --retired-tls edge and
   --retired-tls home flags. **Only after each role is accepted** add its flag to
   the existing B1 health_check.py --persist cron command; all private auth,
   WAL readiness, business, freshness and queue checks still run. On rollback,
   restore the prior command. The default remains dual TLS monitoring, which
   detects real failures until retirement.
5. On each host after that host's TLS listener is accepted retired, securely
   preserve the existing user crontab (owner-only backup) and remove only its
   telemetry renew_tls.py cron entry. Verify all other entries unchanged and no
   live TLS renewal timer remains. The historical observability-start.service
   is already disabled/inactive on both hosts; leave disabled, do not start or
   repurpose it. Do not change public SWAG renewal. Do not remove old private
   rollback material or historical vault fields as part of this runtime cutover.

Retirement isn't complete until both roles and monitor/renewal changes are
verified. If either role remains dual, keep its TLS checks and existing state.

Native regressions use the exact deployed receiver images and synthetic auth,
isolated networks/state, three-signal edge forwarding and Home persistent
export, retired port denial and wrong bridge denial. Existing historical
frozen models are compared after only the explicitly approved subtractions.
