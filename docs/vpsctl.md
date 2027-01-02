# VPS operations CLI (vpsctl)

Use one typed Go command for production operations instead of composing remote
shell strings. The dependency-free Go module is scoped to cmd/vpsctl. Build on
a Linux operational host from the reviewed VPS checkout:

    cd cmd/vpsctl
    go build -trimpath -o vpsctl .

All output is machine-readable JSON. Unknown host/service, image repository,
invalid SHA-256, unqualified release profiles and extra flags fail closed.
Use the full reviewed VPS Git revision, immutable registry digest and actual
running image **config ID**. Do not confuse those identities.

| Operation | Interface | Scope |
|---|---|---|
| Inventory | vpsctl list --host b1 | Every canonical service, including dormant profiles |
| Syntax | vpsctl validate --host b1 | Unresolved Compose syntax only |
| Vault preflight | vpsctl validate --host b1 --vault | Existing host manifest; quiet output |
| Current state | vpsctl status --host b1 --service wiki | Selected container identity, image and health fields |
| Health | vpsctl health --host b1 [--service wiki] | Observed runtime readiness and explicitly configured application probes; dormant states separately labeled |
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

The registry reports the existing service-specific workflow and required
gates; generic apply refuses other profiles. Migrate the existing contracts
into typed adapters, rather than replace them with a general Compose up:

| Profile | Required native contract before apply |
|---|---|
| One API | Reviewed CI digest/OCI revision, compatibility and both overlays; same resolved OTLP configuration and authentication probe, exact health and rollback |
| GraphQL | Auth/compatibility, OTLP, API and dependent service smoke, rollback |
| Go/Python Ramjet | Idle/in-flight/queue compatibility, telemetry and actual task acceptance |
| MeTube | Tenant paths, permission and storage isolation, idle work and authenticated smoke |
| Accounting | Encrypted, separately restore-tested scope, migration and recovery compatibility, SSO and data parity |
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
native and public readiness; MeTube checks its existing native sign-in
health endpoint; a profile without an application probe reports that fact.
This is shared runtime evidence, not proof of domain-specific release
acceptance such as tenant isolation, task completion, telemetry admission,
backup restore or database compatibility.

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
  Preserve recovery guard until the reviewed canonical pin is restored; an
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
