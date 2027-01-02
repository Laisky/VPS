package ops

// releaseContract records explicit evidence requirements. It is deliberately
// not an executable string, caller-extensible command or generic fallback.
func releaseContract(t Target) (string, []string) {
	if _, ok := staticProfile(t); ok {
		return "native stateless site", []string{"reviewed canonical digest pin", "exact previous image and Compose hash", "native and public content", "durable rollback pin", "sibling parity"}
	}
	switch t.Profile {
	case "database-migrating":
		return "schema-aware application", []string{"encrypted restore-tested backup", "schema migration/reverse compatibility", "application and identity/SSO acceptance", "exact rollback or forward recovery"}
	case "worker-workflow":
		if isGoRamjet(t) {
			return "Go Ramjet guarded worker release", []string{"exact reviewed prior/candidate OCI and task/queue compatibility", "isolated network-none config check", "five idle samples and final process/connection check", "direct version and stabilization", "exact rollback and unchanged siblings", "domain-specific actual task acceptance"}
		}
		return "worker release", []string{"idle/in-flight task guard", "backward-compatible queue and persistence", "telemetry authentication", "actual work completion", "sibling parity and rollback"}
	case "tenant-workflow":
		return "tenant storage release", []string{"tenant directory and permissions", "idle jobs", "storage and existing user data", "actual authenticated tenant smoke", "exact rollback"}
	case "database", "storage":
		return "stateful infrastructure", []string{"verified data scope", "isolated encrypted restore test", "version/data compatibility", "native database or storage acceptance", "explicit recovery contract"}
	case "application-workflow":
		switch t.Service {
		case "oneapi":
			return "OneAPI compatible native vault release", []string{"reviewed CI digest and OCI source revision", "Compose compatibility and approved overlays", "same resolved OTLP identity and probe", "native/public readiness", "exact previous image and config", "reviewed backward-compatible schema/data contract", "sibling parity"}
		case "graphql":
			return "GraphQL native MCP guarded release", []string{"reviewed prior/candidate OCI source and schema compatibility", "private telemetry endpoint and readonly token mount", "direct native MCP discovery/tools", "exact rollback and sibling parity"}
		default:
			return "application-specific release", []string{"reviewed native configuration", "application-specific readiness", "runtime identity and data compatibility", "exact rollback and sibling parity"}
		}
	default:
		return "infrastructure-specific release", []string{"protocol-specific preflight and readiness", "configuration compatibility", "network/storage boundary unchanged", "exact rollback and sibling parity"}
	}
}
