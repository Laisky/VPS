# Historical host definitions

The operational deployment inventory is B1, Home, FS, and dev. These four
plain-text historical Compose snapshots are retained solely for recovery context
and regression fixtures, not as runnable manifests. Existing private config
references in these snapshots describe the old environment and are not current
dependencies. The original versions are recoverable from Git history.

- **sh:** owner-confirmed retired on 2026-12-25.
- **HK:** reachable but idle; inspection found no containers, volumes, deployed
  source, or private-config mount. Not assumed permanently retired.
- **RackNerd:** documented historical; not observed on the current tailnet.
- **Vultr:** not observed on the current tailnet; retirement unconfirmed.

If a historical host is needed again, qualify its actual role and create a new
host-specific canonical configuration with appropriate 1Password references
before deployment. Do not run an archived definition. No historical secret,
data, host, or private recovery checkout is deleted by this source cleanup.
