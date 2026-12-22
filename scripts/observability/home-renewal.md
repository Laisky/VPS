# Home production gateway certificate renewal

The active gateway is now Docker project vps, service
observability-gateway. The prior 03:27 daily renewal job targeted
observability-qualification/gateway, which is no longer the running
production instance. Its boot helper remains disabled; this change
does not enable it or recreate any qualification service.

The explicit `renew_tls.py --role gateway --project vps` read-only
check verifies the uniquely running gateway, current mounted trust,
key/SAN/served leaf and empty authenticated OTLP request (401 without,
200 with token). With `--renew`, existing 30-day threshold, fixed
Tailscale authority, private journal and atomic file install are retained.
Production is scoped to the unique verified UID 1000 gateway with old
readonly secrets directory. The current Tailscale host must explicitly
advertise the certificate domain; absent authorization is reported
without issuance or writes. The existing network namespace and host
ports must both have no established clients, with repeated samples
before obtaining/installing a replacement. Busy service is deferred.
No arbitrary project names, paths or roles are accepted.

After candidate installation, verify same service identity and
certificate/auth readiness. If failure after mutation, restore the
retained old still-valid verified pair and same service; keep journal
and both generations for attended recovery if restoration cannot be
verified. No daemon-wide restart, pull, or recreation. If Tailscale
authorization is missing, repair only after explicit owner decision;
do not bypass or enable network-wide settings from this script.

The existing gateway has no native TLS reload interval; the actual
pinned collector image fixture proves same-CA old/new/rollback identity
and auth 401/200 through scoped restarts with synthetic keys. Later
durable TLS state migration can separately enable/qualify native reload.
