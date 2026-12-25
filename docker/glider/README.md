# Glider container

Build the container from the VPS repo. The default Glider module version
(v0.16.3) matches the version currently deployed on B1. Dependency upgrades
are separate from this authentication/configuration migration. The runtime
base uses supported Debian 13 because the old Bullseye security package
URLs returned 404 during a clean rebuild.

```sh
docker build -f docker/glider/Dockerfile -t ppcelery/glider:env-config .
```

Existing bind-mounted config and command-line flags continue unchanged.
The optional `GLIDER_CONFIG` environment variable is a complete UTF-8 native
Glider config. Explicit `-config` / `--config` flags have precedence. If
`GLIDER_CONFIG` is supplied, it must be nonempty and the container must mount
a tmpfs at `/run/glider`; the entrypoint creates the file mode 0600 only on
tmpfs, then removes the credential from the launched process environment.
Use an `op run` reference envfile on the host, not literal secrets.

```yaml
environment:
  - GLIDER_CONFIG
tmpfs:
  - /run/glider:rw,noexec,nosuid,mode=0700
```

Docker still retains the ordinary container environment metadata, as with
other environment-based secrets; do not expose Docker inspect output. The
credential file is never placed in the exported container filesystem.
This is intentionally only an image-compatible addition: no existing
Compose services are changed until the compatible image has been published.

Run isolated behavioral acceptance with an existing legacy image and the new
image, using the local synthetic test helper `postgres:15-alpine`:

```sh
python3 docker/glider/test_env_compatibility.py ppcelery/glider:env-config ppcelery/glider:latest
```
