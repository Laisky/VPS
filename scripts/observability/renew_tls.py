#!/usr/bin/env python3
"""Check or renew existing host-local observation TLS identities; never export keys."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import subprocess
import sys
import time
import uuid

ROOT = Path("/opt/configs/observability")
STATE = Path("/home/laisky/observability-tls-renewal")
OS_CA = Path("/etc/ssl/certs/ca-certificates.crt")
SOCKET = "unix:///var/run/docker.sock"
ROLES = {
    "edge": ("b1", "b1.snake-carp.ts.net", "edge", 14319),
    "gateway": ("home2", "home2.snake-carp.ts.net", "home", 14318),
}
PROJECTS = ("observability", "observability-qualification", "vps")


class CertificateAuthorityUnavailable(ValueError):
    """Approved host certificate domain is not available in Tailscale status."""


class ActiveGatewayClients(ValueError):
    """Production gateway has established client traffic; defer renewal."""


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


def run(args, allowed=(0,), timeout=90):
    """Run bounded fixed-scope commands while suppressing all raw output on failure."""
    try:
        result = subprocess.run(
            [str(arg) for arg in args],
            capture_output=True,
            timeout=timeout,
            env={"PATH": os.defpath, "HOME": "/home/laisky"},
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError(
            "TLS command unavailable or timed out; output suppressed"
        ) from None
    if result.returncode not in allowed:
        raise ValueError("TLS command failed; output suppressed")
    return result


def private_directory(path, create=False):
    """Require a private current-account directory without following a symlink."""
    if create:
        path.mkdir(mode=0o700, parents=False, exist_ok=True)
    item = path.lstat()
    if (
        not stat.S_ISDIR(item.st_mode)
        or item.st_mode & 0o077
        or item.st_uid != os.getuid()
    ):
        raise ValueError("Private TLS directory ownership/mode invalid")


def private_file(path, key=False):
    """Read one bounded owned regular file; keys must have private permissions."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        item = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(item.st_mode)
            or item.st_uid != os.getuid()
            or item.st_nlink != 1
            or item.st_size > 4 * 1024 * 1024
            or item.st_mode & (0o077 if key else 0o022)
        ):
            raise ValueError("TLS file ownership/mode/size invalid")
        return stream.read()


def sync_directory(path):
    """Persist directory updates after file creation, replacement or journal completion."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_private(path, contents, replace=False):
    """Durably write a private file, preserving earlier evidence unless replacement is explicit."""
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path, follow_symlinks=False)
    finally:
        if temporary.exists():
            temporary.unlink()
    sync_directory(path.parent)


def pair_paths(role, directory=None, prefix=None):
    """Return only the approved edge or home pair paths, or one private generation pair."""
    name = prefix or ROLES[role][2]
    directory = directory or ROOT / "secrets"
    return directory / (name + ".crt"), directory / (name + ".key")


def has_validity(cert, days):
    """Return whether a parsed leaf certificate remains valid beyond a fixed day threshold."""
    result = run(
        [
            "/usr/bin/openssl",
            "x509",
            "-in",
            cert,
            "-noout",
            "-checkend",
            str(days * 86400),
        ],
        allowed=(0, 1),
    )
    return result.returncode == 0


def verify_pair(role, cert, key, minimum_days=7):
    """Verify exact SAN, OS and unchanged mounted trust, matching keys, expiry and privacy."""
    private_file(cert)
    private_file(key, key=True)
    mounted_ca = ROOT / "secrets/ca.crt"
    private_file(mounted_ca)
    dns = ROLES[role][1]
    san = run(
        ["/usr/bin/openssl", "x509", "-in", cert, "-noout", "-ext", "subjectAltName"]
    ).stdout.decode("ascii")
    if re.findall(r"DNS:([^\s,]+)", san) != [dns]:
        raise ValueError("TLS DNS SAN does not match the approved host")
    for ca in (OS_CA, mounted_ca):
        run(
            [
                "/usr/bin/openssl",
                "verify",
                "-CAfile",
                ca,
                "-untrusted",
                cert,
                "-verify_hostname",
                dns,
                "-purpose",
                "sslserver",
                cert,
            ]
        )
    public_cert = run(
        ["/usr/bin/openssl", "x509", "-in", cert, "-noout", "-pubkey"]
    ).stdout
    public_key = run(["/usr/bin/openssl", "pkey", "-in", key, "-pubout"]).stdout
    if not public_cert or public_cert != public_key:
        raise ValueError("TLS certificate/private-key mismatch")
    if not has_validity(cert, minimum_days):
        raise ValueError("TLS remaining validity below required threshold")


def fingerprints(role, directory=None, prefix=None):
    """Return private transaction hashes without retaining secret values in a public result."""
    cert, key = pair_paths(role, directory, prefix)
    return [
        hashlib.sha256(private_file(cert)).hexdigest(),
        hashlib.sha256(private_file(key, key=True)).hexdigest(),
    ]


@contextmanager
def lock_state():
    """Serialize renewal and recovery using an owned private host-local lock."""
    private_directory(STATE, create=True)
    fd = os.open(STATE / "renewal.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        item = os.fstat(fd)
        if (
            not stat.S_ISREG(item.st_mode)
            or item.st_uid != os.getuid()
            or item.st_mode & 0o077
            or item.st_nlink != 1
        ):
            raise ValueError("TLS renewal lock ownership/mode invalid")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def observation_container(role, project="observability"):
    """Find only an existing observation service with the approved read-only secrets mount."""
    service = project_service(role, project)
    base = ["/usr/bin/docker", "--host", SOCKET]
    result = (
        run(
            base
            + [
                "ps",
                "-aq",
                "--filter",
                "label=com.docker.compose.project=" + project,
                "--filter",
                "label=com.docker.compose.service=" + service,
            ]
        )
        .stdout.decode("ascii")
        .split()
    )
    if not result:
        if project == "vps":
            raise ValueError("Production observation gateway missing")
        return None
    if len(result) != 1 or not re.fullmatch("[0-9a-f]{12,64}", result[0]):
        raise ValueError("Observation container missing or ambiguous")
    # Select only metadata: never fetch environment values or bearer tokens.
    fields = '{"Id":{{json .Id}},"Config":{"Labels":{{json .Config.Labels}},"User":{{json .Config.User}}},"State":{"Running":{{json .State.Running}},"OOMKilled":{{json .State.OOMKilled}}},"Mounts":{{json .Mounts}}}'
    items = [json.loads(run(base + ["inspect", "--format", fields, result[0]]).stdout)]
    if len(items) != 1:
        raise ValueError("Observation container inspection ambiguous")
    item = items[0]
    labels = item.get("Config", {}).get("Labels") or {}
    mounts = item.get("Mounts", [])
    if (
        labels.get("com.docker.compose.project") != project
        or labels.get("com.docker.compose.service") != service
        or item.get("Config", {}).get("User") != "1000:1000"
        or item.get("State", {}).get("Running") is not True
        or item.get("State", {}).get("OOMKilled")
        or not any(
            m.get("Type") == "bind"
            and m.get("Source") == str(ROOT / "secrets")
            and m.get("Destination") == "/run/observability"
            and m.get("RW") is False
            for m in mounts
        )
    ):
        raise ValueError("Observation container outside approved TLS restart scope")
    return item["Id"]


def served_address(role, project="observability"):
    """Connect to the explicit host Tailscale publication, retaining DNS SNI."""
    project_service(role, project)
    return {"edge": "100.122.41.16", "gateway": "100.69.166.78"}[role]


def verify_served(role, cert, project="observability"):
    """Confirm the served leaf matches installation under unchanged mounted CA/DNS trust."""
    dns, port = ROLES[role][1], ROLES[role][3]
    expected = run(["/usr/bin/openssl", "x509", "-in", cert, "-outform", "DER"]).stdout
    mounted_ca = ROOT / "secrets/ca.crt"
    private_file(mounted_ca)
    context = ssl.create_default_context(cafile=str(mounted_ca))
    with socket.create_connection(
        (served_address(role, project), port), timeout=5
    ) as connection:
        with context.wrap_socket(connection, server_hostname=dns) as tls:
            if tls.getpeercert(binary_form=True) != expected:
                raise ValueError(
                    "Observation endpoint has not loaded the renewed certificate"
                )


def production_gateway_http(identity):
    """Verify existing auth enforcement; never emit the running token or response."""
    if observation_container("gateway", "vps") != identity:
        raise ValueError("Production gateway identity changed")
    fields = json.loads(run(
        ["/usr/bin/docker", "--host", SOCKET, "inspect", "--format",
         "{{json .Config.Env}}", identity]
    ).stdout)
    tokens = [value.split("=", 1)[1] for value in fields
              if value.startswith("HOME_TOKEN=")]
    if len(tokens) != 1 or not tokens[0] or any(c in tokens[0] for c in "\r\n"):
        raise ValueError("Production gateway auth configuration invalid")
    context = ssl.create_default_context(cafile=str(ROOT / "secrets/ca.crt"))
    dns, port = ROLES["gateway"][1], ROLES["gateway"][3]
    for authorized, expected in ((False, 401), (True, 200)):
        conn = http.client.HTTPSConnection(dns, port, context=context, timeout=5)
        conn._create_connection = lambda address, timeout, source_address=None: socket.create_connection(
            (served_address("gateway", "vps"), port), timeout, source_address)
        headers = {"Content-Type": "application/json"}
        if authorized:
            headers["Authorization"] = "Bearer " + tokens[0]
        try:
            conn.request("POST", "/v1/metrics", body=b"{}", headers=headers)
            response = conn.getresponse()
            if response.status != expected:
                raise ValueError("Production gateway HTTP acceptance failed")
        except http.client.HTTPException:
            raise ValueError("Production gateway HTTP acceptance failed") from None
        finally:
            conn.close()


def production_gateway_authority():
    """Verify the existing Tailscale control-plane authorization, never change it."""
    status = json.loads(run(["/usr/bin/tailscale", "status", "--json"]).stdout)
    dns = ROLES["gateway"][1]
    if (
        status.get("BackendState") != "Running"
        or (status.get("Self") or {}).get("DNSName", "").rstrip(".") != dns
        or dns not in (status.get("CertDomains") or [])
    ):
        raise CertificateAuthorityUnavailable("Production gateway certificate domain is not currently authorized")


def production_gateway_idle(identity, samples=3):
    """Check actual container network namespace, not merely the published host port."""
    for index in range(samples):
        if observation_container("gateway", "vps") != identity:
            raise ValueError("Production gateway identity changed")
        pid = run(["/usr/bin/docker", "--host", SOCKET, "inspect",
                   "--format", "{{.State.Pid}}", identity]).stdout.decode("ascii").strip()
        if not re.fullmatch(r"[1-9][0-9]+", pid):
            raise ValueError("Production gateway namespace unavailable")
        host_active = run(["/usr/bin/ss", "-Htn", "state", "established",
                           "( sport = :14318 )"]).stdout.strip()
        namespace_active = run(["/usr/bin/sudo", "-n", "/usr/bin/nsenter", "-t", pid, "-n",
                                "/usr/bin/ss", "-Htn", "state", "established",
                                "( sport = :4318 )"]).stdout.strip()
        if host_active or namespace_active:
            raise ActiveGatewayClients("Production gateway has active clients; renewal deferred")
        if observation_container("gateway", "vps") != identity:
            raise ValueError("Production gateway identity changed")
        if index + 1 < samples:
            time.sleep(2)


def restart_observation(role, identity, cert, project="observability"):
    """Restart only a previously verified observation container and bound certificate readiness."""
    if identity is None:
        return
    project_service(role, project)
    if observation_container(role, project) != identity:
        raise ValueError("Observation container changed during TLS install")
    run(
        ["/usr/bin/docker", "--host", SOCKET, "restart", "--time", "45", identity],
        timeout=90,
    )
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            if observation_container(role, project) != identity:
                raise ValueError("Observation container changed after TLS restart")
            verify_served(role, cert, project)
            if project == "vps":
                production_gateway_http(identity)
            return
        except (OSError, ssl.SSLError, ValueError):
            time.sleep(1)
    raise ValueError(
        "Renewed TLS endpoint readiness timed out; attended recovery required"
    )


def obtain_pair(role, directory):
    """Use existing sudo authorization for one local identity, then restore approved service ownership."""
    cert, key = pair_paths(role, directory, "new")
    run(
        [
            "/usr/bin/sudo",
            "-n",
            "/usr/bin/tailscale",
            "cert",
            "--min-validity=720h",
            "--cert-file=" + str(cert),
            "--key-file=" + str(key),
            ROLES[role][1],
        ],
        timeout=300,
    )
    for path in (cert, key):
        item = path.lstat()
        if not stat.S_ISREG(item.st_mode) or item.st_nlink != 1:
            raise ValueError(
                "Generated TLS pair is not regular private host-local material"
            )
    run(
        [
            "/usr/bin/sudo",
            "-n",
            "/usr/bin/chown",
            "--no-dereference",
            "1000:1000",
            "--",
            cert,
            key,
        ]
    )
    for path in (cert, key):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            if os.fstat(fd).st_uid != os.getuid():
                raise ValueError("Generated TLS ownership handoff failed")
            os.fchmod(fd, 0o600)
            os.fsync(fd)
        finally:
            os.close(fd)
    sync_directory(directory)
    verify_pair(role, cert, key)


def journal(value):
    """Durably update the private partial-install record for deterministic retry."""
    write_private(STATE / "pending.json", json.dumps(value).encode(), replace=True)


def prepare_transaction(role, project="observability"):
    """Keep the old private generation before obtaining and validating a replacement."""
    project_service(role, project)
    cert, key = pair_paths(role)
    if project == "vps":
        identity = observation_container(role, project)
        production_gateway_authority()
        verify_served(role, cert, project)
        production_gateway_http(identity)
        production_gateway_idle(identity)
    generation = STATE / ("generation-" + uuid.uuid4().hex)
    generation.mkdir(mode=0o700)
    sync_directory(STATE)
    write_private(generation / "old.crt", private_file(cert))
    write_private(generation / "old.key", private_file(key, key=True))
    obtain_pair(role, generation)
    value = {
        "version": 1,
        "role": role,
        "project": project,
        "generation": generation.name,
        "phase": "prepared",
        "old": fingerprints(role, generation, "old"),
        "new": fingerprints(role, generation, "new"),
    }
    if project == "vps":
        value["identity"] = identity
    journal(value)
    return value


def complete_transaction(role, value, project="observability"):
    """Resume only recognized old/new file states and restart after a verified complete pair."""
    project_service(role, project)
    if (
        not isinstance(value, dict)
        or value.get("version") != 1
        or value.get("role") != role
        or value.get("project", "observability") != project
        or not isinstance(value.get("generation"), str)
        or not re.fullmatch(r"generation-[0-9a-f]{32}", value["generation"])
        or value.get("phase") not in ("prepared", "installed")
    ):
        raise ValueError("TLS partial-install record is invalid")
    for name in ("old", "new"):
        hashes = value.get(name)
        if (
            not isinstance(hashes, list)
            or len(hashes) != 2
            or not all(
                isinstance(item, str) and re.fullmatch("[0-9a-f]{64}", item)
                for item in hashes
            )
        ):
            raise ValueError("TLS partial-install fingerprints are invalid")
    generation = STATE / value["generation"]
    private_directory(generation)
    cert, key = pair_paths(role)
    new_cert, new_key = pair_paths(role, generation, "new")
    verify_pair(role, new_cert, new_key)
    if fingerprints(role, generation, "new") != value.get("new") or fingerprints(
        role, generation, "old"
    ) != value.get("old"):
        raise ValueError("TLS retained generation changed; recovery refused")
    current = fingerprints(role)
    if any(current[i] not in (value["old"][i], value["new"][i]) for i in (0, 1)):
        raise ValueError("TLS existing pair changed outside recorded transaction")
    identity = observation_container(role, project)
    if project == "vps":
        if value.get("identity") != identity:
            raise ValueError("Production gateway identity changed; recovery retained")
        production_gateway_idle(identity)
    try:
        write_private(key, private_file(new_key, key=True), replace=True)
        write_private(cert, private_file(new_cert), replace=True)
        verify_pair(role, cert, key)
        value["phase"] = "installed"
        journal(value)
        restart_observation(role, identity, cert, project)
    except (OSError, ValueError, ssl.SSLError):
        if project == "vps":
            # The old generation is retained and fingerprint-verified above.
            # Only restore it if still valid and the exact same service remains.
            old_cert, old_key = pair_paths(role, generation, "old")
            verify_pair(role, old_cert, old_key, minimum_days=0)
            if observation_container(role, project) != identity:
                raise ValueError("Production gateway identity changed; recovery retained") from None
            write_private(key, private_file(old_key, key=True), replace=True)
            write_private(cert, private_file(old_cert), replace=True)
            verify_pair(role, cert, key, minimum_days=0)
            restart_observation(role, identity, cert, project)
            os.replace(STATE / "pending.json", generation / "rolled-back.json")
            sync_directory(STATE)
            sync_directory(generation)
            raise ValueError("Production gateway renewal rolled back; original verified") from None
        raise
    os.replace(STATE / "pending.json", generation / "completed.json")
    sync_directory(STATE)
    sync_directory(generation)
    return {
        "passed": True,
        "role": role,
        "status": "renewed",
        "service_restarted": identity is not None,
    }


def operate(role, renew=False, project="observability"):
    """Check without mutation, or renew below 30 days with recoverable private evidence."""
    project_service(role, project)
    if socket.gethostname().split(".")[0] != ROLES[role][0] or os.getuid() != 1000:
        raise ValueError("TLS role must run locally as the existing service account")
    private_directory(ROOT / "secrets")
    cert, key = pair_paths(role)
    if not renew:
        if (STATE / "pending.json").exists():
            raise ValueError(
                "TLS partial install pending; check refused until recovery"
            )
        if project == "vps":
            # A near-expiry but still valid production leaf is the reason to
            # perform this read-only diagnostic. Report the actual target and
            # existing authority without ever issuing or restarting here.
            identity = observation_container(role, project)
            verify_pair(role, cert, key, minimum_days=0)
            verify_served(role, cert, project)
            production_gateway_http(identity)
            production_gateway_authority()
            return {"passed": True, "role": role, "status": "checked",
                    "renewal_due": not has_validity(cert, 30)}
        verify_pair(role, cert, key)
        return {"passed": True, "role": role, "status": "checked", "minimum_days": 7}
    with lock_state():
        pending = STATE / "pending.json"
        if pending.exists():
            value = json.loads(private_file(pending, key=True))
        else:
            verify_pair(role, cert, key, minimum_days=0)
            if has_validity(cert, 30):
                return {"passed": True, "role": role, "status": "renewal_not_due"}
            value = prepare_transaction(role, project)
        return complete_transaction(role, value, project)


def main():
    """Expose fixed role/check choices and sanitized outcomes without installing jobs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=tuple(ROLES), required=True)
    parser.add_argument("--project", choices=PROJECTS, default="observability")
    parser.add_argument(
        "--renew",
        action="store_true",
        help="Renew only below 30 days; default is check-only",
    )
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(operate(args.role, args.renew, args.project)))
        return 0
    except CertificateAuthorityUnavailable:
        print("STOP: Tailscale certificate domain is not currently authorized; no issuance attempted", file=sys.stderr)
        return 2
    except ActiveGatewayClients:
        print("STOP: production gateway has active clients; renewal deferred", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError, UnicodeError):
        print(
            "STOP: host-local TLS validation/renewal failed; output suppressed; inspect private transaction and existing sudo authorization",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
