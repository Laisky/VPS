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
