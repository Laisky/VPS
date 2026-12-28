# Bounded application HTTP and queued-job metrics

Home VictoriaMetrics scrapes the already-published Tailnet-only B1 GraphQL
(`100.122.41.16:17800/metrics`) and Go Ramjet
(`100.122.41.16:24456/metrics`) listeners, one scrape per producer. No network,
port, credential or exporter changes are required; other scrape jobs and
GraphQL runtime/subsystem families remain unchanged.

## Producer and consumer contract

Both producers pin `go-gin-prometheus` at `12952baef846` and opt into
bounded labels before registering routes. Audited sources: GraphQL
`79079ba2bc0bc80348c9acca87be9cc18c540ae2`; Go Ramjet
`359efcc566a9f0f263775d1103a7b3e76143b34c` (including #136 queue metrics).
The counter uses `code,method,handler,host,url`, the duration histogram
`code,method,url`, and size summaries are dimensionless. In bounded mode
`url` is a registered Gin template or `unmatched`, unknown methods are
`OTHER`, and hosts outside the configured set are `other`.

The consumer does not assume bounded instrumentation survives rollback.
`promscrape.yaml` explicitly lists the approved templates, public finite
virtual hosts, standard methods/OTHER, status codes 100--599 and exact
histogram buckets. GraphQL's root aliases and Go Ramjet's compiled router
definitions are reviewed independently; wildcard syntax is escaped so a
raw URI cannot match a route template. New or unknown paths (including
build-dependent asset names) are rejected, never mapped to an arbitrary
label. Only the literal producer fallback `unmatched` is accepted. Public
Nginx vhosts are enumerated as exact names; wildcard subdomains are not
accepted. After validation, `url` becomes `route` and the original URL
and handler are removed; conditional labelkeep retains only the known
metric schema. Known raw identifier dimensions are rejected. Unknown
extra label names are removed rather than persisted. The original
metric family names are retained.

The Go Ramjet queue histogram uses the exact
`ramjet_queued_job_duration_seconds_{bucket,sum,count}` families and
finite compiled task-package names (or `other`), the three outcomes
`success,panic,interrupted`, and fixed histogram buckets. No job
identifier, function arguments, payload, URL or customer label is stored.
Older producers that do not export this family simply yield no samples.

The existing 30-second scrape interval, 4 MB scrape bound and
2,000 sample/active-series limits remain in place for both application
targets. Rejected samples are absent, not rewritten to an arbitrary
route or merged across unknown identifiers. Unexpected new routes/task
groups require a deliberate source-contract and scrape-policy review;
do not widen the expressions to path prefixes or wildcard host patterns.

## Acceptance

The native CI matrix qualifies both the active immutable Home image from
`compose/home.yml` (v1.153.0 at the original release) and the explicitly pinned
v1.132.0 historical compatibility image. The active role is the default and
tracks the Compose pin rather than a duplicated fixture tag. Each role
runs a network-disabled full-config dry-run and actual scrape/storage
regression against two isolated synthetic loopback targets in
`tests/native/test_bounded_app_metrics.py`. The regression covers
legacy raw URI/unknown host/custom method/invalid status, wildcard
versus raw-path differences, forged privacy labels, exact buckets,
job identifiers and unknown extra labels, plus unchanged old GraphQL
runtime/enumerated series. It must not contact any production target.
The release still requires the ordinary independently approved
Home VictoriaMetrics deployment and read-only live freshness verification.
