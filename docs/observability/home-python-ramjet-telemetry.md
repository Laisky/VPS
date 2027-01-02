# Optional Home Python Ramjet telemetry producer

## Source contract

Home uses only canonical `compose/home.yml` and the existing guarded
`scripts/vps-compose home` path. This change does not enable telemetry.
`configs/home/ramjet-python/telemetry-enabled.conf` is tracked as `false`.
The optional `telemetry-credentials.env` intentionally contains no active
reference and is excluded from the default Home credential manifest. The
launcher ignores inherited switch/token values; disabled and other-host runs
never resolve the optional reference. Missing/invalid switch, malformed or
multiple references, literal values and default-manifest inclusion fail closed.

A separately reviewed, independently authorized dedicated ingress credential
must be mapped before a later opt-in. The sole allowed active reference in the
optional file is a canonical `VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN=op://configs/…`
reference (use the actual approved item/field IDs, never invent one). The same
resolved value feeds the Ramjet client and its independent gateway
authenticator; neither the old HOME_TOKEN nor a B1 edge token is supplied to
the producer. The vault adapter rejects missing/invalid/duplicate-old bearer
values and never prints credentials. It selects fixed enabled/disabled
supplemental config names rather than an arbitrary path. Values remain in the
existing protected environment flow. The disabled model supplies an empty
optional token; the SDK checks its explicit false opt-in before reading it.

The application companion patch permits precisely the Home alias
`observability-ramjet:4320` in addition to the existing B1 alias, maintaining
strict explicit private HTTP opt-in, single unique RFC1918 DNS resolution,
literal dial, fixed signal POST/destination/headers, bounded body, no ambient
credentials/proxies/redirects, and unchanged HTTPS validation.

The Home canonical model adds a **private internal producer bridge** containing
only Ramjet and the existing gateway. Ramjet keeps its ordinary app network;
it never joins the datastore network. The bridge is inert even when disabled:
no receiver listens on 4320, and no new token is resolved. Existing gateway
and app ports, original network memberships, ingress firewall, image pin,
resource limits, data mounts, exporter queues, processors and pipelines are
unchanged. The default-disabled supplemental collector file is an empty map.
The enabled supplement appends one dedicated bearer extension and one
unpublished HTTP receiver to the existing pipelines, with 1 MiB body cap.
The gateway's in-container wildcard listener is also reachable by its
existing observability-network peers, but requires the dedicated producer
bearer. No new host port or datastore access is introduced. This is an
ingest/authentication boundary, not a guarantee against arbitrary payloads
from a compromised producer; the bounded SDK is the privacy boundary.

## Non-production acceptance

Run locked Python Ramjet telemetry and upload-job regression tests. Run VPS
source/guarded-wrapper/model tests with synthetic credentials:

```sh
python3 -m unittest discover -s tests -p test_home_ramjet_telemetry.py
python3 .github/scripts/check_observability_boundary.py
```

The native CI fixture pulls the **exact collector digest from canonical Home
source** and a disposable Python client image; the acceptance script itself
uses only pre-existing images and `--pull=never`:

```sh
bash tests/native/test_home_ramjet_telemetry.sh
```

It validates both combined collector configs with networking disabled; starts
the disabled gateway without a dedicated token, verifies existing authenticated
signals and closed producer port; starts the enabled gateway on two unique
internal networks, verifies exact DNS alias separation, all three native
OTLP endpoints, distinct synthetic bearers, absent/cross-receiver rejection,
no host-published port, unchanged existing receiver, and disposable cleanup.
Only empty synthetic protobuf requests, no production endpoints, no real
credentials or mounts; persistent fixture state is tmpfs. This demonstrates
transport/auth/config behavior, not actual downstream storage.

Source qualification on the candidate used the pinned Ramjet emitter/SDK
dependencies, native real aiohttp/protobuf tests, the original upload-job
regression, actual Docker Compose resolved selected models with synthetic
values, frozen pre-change Python/gateway/Grafana service contracts and private
ingress checks, and the exact cached collector image. No Home runtime read,
secret access or activation. Hosted CI, complete application image release
and a later authorized live acceptance remain distinct gates.

## Future release gates (not executed)

1. Approve the dedicated scoped credential and its role-specific canonical
   reference separately. Do not change the tracked false switch until the
   exact source candidate and immutable producer image are reviewed. Confirm
   normal protected wrapper authority; earlier runtime validation was denied.
   Do not bypass, print values, or perform broader telemetry reads.
2. Build/publish exact tested Ramjet image under the established guarded
   release mechanism; default disabled. Source-reviewed canonical flag and
   reference mapping are the only intended activation. Validate selected
   protected models without displaying secrets. Baseline target health,
   sibling identity/restart counts and bounded queue/storage health.
3. Apply the gateway config **first**, via the normal approved Home wrapper
   and selected gateway service only. Existing ingress, collector storage and
   service identities outside the target remain unchanged. Verify original
   receiver auth and fresh central data from existing producers, new private
   receiver exact DNS/auth and absence of any new host publish.
4. Activate the Python service using the existing selected-service immutable
   release procedure. Confirm normal health/application behavior and review
   only narrow fresh service-labelled signal counts and safe known operational
   fields for Ramjet under approved scoped queries. Real request trace sampling
   is 5%; one harmless request does not guarantee a sampled span. Correlate
   known sampled trace/log and cumulative metrics, no raw logs or request
   payloads. GPTChat asynchronous terminal telemetry must distinguish accepted
   jobs from completion; use naturally observed bounded outcomes or separately
   authorized synthetic job, not actual user uploads for testing. No claim
   of durable end-to-end delivery until independently verified.

## Rollback (only during a future approved activation)

- Restore tracked flag false and the previously healthy immutable app image
  through the guarded **single-service** release. Recreate Python only first,
  verify health, unchanged sibling identities/restarts; no token is resolved
  in disabled model. Preserve optional reference for approved rollback window.
- Restore gateway to its default-disabled supplemental config (or exact previous
  canonical source/image if necessary), using selected gateway service only
  after Python is disabled. Preserve original persistent WAL/data binds,
  original authenticated ingress, store containers and queue state. Verify
  existing signal freshness and native liveness. Never run Compose down,
  remove volumes, truncate WAL, expose data, or rotate unrelated credentials.
- The private bridge is inert on default-disabled canonical model. If exact
  previous topology must be restored, remove it only after both target
  services detach through an approved prior-model rollback and confirm it is
  unused. Do not delete a shared network. Revoke dedicated bearer only with
  separate appropriate authority. Record before/after image/config digests and
  health evidence; live fingerprints and values are not embedded here.
