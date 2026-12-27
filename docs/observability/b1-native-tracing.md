# B1 native request tracing

GraphQL and Go Ramjet opt into native tracing through the same authenticated
private OTLP HTTP transport already used for their logs. No additional
credential, receiver port, network or external endpoint is required.

The setting is intentionally interpreted only by the qualified application
versions. Old versions retain their ordinary behavior; the config-only change
can be merged and checked out before the application releases, without
recreating either service. The next normal selected-service release applies
the flag as part of its existing recreation, avoiding a separate restart.

After each actual release, verify its immutable image and ordinary service
health, bounded trace labels and native trace/log correlation using harmless
requests. Use aggregated private receiver queries and do not retain request
payloads or sensitive labels. Preserve the prior image and source for rollback.
Home producers have a separate protected routing requirement and are not
enabled by this change.
