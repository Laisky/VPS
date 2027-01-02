# VPS operations CLI (vpsctl)

Use one typed Go command for production operations instead of composing remote
shell strings. When a capability is missing, extend and qualify vpsctl first
rather than working around its guards. The Go module is scoped to cmd/vpsctl; only the existing Ramjet age encryption library and its pinned dependencies are used for authenticated restore. Build on
a Linux operational host from the reviewed VPS checkout:

    cd cmd/vpsctl
    go build -trimpath -o vpsctl .

All output is machine-readable JSON. Unknown host/service, image repository,
invalid SHA-256, unqualified release profiles and extra flags fail closed.
Use the full reviewed VPS Git revision, immutable registry digest and actual
running image **config ID**. Do not confuse those identities.

| Operation | Interface | Scope |
|---|---|---|
| Image evidence | vpsctl image-evidence --host dev --target-host b1 --service oneapi --image REPO@sha256:DIGEST --image-source APP_SHA | Already-local immutable candidate, exact platform/source/config and measured cumulative image bytes; does not pull or run image |
| Version | vpsctl version | Go runtime, platform, exact build VCS revision and modified flag |
| Configure | vpsctl configure --host b1 --root /canonical/VPS --expected-source VPS_SHA --apply | Owner-private local root convenience after exact source and host validation; not an authorization |
| Inventory | vpsctl list --host b1 | Every canonical service, including dormant profiles |
| Syntax | vpsctl validate --host b1 | Unresolved Compose syntax only |
| Vault preflight | vpsctl validate --host b1 --vault | Existing host manifest; quiet output |
| Current state | vpsctl status --host b1 --service wiki | Selected container identity, image and health fields |
| Worker idle evidence | vpsctl worker-idle --host home --service go-ramjet | Five consecutive read-only browser/HTTP quiet samples; not proof of complete queue drain |
| Health | vpsctl health --host b1 [--service wiki] | Observed runtime readiness and explicitly configured application probes; dormant states separately labeled |
| MeTube preflight | vpsctl metube-preflight --expected-source VPS_SHA | Read-only Home tenant directory, immutable running pin, public-key shape/distinctness, exact runtime mounts and sign-in availability; never reads tenant records |
| MeTube idle | vpsctl metube-idle --expected-source VPS_SHA --image-source APP_SHA | Five read-only samples from reviewed app's private Unix socket; admission remains open; never permits activation |
| Data preflight | vpsctl data-preflight --host b1 --service postgre --expected-source VPS_SHA | Canonical/live bind/listener metadata, actual data filesystem 20%+reserve, local image identity and existing PG native health or MinIO ready status; no data/bucket reads |
| Python Ramjet preflight | vpsctl python-ramjet-preflight --expected-source VPS_SHA | Home read-only canonical selected model, exact current immutable image, index mount/directory metadata, native and published health |
| Accounting restore check | vpsctl accounting-restore-check --archive PRIVATE.gz.age --sha256 CIPHERTEXT_SHA [--expected-fingerprint SOURCE_SHA] --apply | Dev-only isolated PostgreSQL 17, authenticate and decompress in bounded memory, verify scoped schema/data fingerprint; passphrase from stdin |
| Accounting preflight | vpsctl accounting-preflight --expected-source VPS_SHA | Read-only B1 canonical SSO/backup metadata, exact immutable runtime boundary, native DB readiness and public shell; never reads ledger data or claims a restore |
| Storage | vpsctl storage --host b1 --image-budget-bytes BYTES | Actual Docker storage and reserve |
| Baseline | vpsctl snapshot --host b1 --expected-source GIT_SHA > baseline.json | Selected metadata for all host containers before a release |
| Verify runtime | vpsctl verify-runtime --host b1 --service oneapi --baseline baseline.json --expected-current sha256:PRIOR_ID --expected-source VPS_SHA --image REPO@sha256:DIGEST --image-source APP_SHA | Read-only immutable image/OCI identity, runtime health, two stable probes and sibling parity |
| Plan | vpsctl plan --host b1 --service wiki --image REPO@sha256:DIGEST --expected-current sha256:CONFIG_ID --image-budget-bytes BYTES --expected-source GIT_SHA | No mutation; profile-specific required evidence |
| Stage | vpsctl stage --host b1 --service wiki --image REPO@sha256:DIGEST --image-budget-bytes BYTES [--apply] | Exact image pull only |
| Pin | vpsctl pin --host b1 --service wiki --expected-current sha256:CONFIG_ID --expected-source GIT_SHA [--apply] | Retain exact local rollback image and config receipt |
| Release | vpsctl release --host b1 --service wiki --image REPO@sha256:DIGEST --expected-current sha256:CONFIG_ID --image-budget-bytes BYTES --expected-source GIT_SHA [--apply] | Selected typed activation |
| Rollback | vpsctl rollback --host b1 --service wiki --rollback-ref RETAINED_REF --expected-current sha256:CONFIG_ID --expected-source GIT_SHA [--apply] | Exact retained local image; no pull |
| Clear recovery | vpsctl recovery-clear --host b1 --service wiki --expected-current sha256:CONFIG_ID --expected-source GIT_SHA [--apply] | Only after exact healthy prior runtime and reviewed canonical pin restored |
| Backup integrity | vpsctl backup-verify --archive PATH.age --sha256 EXPECTED_HEX | Ciphertext hash only, not proof of restore |

Use --root when the current directory is not the canonical VPS checkout.
Use --help after any subcommand for flags. Every mutating command is plan-only
by default; --apply is explicit and does not substitute for operator approval.
Avoid retyping hashes and flags: save a reviewed release plan as JSON, then
apply that exact typed plan (all identities and live preconditions are checked
again; derived fields are recomputed, never executed):

    vpsctl plan --host b1 --service wiki --image REPO@sha256:DIGEST --expected-current sha256:CONFIG_ID --image-budget-bytes BYTES --expected-source GIT_SHA > release.json
    vpsctl release --plan release.json --apply

The equivalent rollback dry-run JSON can be reused with
vpsctl rollback --plan rollback.json --apply. Plan files cannot be combined
with individual release flags.

## Activation contracts

The inventory covers all four host Compose files. The initial qualified
image-only executor covers B1 BroadcastChannel (channel_boardcast, upstream
image) and Wiki, which have no durable data mounts and have direct/public
content probes. The current canonical mutable image tags intentionally block
activation until a reviewed VPS commit pins that exact immutable image.
Read-only checks, planning, staging and pinning are shared operations; the
latter do not establish application compatibility.

The typed OneAPI, GraphQL and Go Ramjet (B1/Home) image-only adapters are also available behind its exact
source and reviewed rollback compatibility contract (see below). The registry
reports the existing service-specific workflow and required gates; generic
apply refuses other profiles. Migrate the remaining existing contracts
into typed adapters, rather than replace them with a general Compose up:

| Profile | Required native contract before apply |
|---|---|
| One API | Typed image-only adapter: exact prior/candidate OCI revisions, reviewed compatible schema/data, same resolved OTLP admission, existing compatibility overlays, exact health/rollback |
| GraphQL | Typed immutable image-only adapter: reviewed OCI/source compatibility, direct verified MCP discovery/tools, existing private telemetry mount and network, prior-image rollback and sibling parity |
| Go Ramjet B1/Home | Typed image-only adapter: exact compatible OCI revisions, network-none/read-only native settings check, five idle samples plus final quiet check, direct version and 20-second stable runtime, exact rollback; actual task acceptance remains separate |
| Python Ramjet | Typed read-only preflight verifies exact current immutable image, canonical runtime and index metadata, native/published health. Before apply: source provenance, same-resolved settings, idle and index/task compatibility, telemetry and actual task acceptance |
| MeTube | Typed read-only preflight validates canonical and running mount boundary, directory owner/mode and disk floor, distinct issuer PEMs and native/public sign-in; authenticated smoke, independently trusted pins, active-job/ingress gate, prior/candidate provenance and rollback remain required before apply |
| Accounting | Typed read-only preflight checks exact current image, canonical SSO and encrypted backup metadata, runtime root/listener/capability boundary and native DB/public readiness; encrypted independent restore, quiescence, candidate schema/rollback and authenticated transaction acceptance remain mandatory |
| Database/storage | Scoped backup/restore, version and format compatibility, native integrity and explicit recovery |
| Other infrastructure | Protocol-specific checks, configuration/network boundary, exact rollback |

This candidate does not replace the existing guarded source CI or database
backup/restore workflow. It is not an arbitrary shell or remote SSH runner.
A profile marked unsupported is not an accepted deployment. Use snapshot and
verify-runtime to remove manual command construction from existing guarded
workflows now. The latter verifies the actual registry image config ID, OCI
source where applicable, exact target, stable Docker readiness and unchanged
siblings. It separately reports whether the running image reference is
immutable and which application probes ran. OneAPI and Accounting check
native and public readiness; GraphQL checks direct native MCP metadata; MeTube checks its existing native sign-in
health endpoint; a profile without an application probe reports that fact.
This is shared runtime evidence, not proof of domain-specific release
acceptance such as tenant isolation, task completion, telemetry admission,
backup restore or database compatibility.

## OneAPI typed release candidate

The existing OneAPI source CI remains authoritative until the Go driver is
approved, installed, and the CI caller migrated. No service pin or current
workflow is changed by this candidate. The Go driver ports the exact existing
B1 guarded release: compatibility mode, canonical B1 + OneAPI overlays, one
normal host-native vault resolution, selected-model credential projection
confined to the child, unique private edge alias (or approved HTTPS CA/SNI),
401 then 415 OTLP empty-body admission, immutable Linux candidate OCI revision,
selected-only Compose recreate with the existing 420-second stop timeout,
stable native/public checks, and exact retained-image rollback.

Use the reviewed image-only compatibility contract for both app source
revisions. Do **not** declare rollback compatibility for an incompatible
schema/data migration. A qualifying workflow may capture the actual prior
image and OCI revision automatically, avoiding retyping either:

    vpsctl plan --host b1 --service oneapi --capture-current --image REPO@sha256:DIGEST --image-source APP_SHA --expected-source VPS_SHA --image-budget-bytes BYTES --rollback-compatible > oneapi-release.json
    vpsctl oneapi-preflight --plan oneapi-release.json
    vpsctl oneapi-preflight --plan oneapi-release.json --vault
    vpsctl release --plan oneapi-release.json --apply

The first preflight is plan-only, the second is a read-only live authentication
check through the existing native vault route. Release repeats the proof in
the same resolved process immediately before activation; it never trusts a
previous preflight or a mutable image tag. When manually supplying a prior
identity, use --expected-current and --expected-image-source. The plan refuses
apply if either OCI revision or reviewed backward-compatible schema/data
contract is missing. The actual current/prior local OCI labels are checked,
not assumed. CI must qualify the reviewed compatibility pair; this is not an
automatic migration safety oracle.

The owner-private active receipt records the exact immutable runtime config
and only its immediate compatible prior rollback pin. A rollback refuses
unrelated older pins or a mismatching OCI source pair. Interruption or failing
acceptance retains the recovery guard, which can only be cleared after
restored exact prior image/model/telemetry and rebuilt active receipt are
verified. Existing raw Docker and noncooperating legacy release jobs must not
run concurrently; integrate CI by calling this binary directly, not under a
nested vps-compose exec-with-env lock. Production OneAPI mutation has not been
tested or enabled by this draft; native model/probe/transaction tests are
isolated with synthetic data.

## GraphQL typed release candidate

The same saved-plan and active-receipt contract now covers B1 GraphQL, using
the existing canonical Compose definition and an immutable image-only overlay.
The native guard qualifies the selected model, exact read-only materialized token
mount and private telemetry network alias without reading token values; it
then validates the resolved Compose configuration quietly. Direct readiness
uses only the verified current container ID and its approved private network
address: JSON-RPC server/discover and tools/list, current protocol version,
required database-backed tool metadata, private cache scope, JSON/no session
header, response/time bounds. It never invokes any MCP tool or reads user data.

Use the same plan --capture-current, --image-source and --rollback-compatible
contract, with --service graphql and the GraphQL immutable repository digest.
The prior OCI source label is mandatory. The current historical GraphQL image
does not have that label: the next normal reviewed source build must establish
it before this driver can be adopted. Full production telemetry and any
migration/authentication-specific acceptance remain separate from direct MCP
readiness. The live B1 direct MCP probe was verified read-only using the
candidate binary; actual service activation was not performed. The source
metadata prerequisite is tracked in GraphQL #138; the current unlabelled
runtime must not be treated as an OCI-proven prior revision.

## Go Ramjet typed worker release candidate

The existing strict B1/Home worker contracts share the application image-only
transaction. Qualify the canonical environment-only command and settings
references, init, restart, logging, network, ports and mounts against the
current actual runtime. B1 retains the private telemetry token-file bind and
Home must have no mounts or published ports. No token file contents are read.

After the exact candidate OCI source is staged, run the app's native
--check-config with a temporary Compose project, network_mode none, no
inherited networks/ports/mounts/dns/envfiles, read-only filesystem, no image-declared anonymous writable volumes, all
capabilities dropped, logging disabled, no dependencies or pull and --rm.
The temporary override contains only reviewed unresolved RAMJET configuration
references; the existing native vault process resolves the actual settings
without printing them. Compose !override/!reset semantics are verified with
real non-mutating configuration tests for both hosts.

Use --capture-current, exact candidate digest/source, explicit reviewed
backward-compatible task/data contract and a saved plan as for OneAPI.
The idle guard reproduces the existing accepted Home release: five consecutive
browser/renderer-process and established HTTP socket quiet samples, then an
immediate final check before selected-only activation. These are observations
of crawler/HTTP activity, not proof of complete background-task queue drain.
The native version endpoint, init/exit/restart state, runtime model and
unchanged sibling identities must then remain stable for 20 seconds. Actual
end-to-end task completion remains domain acceptance; do not infer it from
HTTP 200. The separate worker-idle command is read-only and never recreates
or stops any service.

The current historical B1/Home worker image is not OCI-labelled; Go Ramjet
#153 supplies the digest and source revision metadata in the next normal
reviewed build. Until that prior identity exists, typed apply refuses.
No live workload recreation has been performed by this candidate.

## Safety invariants

- Check exact reviewed clean source, canonical host bind address and matching
  local Docker daemon identity/root,
  not merely the current working directory or root filesystem. Reserve 20%
  free plus 512 MiB and the verified uncompressed image allocation estimate.
- No secret values, resolved config, subprocess stderr, arbitrary command
  passthrough or shell evaluation in the Go executor. Existing vault-native
  injection uses fixed argv; only selected non-secret metadata/hash is captured.
- Acquire one host-local lock shared with the canonical Compose launcher.
  Compare pre/post container identities, images, start times, health and
  restart counts, require unchanged siblings. Do not run raw Docker or legacy
  noncooperating CI mutations concurrently.
- Pin previous exact local image, verify prior Compose hash against reviewed
  config, and write a durable owner-private recovery guard before recreation.
  Recreate only selected service (no dependencies, build, or pull). Require
  exact image/config and two stable native/public health checks.
- Failed readiness triggers checked rollback of the exact prior image.
  Preserve recovery guard until the reviewed canonical pin is restored
  (or the OneAPI exact reviewed active receipt reconciled); an
  interrupted/uncertain operation retains the guard and must be investigated.
  Never use image rollback for an incompatible schema downgrade.
- No pruning, file/volume deletion, credential rotation or backup deletion.
  A ciphertext hash by itself is never a restore receipt.

## Verification

    cd cmd/vpsctl
    VPSCTL_COMPOSE_TEST=1 go test -race ./...
    go vet ./...
    go build -trimpath .

Tests model both typed site profiles, successful activation, selected-only
arguments, invalid targets/digests/source, storage floor, baseline drift,
native/public failures, exact rollback, recovery retention, shared lock and
quiet output, strict snapshot file parsing, OCI source mismatch and read-only
runtime/sibling validation. Real Compose tests verify both profiles and reject mutable pins
and unqualified mounts; CI checks inventory and repository parity against all
canonical Compose files.
No production release is performed by the tests. Qualified live activation
requires explicit reviewed immutable pin and normal deployment authorization.


Reference: [Compose config](https://docs.docker.com/reference/cli/docker/compose/config/), [Compose up](https://docs.docker.com/reference/cli/docker/compose/up/), [Compose trust model](https://docs.docker.com/compose/trust-model/).

## Isolated Accounting restore verification

The existing Ramjet backup format is SQL compressed with gzip and encrypted
with age scrypt. On Dev only, `accounting-restore-check` verifies the exact
owner-private ciphertext SHA-256 and authenticates the complete archive before
any SQL execution; the current bounds are 128 MiB ciphertext/compressed/SQL
and age work factor 18. Feed the independently authorized archive passphrase
through stdin using the established secure workflow, never a command argument.
Without `--apply` no credential is read and no fixture is created.

The fixed pinned PostgreSQL 17 fixture has no network, host mounts or published
ports; it runs as an unprivileged UID, with read-only root, bounded tmpfs,
memory/CPU/PIDs, no capabilities, no logs and exact fixture cleanup. SQL is
restored only into that disposable database. A single digest covers public
schema column definitions/defaults, constraints, indexes, sequences, and
deterministic row contents. No row payload or per-table identifier is returned.
An optional independently obtained source fingerprint (same algorithm in a
quiescent source snapshot) must match exactly for scoped parity. A restore
without source evidence is not a source parity claim. This fingerprint does
not certify users, grants, functions/views, other schemas, key continuity, or
authenticated application acceptance. It does not establish that the source
was quiescent, that a current MinIO object exists, or authorize production
release/rollback. The regular disclosure-free backup and application-specific
acceptance remain necessary. The native test creates two independent
disposable instances, generates a real pg_dump, encrypts/decrypts its
synthetic SQL, verifies fingerprint equality, rejects changed data, and
checks cleanup. No user financial records are accessed by the test.

The data preflight currently supports B1/Dev shared PostgreSQL and Home/FS
MinIO. It does not treat an unrelated Compose project or ARTEX named volume
as a canonical target. It reports live image identity, data mount boundary,
filesystem headroom, and native readiness only. No database records or
object listings are queried; no shutdown, format conversion, backup or
restore is inferred. Database/storage apply remains gated on a separately
qualified compatible native recovery procedure.

### Canonical local configuration

After publishing and verifying a vpsctl binary, run `vpsctl version` to
confirm its exact clean build revision. Set the local root using the typed
`configure` command with the correct host, explicit checkout path, reviewed
source revision and explicit apply. The owner-private local configuration
contains only the host/root, not credentials. Operations with an explicit
`--root` still override it for isolated tests; when no root is supplied the
configured canonical checkout is used. An invalid or mismatched
configuration is rejected. The reviewed source, immutable image, expected
runtime, recovery and native acceptance fences are unchanged.

### Avoid retyping image allocation data

On the qualification host, export the already-local exact immutable
candidate using the typed `image-evidence` command (redirect into an
owner-private 0600 JSON file). Transfer that reviewed evidence to the target
host and pass `--image-evidence FILE` instead of manually entering
`--image-budget-bytes` when planning or staging. The immutable candidate may
be omitted from the command and is derived from the matched receipt. The
service/target, platform and source revision must match; an explicitly
provided different image or source fails. Evidence is a reviewed measurement
of cumulative local image size, not cryptographic proof of physical storage
allocation overhead; the host disk reserve and post-stage checks remain.
Registry compressed layer descriptor sizes are not used as unpacked size
proof. The command does not pull anything, make a release decision, or
automatically reclaim disk.
