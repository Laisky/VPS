"""Fixed observation network targets and role/project validation.

Extracted unchanged from retired internal TLS renewal helper.
"""

ROLES = {
    "edge": ("b1", "b1.snake-carp.ts.net", "edge", 14319),
    "gateway": ("home2", "home2.snake-carp.ts.net", "home", 14318),
}


PROJECTS = ("observability", "observability-qualification", "vps")


def validate_project(project):
    """Keep restart selection inside the explicitly supported deployment names."""
    if project not in PROJECTS:
        raise ValueError("Unsupported observation project")
    return project


def project_service(role, project):
    """Only the actual Home production gateway may use the VPS project."""
    validate_project(project)
    if role not in ROLES or (project == "vps" and role != "gateway"):
        raise ValueError("Unsupported observation role/project")
    return "observability-gateway" if project == "vps" else role


def served_address(role, project="observability"):
    """Connect to the explicit host Tailscale publication, retaining DNS SNI."""
    project_service(role, project)
    return {"edge": "100.122.41.16", "gateway": "100.69.166.78"}[role]
