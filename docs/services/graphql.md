# B1 GraphQL environment-only cutover

Do not merge or deploy this change until the B1 GraphQL image is verified to
contain the environment configuration support from GraphQL PR #119 and has
passed the application startup checks. This change does not deploy itself.
The current B1 checkout retains the original YAML and Arweave mounts until
a coordinated cutover. Home has no active GraphQL service.

Run the B1 vault-backed launcher with the B1 read-only service account. Never
print a rendered configuration or container environment: both contain
credentials. Confirm the vault resolves all required inputs, the installed
image supports the new config mode, and the private telemetry token remains
mounted. Stop on any mismatch. Recreate only GraphQL with its dependencies
left running. Verify health, MCP discovery and authenticated FileIO, ordinary
GraphQL service, and private telemetry. Keep the old image digest, prior
Compose configuration and original mounts for rollback; a failed cutover
restores those exact resources and recreates GraphQL only.

The checked-in application envfile contains only non-secret runtime choices
and required placeholders. Existing provider/credential fields are reused;
GraphQL-specific protected leaf settings are stored separately in the vault.
No private checkout is needed by the new service. The independent private
observability token continues to use its existing host-mounted file.


## Scoped operational alert journal

After GraphQL PR #126 is released, this optional B1-only configuration
activates the 24-hour PostgreSQL journal for the one explicitly selected
alert subscription and existing authorized MCP reader key. The immutable
alert ID, current owner UID and key digest are resolved from dedicated
fields in the existing GraphQL vault item; no raw API key or Telegram bot
credential is duplicated. The source contains only unresolved references.
The normal launcher keeps all three values required together. Do not deploy
this config before the GraphQL image supports the scoped read endpoint.

Validate the selected existing membership and verified MCP key, direct and
public authenticated read endpoint, negative unauthenticated/wrong-scope
requests, safe response projection, and GraphQL service health. Recreate
only GraphQL, retain the previous image and configuration for rollback.
This journal records accepted ingress, not provider delivery receipts;
coverage is best-effort with explicit gaps and no retroactive history.
