# Authenticated MeTube: private hash-sharded directories

Canonical Home now runs the authenticated immutable fork; the original /var/lib/ytdownload remains untouched. No fixed registered tenant count, preallocated images, loop mounts, privileged helper, or extra system service.

## Goals and constraints

One private directory at /var/lib/metube-tenants (UID/GID 1000, mode 0700). Each tenant's SHA-256 namespace is sharded as first two hex characters / next two / full digest. API-key credentials use the verified issuer's individual key ID and UID rather than the raw secret; a username session uses a separate account namespace. Different keys belonging to the same SSO user have separate histories, files and cookies. No raw API key reaches MeTube. New registrations allocate only ordinary folders, not fixed storage slots. Completed media is public-by-SHA-256 at /download/ab/cd/<digest>, with one immutable physical blob and a hardlink reference per tenant; use non-sensitive media only. The origin cache contract permits successful digest responses for 3600 seconds; cache may outlive origin GC briefly. Queue fields remain private. Application-level quota is 256 MiB logical bytes including temporary and state files, with one active writer per tenant, periodic in-flight checks and final rejection/cleanup if over quota. This is not a kernel hard quota: in-flight output can briefly overshoot between checks. Global admission and active download checks enforce host disk headroom of max(20 GiB, 20% capacity); worker resources are separately bounded. Seven-day retention and exactly $0 download pricing are unchanged.

## Release gates and sequence

1. GraphQL #130 is released using the existing OneAPI authority. Verify exact callback and independently trusted issuer public PEM pins; ordinary SSO and MCP must remain healthy.
2. Qualify and publish the reviewed fork through its explicit release workflow. Verify exact image source SHA, version@sha256 manifest, and Home architecture. Set only the candidate immutable image in release.env for an explicit candidate override.
3. Create the private directory /var/lib/metube-tenants if absent, owned by UID/GID 1000 mode 0700. Do not reuse /var/lib/ytdownload, alter filesystem mount options, or preallocate any space. Run scripts/metube-storage-preflight.py --release-env configs/home/metube/release.env. Verify permissions, disk safety floor, immutable image and distinct public pins.
4. Qualify an isolated candidate with the reviewed image, standard Home overlay user/capability/CPU/memory/PID limits, exclusive runtime lock and no legacy mount. Use synthetic keys and media to test independent namespace, restart persistence, usage and over-limit cleanup; no real user records exposed.
5. Install yt-only ingress policy; preserve public immutable media/assets caching, while authenticated metadata remains no-store. No historical cache purge. Gate public access during target replacement; syntax test and same-container Nginx reload. Recreate only metube via canonical launcher; no dependencies or unscoped up. Verify actual login, named-key switching, isolated queues/metadata/cookies, shared immutable media by digest, retention, usage, $0 billing, no-store responses and sibling container parity.
6. After exact published digest and verified activation, persist the reviewed image pin and deployment as canonical Home configuration, preventing a routine update from reverting to anonymous upstream.

## Recovery

Retain previous image and old shared media separately. If the new app or auth fails after private tenant use, keep a closed public route while restoring the last known-good authenticated image with the same private root. Never expose private directories in anonymous legacy mode or migrate old public files to arbitrary users. Do not bypass failed preflight. The legacy upstream image and directory are retained separately; ordinary canonical Home deployment must never restore anonymous legacy mode.
