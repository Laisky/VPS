# Observation host-local operational code

These existing helpers are now owned by VPS rather than the credentials/configs
repository. The move intentionally leaves their Python behavior unchanged:

- health_check.py: bounded B1 health/freshness checks and private health snapshot.
- renew_tls.py: host-local TLS validation, scheduled renewal and recovery, using
  the existing mounted CA, local certificate/key, journal and exact service
  identity.
- start_observation.py: the preserved boot helper, currently disabled on B1.

For the B1 crontab, replace only the old script path prefix
/opt/configs/observability/ with
/home/laisky/repo/VPS/scripts/observability/ for the two existing health_check.py
and renew_tls.py invocations. Do not change schedules, flags, output redirection,
user, state locks, or other jobs. Do not run an immediate renewal merely to
verify code relocation. The non-mutating renewal invocation omits --renew;
health_check.py without --persist measures health without changing the snapshot.

The B1 unit template is b1-observability-start.service. It differs from the
installed original only by ExecStart's script path. Relocation is not a request
to enable, start or restart the unit; keep its existing disabled/inactive state.
Use a systemd daemon-reload only after replacing the unit file atomically.

The current legacy collector's credential/CA paths remain unchanged in this
code-only migration. They are shared by live B1 One API, GraphQL, Go Ramjet and
the legacy edge collector. Moving them requires coordinated native bind and
renewal changes so an active container cannot silently remain pinned to an old
directory inode. Never put credentials, generated certificates/keys, private
state snapshots, token values or application logs in this source directory.

The existing renewal and health behavior tests are copied into the VPS test
suite, along with synthetic boot-helper tests. No test sends real requests,
renews certificates, starts production services, or writes to real state.
