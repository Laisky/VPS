#!/usr/bin/env python3
"""b1-independent bounded health/freshness check; no credentials or notifications."""

import argparse
import fcntl
import http.client
import json
import math
import os
from pathlib import Path
import socket
import ssl
import stat
import tempfile
import time
from urllib.parse import urlencode
from health_network import served_address

STATE = Path("/home/laisky/observability-health")
HOME = "100.69.166.78"
EDGE = "100.122.41.16"
EDGE_PRIVATE = "172.19.255.250"
CA = Path("/opt/configs/observability/secrets/ca.crt")
SCOPE = 'service_name="one-api",host_name="b1",deployment_environment_name="production"'


def read(host, port, path):
    """Fixed metadata-only HTTP paths, no proxy/redirect/auth/body transmission."""
    if not ((host, port) in ((HOME, 18428), (HOME, 23000), (EDGE, 33000)) or (host, port, path) == (EDGE, 18088, "/monitor")):
        raise ValueError("Unexpected check endpoint")
    c = http.client.HTTPConnection(host, port, timeout=5)
    try:
        c.request("GET", path, headers={"Accept": "application/json"})
        r = c.getresponse()
        body = r.read(1048577)
        if r.status != 200 or len(body) > 1048576:
            raise ValueError("Check endpoint unavailable")
        return json.loads(body)
    finally:
        c.close()


def metric(query):
    """Return only one finite numeric aggregate; absence stays unknown."""
    r = read(HOME, 18428, "/api/v1/query?" + urlencode({"query": query}))
    values = r.get("data", {}).get("result", [])
    if r.get("status") != "success" or len(values) != 1:
        raise ValueError("Metric absent or ambiguous")
    value = float(values[0]["value"][1])
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid metric aggregate")
    return value


def tls(host, port, dns):
    """Verify mounted trust/SAN, expiry and unauthenticated receiver refusal."""
    ctx = ssl.create_default_context(cafile=str(CA))
    with socket.create_connection((host, port), timeout=5) as plain:
        with ctx.wrap_socket(plain, server_hostname=dns) as c:
            days = (
                ssl.cert_time_to_seconds(c.getpeercert()["notAfter"]) - time.time()
            ) / 86400
            c.sendall(
                (
                    "POST /v1/logs HTTP/1.1\r\nHost: "
                    + dns
                    + "\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                ).encode()
            )
            first = c.recv(1024).split(b"\r\n", 1)[0].split()
            if len(first) < 2 or first[1] not in (b"401", b"403") or days < 7:
                raise ValueError("Receiver TLS/auth/expiry gate failed")
            return round(days, 2)


def private_auth_refused(host, port):
    """Check only the two exact private receivers, sending no credentials or payload."""
    if (host, port) not in ((EDGE_PRIVATE, 4319), (HOME, 14328)):
        raise ValueError("Unexpected private receiver")
    c = http.client.HTTPConnection(host, port, timeout=5)
    try:
        c.request("POST", "/v1/logs", body=b"", headers={"Content-Type": "application/json"})
        return c.getresponse().status == 401
    finally:
        c.close()


def edge_recovery_ready():
    """Fail closed on absent or unhealthy journal state."""
    m = read(EDGE, 18088, "/monitor")
    capacity = m["otlpStorage"]["capacity"]
    return (capacity["recovery_ready"] is True
            and capacity["filesystem_available"] is True
            and m["otlp"]["quarantinedEnvelopes"] == 0)



def checks(retired_tls=()):
    """Collect fixed reason codes only; never echo caught endpoint responses."""
    out = {"checked_at_unix": time.time(), "checks": {}, "failures": []}
    probes = {
        "business_health": lambda: read("100.122.41.16", 33000, "/api/status").get(
            "success"
        )
        is True,
        "home_grafana_database": lambda: read(HOME, 23000, "/api/health").get(
            "database"
        )
        == "ok",
        "edge_private_auth": lambda: private_auth_refused(EDGE_PRIVATE, 4319),
        "home_private_auth": lambda: private_auth_refused(HOME, 14328),
        "edge_recovery_ready": edge_recovery_ready,
        "edge_tls_remaining_days": lambda: tls(
            served_address("edge", "observability-qualification"),
            14319,
            "b1.snake-carp.ts.net",
        ),
        "home_tls_remaining_days": lambda: tls(HOME, 14318, "home2.snake-carp.ts.net"),
        "app_metric_age_seconds": lambda: metric(
            "time()-max(tlast_over_time(oneapi_app_log_export_queue_records{"
            + SCOPE
            + "}[30m]))"
        ),
        "home_max_queue_fraction": lambda: metric(
            "max(otelcol_exporter_queue_size/otelcol_exporter_queue_capacity)"
        ),
    }
    # Explicit host-role readiness is an operator-declared post-cutover state.
    # Continue checking all remaining TLS listeners and both private receivers.
    for role in retired_tls:
        if role not in ("edge", "home"):
            raise ValueError("Unexpected retired TLS role")
        probes.pop(role + "_tls_remaining_days", None)
    for name, fn in probes.items():
        try:
            value = fn()
            good = (
                value is True
                if name in ("business_health", "home_grafana_database", "edge_private_auth", "home_private_auth", "edge_recovery_ready")
                else (
                    value <= 180
                    if name == "app_metric_age_seconds"
                    else (
                        value < 0.8 if name == "home_max_queue_fraction" else value >= 7
                    )
                )
            )
            out["checks"][name] = value
            if not good:
                out["failures"].append(name)
        except (
            ValueError,
            OSError,
            KeyError,
            TypeError,
            ssl.SSLError,
            http.client.HTTPException,
        ):
            out["checks"][name] = None
            out["failures"].append(name)
    out["passed"] = not out["failures"]
    return out


def persist(result):
    """Retain one bounded private snapshot, serializing only replacement itself."""
    STATE.mkdir(mode=0o700, exist_ok=True)
    st = STATE.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Private health state invalid")
    fd = os.open(STATE / "health.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_mode & 0o077
        ):
            raise ValueError("Private health lock invalid")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = json.dumps(result, sort_keys=True).encode()
        assert len(data) <= 16384
        fd2, p = tempfile.mkstemp(prefix=".health-", dir=STATE)
        try:
            with os.fdopen(fd2, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(p, STATE / "latest.json")
            d = os.open(STATE, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        finally:
            if os.path.exists(p):
                os.unlink(p)
    finally:
        os.close(fd)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--persist", action="store_true")
    p.add_argument("--retired-tls", action="append", choices=("edge", "home"), default=[], help="Skip only a TLS listener independently verified retired")
    a = p.parse_args()
    try:
        if os.getuid() != 1000 or socket.gethostname().split(".")[0] != "b1":
            raise ValueError("Health checker must run on b1 as existing account")
        result = checks(retired_tls=a.retired_tls)
        if a.persist:
            persist(result)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["passed"] else 2
    except (ValueError, OSError, KeyError, TypeError):
        print('{"passed":false,"reason":"health_check_setup_failed"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
