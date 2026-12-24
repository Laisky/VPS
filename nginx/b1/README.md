# B1 HTTPS routing and native credentials

This migration uses all 29 actual active B1 Nginx routing files (not stale
private checkout versions), preserving every executable line; full-line
comments are omitted. The broad private directory mount is replaced by the
public routing directory and seven exact vault-backed native files.
Cloudflare cert/key pairs reuse the same canonical TLS items as FS; password
hash files reuse existing account items. File values are never committed.
Nginx master needs the private key, and its worker needs read access to
password hashes. Hash files are therefore readable within the Nginx
container only; parent host directories are owner-only 0700 and bind
mounts are read-only. Private key files are 0600.

On B1, pre-provision /var/lib/vps with root-owned permissions and create
/var/lib/vps/credentials with the B1 service-account user's ownership,
mode 0700 (do not modify ownership of any existing tree recursively).
Then, as the existing readonly 1Password service-account user:

    ./scripts/vps-compose b1 prepare-files
    ./scripts/vps-compose b1 config --quiet nginx

Prepare is explicit, fails on drift, and leaves matching files unchanged.
TLS/htpasswd rotation is a deliberate separate action, not silent overwrite.
The static web tree moves as durable host data; see static-assets.md for
preparation and rollback. SWAG certificate lifecycle state moves through
a separately coordinated, single-writer migration; see swag/b1/README.md.
Generated assets remain outside Git and 1Password. No old files are removed.

Native parser and behavioral acceptance against the actual live and
candidate Nginx images must pass before a selected-service cutover; no
broad Compose update or interruption of active connections.
