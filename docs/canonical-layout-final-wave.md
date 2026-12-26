# Final-wave public layout cutover

This PR stages the canonical Nginx copies and switches the two Compose
bind source paths, retaining the original live directories. The complete current host Compose definitions (eight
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

1. This PR stages a checked-in canonical byte-identical copy
   `configs/<host>/nginx/`, leaving the old real directory and all
   original children intact. Prove exact relative file set, bytes and
   permissions with no secret content copied. Compare old and proposed
   protected Compose models, with only the selected Nginx bind source
   changing, and native offline Nginx parse/traffic regressions on the
   exact current immutable image. No live checkout change before
   verification and release authorization. The full immutable selected model and
   native fixture proof are requalified immediately before deployment.
2. Fast-forward a clean host checkout while the live old directory still
   exists. Run the read-only guard in legacy phase with the exact full
   currently running Nginx image ID and container ID:
   `scripts/nginx-layout-preflight.py <host> <checkout> <image-id> legacy --expected-container <container-id>`.
   Any unexpected file, symlink, mode, running image, duplicate service,
   restart or failed native parser blocks deployment. Prepare a private
   image-only override using the exact immutable current image digest
   (verify its resolved local ID), and a rollback override that restores
   the old `/etc/nginx/conf.d` bind source in addition to the same image.
   Compare complete old/new protected models before invoking the
   credential-aware wrapper with the override and target service only.
   Use the canonical candidate bind and current immutable image
   in a single bounded target-only recreate (no deps, no pull); preserve
   all materialized TLS/auth and durable static assets. Verify public and
   native routes, TLS and authorization, all siblings unchanged, and
   inspect the actual bind source/healthy state. Rerun the same guard
   in canonical phase with the new full container ID. Verify sibling IDs,
   image IDs, starts and restart counts against the captured baseline. On failure restore the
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


Offline sh: historical nonsecret Glider source is included; original
listener/auth and port unchanged. Do not activate the offline service.
Retain deployed legacy path until actual source/image/listener qualified
after host return or retirement. #56 live role-specific worktrees and
original observability source paths remain valid.


Final cleanup stage is source-only after both actual canonical runtime
binds were accepted. Before deploying cleanup, independently inventory
all running and stopped container mount sources with no old consumers;
copy each actual old directory to an owner-only independent rollback
directory outside the checkout, preserving file bytes, mode and metadata.
Compare the rollback copy digest/mode inventory to canonical, retain it
through acceptance, and do not recreate any service for this source-only
fast-forward. The legacy compatibility path becomes a relative symlink
to the canonical directory. Verify canonical mounted inode/content,
all container identities and native/public routes remain unchanged.
If source convergence fails, restore the prior Git source and the
independent rollback copy without touching running service mounts.

## Final hierarchy completion after #57

The owner explicitly requires no final legacy aliases. The migration is two
ordered releases, not a permanent compatibility layer.

1. Deploy the canonical launcher/manifests and the canonical application bind
   models, keeping old source names temporarily only while consumers still
   require them. Migrate all external release workflow callers first
   (One API, Go/Python Ramjet, Wiki, BroadcastChannel, GraphQL and dormant
   ARTEX guidance), independently tested against the existing and resulting
   layouts. Never change the Compose project directory or name.
2. B1: phase-specific same-image target-only recreations for HAProxy, PCCS,
   Redis, then edge role canonical source. Before each, verify the complete
   protected model differs only in approved bind sources, exact bytes/native
   parse, connected/in-flight work counts, durable state and old immutable
   image. Capture identity and health of all siblings. Redis blocked clients
   are normal, but use bounded graceful data persistence checks and preserve
   AOF/RDB. Recover previous exact service first on any regression.
3. Home: stage the exact public legacy collector, gateway, metrics scraper
   and Grafana provisioning/dashboard tree; keep role state and credentials
   unchanged. Deploy only the selected native image unchanged, verify
   five scrape targets, native Grafana database health, gateway authorization,
   WAL pending zero and telemetry flow. Keep existing #56 release worktrees
   and installed ingress unit and recovery copies until independent acceptance.
4. Only when fresh actual Docker mount inventories (running and exited) and
   external workflow evidence confirm no use of any legacy path, remove
   symlinks and redundant top-level directories. Retain root-only independent
   rollback copies outside deployed source. Final state is configs, compose,
   docker, scripts, tests, docs and repository metadata only. No service
   recreate for this final source-only cleanup.


## Final closure gate

At final acceptance the tracked source has no legacy directory or file symlinks.
Old locations discussed above are historical rollback references only, not
commands to use now. All seven external caller changes and selected B1/Home
canonical binds/edge role must be verified live before this final cleanup
is merged. Preserve the old role worktrees and independent root-only recovery
copies; do not start stopped legacy services. The final protected models and
native build context are required to be byte-equivalent to the additive stage.
