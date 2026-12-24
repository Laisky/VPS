# Final-wave public layout cutover

The structural layout can advance without touching live whole-directory
bind-mounted paths. The complete current host Compose definitions (eight
hosts) and observability overlay source inventory identify two repository-
relative whole-directory mounts: B1 Nginx `./nginx/b1:/etc/nginx/conf.d`
and FS Nginx `./nginx/fs:/etc/nginx/conf.d`. Both are already migrated
off private configuration. Other bind directories are host data, materialized
credentials or application repositories outside this VPS tracked tree and
are not relocated by this PR. A fresh runtime inventory on each host is
required before applying a future directory migration.

Do not replace either directory with a symlink in a source-only
fast-forward: Docker may retain the old directory inode while Git removes
its children. The running server might be unable to reload. Prefer the
following two-stage cutover, separately for B1 and FS:

1. Stage a checked-in canonical byte-identical copy
   `configs/<host>/nginx/`, leaving the old real directory and all
   original children intact. Prove exact relative file set, bytes and
   permissions with no secret content copied. Compare old and proposed
   protected Compose models, with only the selected Nginx bind source
   changing, and native offline Nginx parse/traffic regressions on the
   exact current immutable image. No live checkout change before
   verification and release authorization.
2. Fast-forward a clean host checkout while the live old directory still
   exists. Use the canonical candidate bind and current immutable image
   in a single bounded target-only recreate (no deps, no pull); preserve
   all materialized TLS/auth and durable static assets. Verify public and
   native routes, TLS and authorization, all siblings unchanged, and
   inspect the actual bind source/healthy state. On failure restore the
   exact old selected model, original real directory, unchanged image,
   and verify service recovery first.
3. Only after every affected host runs the canonical bind and a fresh
   inventory proves no consumer of the old directory inode, remove the
   temporary redundant tree and place a **relative directory symlink**
   at the legacy path. Verify the alias has byte content equality on a
   fresh isolated native bind. Rollback source and historical caller
   compatibility remain available through the alias.

Do not silently switch a live bind, copy private credentials into Git, or
remove old source while a consumer still uses its inode. The separate
observability #56 and pending Glider #47 service migrations need their
own code and acceptance before final source relocation; this PR preserves
their paths and does not assume unresolved upstream functionality is fixed.
After #56 and #47 reconcile their source paths with the canonical structure,
revalidate all host models and native materialization before release.
