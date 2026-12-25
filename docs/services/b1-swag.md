# B1 SWAG durable lifecycle storage

SWAG retains its existing whole native /config tree, including generated
ACME account state, certificate generations, relative links, renewal hooks,
DNS credentials, and permissions. Move it from the private Git checkout to
/var/lib/swag/b1; do not put generated state or private keys into Git.
The existing active Cloudflare DNS token was verified against its
canonical configs-vault field. At cutover verify the live native DNS file
against the vault again without printing it. Future credential rotation
must explicitly update the native provider file from the vault; never
silently replace active ACME state with imported historical artifacts.

All four certificate consumers use the same lineage, with two read-only
directory mounts (live/laisky.com and archive/laisky.com), not individual
certificate file binds or the entire account tree. In-container certificate
paths remain unchanged. Relative certbot links continue to resolve after
renewal; Nginx must reload after renewal just as it must for any certificate
change. The other service processes may need a normal reload/restart as
appropriate; file visibility itself is not a claim that every process
automatically reloads its TLS credentials. No new periodic restart mechanism.

## Coordinated maintenance, only after the previous Nginx migration is accepted

This is a five-service maintenance operation, not a routine Compose up.
Check traffic and protocol health on Nginx, Derper, Trojan-Go and Hysteria,
including UDP sessions where applicable; postpone when active clients exist.
Do not change auth settings, endpoints, images, or unrelated service state.
Inspect exact running images and keep local verified rollback tags; use a
temporary exact-image override if a desired tag differs from the running
image. Use no pulls. Capture current container IDs, mount models, TLS
identities and representative business health checks, and keep a separate
owner-only copy of the original selected Compose service definitions.

1. Ensure the destination does not exist, no overlapping deployment is
   underway, source is the actual live SWAG mount, and source is not being
   modified by Git/other jobs. Stop SWAG during the coordinated window to
   quiesce the certificate writer; stop affected consumers only when idle.
2. As root on B1, create /var/lib/swag mode 0700 and a new staging directory
   on the same filesystem. Copy the original state with
   `rsync -aHAX --numeric-ids SOURCE/ STAGING/`. Validate exact checksum,
   metadata and absence of extra entries using a **dry run only**:
   `rsync -aHAXnci --numeric-ids --delete SOURCE/ STAGING/`.
   A nonempty itemized diff or nonzero exit is a stop condition. No actual
   delete flag or copy into an existing destination. Check both current
   certificate/key pairs and relative link resolution; preserve all
   historical generations and original source. Atomically rename the fresh
   validated staging directory to /var/lib/swag/b1 only if absent.
3. Validate the full Compose and selected service models. Start the same
   exact SWAG image against durable state and confirm no accidental account
   recreation, expected active certificate lineage, successful parser and
   renewal prerequisites. Start the four selected consumers using their
   exact running images, no dependencies or unrelated services. Verify
   native certificate/key readability, verified TLS names and business
   behavior, source state untouched and other container IDs unchanged.
   Do not remove the original private source.
4. If cutover fails, stop the affected new instances, restore original
   service definitions and exact images against retained original state;
   verify original TLS and business health. Preserve failed candidate state
   for investigation but do not permit two SWAG writers on the same domain.
   Keep any new generation issued during the attempted cutover and
   reconcile it explicitly; do not overwrite the original tree.

The synthetic test_state_lifecycle.py proves exact copy including hard
links, metadata and relative symlinks, two generated local certificate
generations, narrow directory-reader visibility, native Nginx TLS reload
and rollback to retained original state. This does not call production
DNS or ACME, or claim that an actual future renewal already succeeded.
The three exact running Derper/Trojan-Go/Hysteria images independently
read both synthetic generations through the narrowed directory mounts.
Production renewal and actual consumer acceptance remain cutover gates.
