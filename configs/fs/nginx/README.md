# FS Nginx configuration and TLS material

The two public routing configs are based on the actual live FS files, not
the stale private checkout versions; nonfunctional high-entropy comments
were omitted. All listener, proxy, root/cache paths and certificate paths
within the container are preserved. Only the broad private checkout binds
are replaced by the public routing directory and two explicit readonly
certificate/key binds. Data and logs remain unchanged.

Prepare host-native certificate files only once on FS (root service account):

```sh
./scripts/vps-compose fs prepare-files
./scripts/vps-compose fs config --quiet nginx
```

The explicit prepare-files command reads the approved configs-vault refs from
`compose-files/fs.json` and writes exact bytes to owner-only durable host
`/var/lib/vps/credentials` (private key 0600, public certificate 0644).
Files are intentionally durable so Docker can restart native file consumers
after a reboot without requiring a vault session in Docker itself. They are
not Git files or container writable-layer copies. Existing exact files are
left unchanged; drift, symlinks and incorrect permissions fail closed.
No preparation occurs during config, ps, or ordinary up. Use it only for
native file consumers, not environment-capable applications.

Certificate rotation is a separate explicit operation: verify new vault
certificate/key pair, stage exact owner-only files, atomically replace during
a coordinated service reload/recreate, check native parser and live TLS.
Never silently overwrite a different file on ordinary prepare. Preserve old
certificate material/old private configuration until all consumers migrate.

Run native `nginx -t` against the exact existing and intended images with
candidate mounts before the selected-service cutover. The desired image
pin is unchanged by this PR. If the live image differs, qualify any unrelated
version upgrade separately; do not force a broad host update.
