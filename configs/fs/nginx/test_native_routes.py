#!/usr/bin/env python3
"""Offline, isolated FS nginx TLS/routing parity across exact image versions."""
import http.client
import json
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.PIPE).strip()


def request(ip, host, path, cert):
    context = ssl.create_default_context(cafile=str(cert))
    conn = http.client.HTTPSConnection(host, 443, context=context, timeout=5)
    conn._create_connection = lambda address, timeout=None, source_address=None: socket.create_connection(
        (ip, 443), timeout, source_address)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def ip_of(container, network):
    data = json.loads(docker("inspect", container))[0]
    return data["NetworkSettings"]["Networks"][network]["IPAddress"]


def main(images):
    if len(images) != 2:
        raise SystemExit("Usage: test_native_routes.py <live image> <desired image>")
    name = "vps-fs-nginx-test-" + uuid.uuid4().hex[:10]
    docker("network", "create", "--internal", name)
    containers = []
    try:
        with tempfile.TemporaryDirectory(prefix="fs-nginx-route-test-") as td:
            root = Path(td)
            root.chmod(0o755)
            cert, key = root / "fixture.crt", root / "fixture.key"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-days", "1", "-subj", "/CN=s1.laisky.com",
                            "-addext", "subjectAltName=DNS:s1.laisky.com,DNS:s2.laisky.com,DNS:s3.laisky.com,DNS:minio.laisky.com",
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            backend_conf = root / "backend.conf"
            backend_conf.write_text("""server {
                listen 19000;
                listen 19001;
                listen 443 ssl;
                ssl_certificate /fixture.crt;
                ssl_certificate_key /fixture.key;
                location / { return 200 "$server_port $request_uri"; }
            }""")
            backend = name + "-backend"
            docker("run", "-d", "--pull", "never", "--network", name, "--name", backend,
                   "--mount", f"type=bind,src={backend_conf},dst=/etc/nginx/conf.d/default.conf,readonly",
                   "--mount", f"type=bind,src={cert},dst=/fixture.crt,readonly",
                   "--mount", f"type=bind,src={key},dst=/fixture.key,readonly", images[0])
            containers.append(backend)
            upstream = ip_of(backend, name)
            www = root / "www"
            (www / "share").mkdir(parents=True)
            (www / "static").mkdir()
            (www / "share" / "fixture.txt").write_text("synthetic shared file")
            results = []
            for index, image in enumerate(images):
                stage = root / f"stage-{index}"
                conf = stage / "conf"
                conf.mkdir(parents=True)
                log = stage / "log"
                (log / "nginx").mkdir(parents=True)
                cache = stage / "cache"
                cache.mkdir()
                for source in ROOT.glob("*.conf"):
                    text = source.read_text()
                    # Substitute only the literal live upstream IP in the isolated
                    # fixture. All route paths, rewrites, header/cache logic and
                    # TLS listener behavior remain exact.
                    text = re.sub(r"(proxy_pass\s+http://)100\.66\.87\.128(:1900[01];)", r"\g<1>" + upstream + r"\g<2>", text)
                    for path in re.findall(r"(?m)^\s*(?:access_log|error_log)\s+(/var/log/[^; ]+)", text):
                        (log / path.removeprefix("/var/log/")).parent.mkdir(parents=True, exist_ok=True)
                    (conf / source.name).write_text(text)
                frontend = name + f"-front-{index}"
                args = ("--network", name, "--add-host", "s3.laisky.com:" + upstream,
                        "--mount", f"type=bind,src={conf},dst=/etc/nginx/conf.d,readonly",
                        "--mount", f"type=bind,src={www},dst=/var/www,readonly",
                        "--mount", f"type=bind,src={log},dst=/var/log",
                        "--mount", f"type=bind,src={cache},dst=/var/lib/nginx/cache/s3",
                        "--mount", f"type=bind,src={cert},dst=/opt/configs/nginx/ssl/cloudflare/laisky.com.crt,readonly",
                        "--mount", f"type=bind,src={key},dst=/opt/configs/nginx/ssl/cloudflare/laisky.com.key,readonly")
                docker("run", "--rm", "--pull", "never", *args, "--entrypoint", "nginx", image, "-t")
                docker("run", "-d", "--pull", "never", "--name", frontend, *args, image)
                containers.append(frontend)
                ip = ip_of(frontend, name)
                cases = [
                    ("s1.laisky.com", "/images/fixture.png", b"19000 /uploads/images/fixture.png"),
                    ("s2.laisky.com", "/share/fixture.txt", b"synthetic shared file"),
                    ("s3.laisky.com", "/favicon.ico", b"443 /static/favicon.ico"),
                    ("minio.laisky.com", "/console", b"19001 /console"),
                ]
                observed = []
                for host, path, expected in cases:
                    last = None
                    for _ in range(8):
                        try:
                            last = request(ip, host, path, cert)
                            if last == (200, expected):
                                break
                        except (OSError, http.client.HTTPException):
                            pass
                        time.sleep(0.5)
                    if last != (200, expected):
                        raise AssertionError(f"route fixture failed: {host} {path}, status={last[0] if last else None}")
                    observed.append(last)
                results.append(observed)
                print(f"candidate {index + 1}: CA-verified TLS and all four native route cases passed", flush=True)
            assert results[0] == results[1]
            print("Both Nginx versions preserve route behavior.")
    finally:
        for container in reversed(containers):
            subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        subprocess.run(["docker", "network", "rm", name], capture_output=True)


if __name__ == "__main__":
    main(sys.argv[1:])
