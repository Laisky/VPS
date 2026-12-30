# Authenticated MeTube: staged release only

This is an opt-in deployment template, not an activated rollout. The currently
qualified fork source is Laisky/metube#1, 965fb5f53880304c4f20fe4e3af4a78e0af24797.
Hosted run 52804205736 passed quality and image tests. Publication has not yet
occurred; the exact manifest digest and independent issuer public pins are
deliberately absent. Do not change the default Home compose until these exist.

## Gates and sequence

1. Qualify the existing OneAPI authentication contract and publish GraphQL
   SSO provider changes first (no OneAPI changes are required), including the registered metube client, exact callback
   https://yt.laisky.com/auth/sso/callback and API-key opt-in. Verify ordinary
   and independently signed scoped public keys using the trusted issuer.
   Only genuine provider private secrets belong in 1Password; MeTube consumes
   two public PEM pins, not raw API credentials or signing keys. The independent
   scoped Ed25519 signer is supplied by the existing GraphQL 1Password item
   through the standard environment-only B1 launcher.
2. Publish the reviewed fork via its release workflow, verify GHCR provenance,
   manifest digest and the Home architecture, and record the real
   version@sha256 reference in release.env. Do not substitute latest. Place
   verified public PEMs in configs/home/metube under the two named filenames.
3. Prepare dedicated storage on Home, while the current service still runs.
   The new storage must not contain, bind or modify existing
   /var/lib/ytdownload. Never derive legacy ownership from current login.
4. Install the yt-only ingress cache and log policy; disable or purge any
   old public CDN cache before exposing authenticated content. Gate external
   access behind maintenance until the target is healthy. Verify sibling
   virtual hosts and containers are unchanged. Use the same Tailnet endpoint.
5. Render Compose with the overlay and explicit release.env, and inspect only
   the metube service model. Confirm the legacy mount is absent and all
   required mounts exist. Compose >=2.24.4 is needed for !override (Home
   observed v5.8.1). Use the canonical VPS launcher and target only metube,
   without dependencies. Do not run an unscoped Home up.
6. Before permitting traffic, verify real username and API-key sign-in,
   same-user key switching, account isolation, download lifecycle using
   synthetic media, no balance change, correct no-store on private responses,
   static caching, restart persistence and storage failure behavior. Validate
   all storage mount and capacity checks. Then remove maintenance and verify
   public route and sibling availability.

## Dedicated storage provision (not executed)

Home's observed root filesystem is ext4 without project quotas, with
33,436,278,784 bytes available. The initial 16 account slots use 16 distinct
preallocated 290 MiB backing files, plus a 520 MiB metadata backing file.
The total raw allocation is 5,160 MiB (about 5.41 GB). Reserve at least the
greater of 20 GiB or 20% total filesystem capacity after allocation; measure
actual free space again before provisioning. Reject sparse backing files:
a full preallocated 290 MiB fixture consumed 304,091,136 allocated bytes
for 304,087,040 logical bytes, whereas a sparse 256 MiB fixture consumed
only 17,031,168 bytes and risked host ENOSPC.

Use a dedicated host directory /var/lib/metube-tenant-volumes for backing
files and /var/lib/metube-tenants as the metadata mountpoint. All 16 nested
slots /var/lib/metube-tenants/slots/0 through /15 must be distinct mounted
filesystems. Use preallocated files, ext4 with zero reserved blocks and
nodiscard, and persistent ordered mounts (parent first, nested slots
afterward), with nodev,nosuid,noexec and no discard. An unavailable optional
service must not prevent the host booting; missing mounts must prevent
MeTube starting. Use ownership 1000:1000 for dedicated writable mount
roots, never recursively modify the legacy directory. Do not create or
format over an existing path. Verify backing identity, mount ordering and
allocation with host storage tools, including after reboot. The container
does not provision mounts and needs no privileged mode or host socket.

Each slot must report statvfs total data bytes <= 268,435,456, and metadata
root <= 16*32 MiB + 8 MiB. A measured 290 MiB raw ext4 fixture had
267,939,840 usable data bytes; exact actual mounted capacity, not raw image
size, is the acceptance criterion. The source checks mounted distinct
devices, ownership index consistency and an exclusive registry lock.
Two concurrent writers in the qualified image reached ENOSPC at exactly
the 256 MiB cap in the native quota fixture. Metadata also has a hard
global bounded filesystem, distinct from media quota.

The 16 accounts are durable registered storage owners, not 16 processes.
Two active downloads globally, 1 GiB RAM, two CPU, 256 PIDs. On capacity
exhaustion return a service-unavailable response, not a new unbounded
filesystem. Owner IDs survive restart. No automatic reassignment: extend
capacity under a reviewed migration, or perform an explicit offline
recovery only after proving no remaining media, queued/active job,
subscription or account state can cross ownership. The seven-day expiry
is independent of session or container restart.

## Recovery

If new application or auth is unavailable, maintain a closed public route
while restoring a known-good authenticated release on the same volumes.
Do not restore anonymous public access or mount the legacy directory.
Keep the previous image reference, ingress configuration and legacy data
unmodified and separately recoverable. Any future legacy assignment
requires explicit ownership verification. Never delete historical media
as part of this release. Verify normal sibling routes before continuing.
