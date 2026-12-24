# B1 static web assets: durable host data

The live Nginx web tree is currently /opt/configs/nginx/www. This is
runtime asset data, not credentials, and must not be committed to VPS or
imported into 1Password. The only Compose change is the readonly host
source to /var/lib/nginx/www; all existing in-container root/alias paths,
route definitions, image and service settings remain unchanged. The bind
fails closed if the destination is missing.

Live inventory: 19 tracked files, 23,559,340 bytes, no symlinks or
dirty/untracked entries; owner/group 1000, directory modes 0775 and file
modes 0664. Legacy generated JS, maps and assets remain byte-identical.
The current app /web/ alias points to absent app_index/html; it returns
404 now and must remain absent unless separately populated. Do not invent
a placeholder or change routing.

No asset writer was found in B1 user cron, static web container consumers,
or tracked go-ramjet/ramjet/blog-graphql deployment references. The Nginx
mount is read-only. Recheck this immediately before migration; pause any
actual writer/sync job if discovered. Any future asset publication must
target the durable directory instead of the private checkout, with the
same existing ownership and permissions. Do not add a recurring sync back
to the old repository or publish compiled artifacts to Git.

## Preparation and selected-service rollout

Do not merge/deploy this draft before the current guarded B1 Nginx
static credential rollout is accepted. Coordinate with the separate SWAG
state migration (PR #37) and requalify exact selected models after either
merges first; do not run overlapping Nginx cutovers.

1. Verify original tree is the actual consumer mount and destination
   /var/lib/nginx/www does not exist. Confirm no writer/asset publication
   in progress and source metadata/content stable. Prepare a fresh
   owner-only staging directory on the same filesystem as /var/lib/nginx,
   with appropriate permissions to preserve existing owner/group.
2. As the authorized local operator, preserve all bytes, modes, mtime,
   ACLs, xattrs, hardlinks and numeric ownership with
   `rsync -aHAX --numeric-ids SOURCE/ STAGING/`. Validate exact content
   and metadata, absence of additional files, and source unchanged using
   **dry-run only**:
   `rsync -aHAXnci --numeric-ids --delete SOURCE/ STAGING/`.
   A nonzero exit or nonempty itemized difference is a stop condition.
   Never run a deleting or overriding rsync. Only rename the verified
   fresh staging directory to the absent destination; retain original
   source unchanged for rollback.
3. Validate complete Compose and exact selected Nginx model. Native
   `nginx -t` must pass with the new asset mount. Take CA-verified local
   status/representative route baselines and sibling IDs before rollout.
   Check for sustained zero active client connections on 80/443, then
   recreate only Nginx (`--no-deps --pull never`) with exact current
   image; no unrelated upgrade/restart. Verify selected image and mounts,
   unchanged sibling IDs, identical route behavior and file bytes.
4. On any failure, restore the old selected Compose mount source, exact
   original image and original readonly source; verify prior TLS/HTTP
   baseline. Keep candidate data for investigation and the original
   assets unchanged. No private repository deletion.

The opt-in test_static_assets.py uses an isolated internal Docker network,
no published ports or upstreams. It compares all actual source/copy bytes
and numeric ownership, mode, mtime, checksum dry run; separately exposes
assets through a fixture-only route to verify Nginx reads them exactly
without adding any production route. The existing /web/ alias is tested
for status parity. Default synthetic or authorized readonly source can
be selected; real bytes remain on the host, no generated assets in Git.
