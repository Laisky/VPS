#!/usr/bin/env python3
"""Isolated B1 native TLS/basic-auth and request routing acceptance."""
import base64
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


def ip_of(container, network):
    return json.loads(docker("inspect", container))[0]["NetworkSettings"]["Networks"][network]["IPAddress"]


def request(ip, host, path, cert, auth=None):
    context = ssl.create_default_context(cafile=str(cert))
    conn = http.client.HTTPSConnection(host, 443, context=context, timeout=5)
    conn._create_connection = lambda address, timeout=None, source_address=None: socket.create_connection(
        (ip, 443), timeout, source_address)
    headers = {}
    if auth is not None:
        headers["Authorization"] = "Basic " + base64.b64encode(auth.encode()).decode()
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def main(images):
    if len(images) != 2:
        raise SystemExit("Usage: test_native_auth.py <live image> <desired image>")
    name = "vps-b1-auth-test-" + uuid.uuid4().hex[:10]
    docker("network", "create", "--internal", name)
    containers = []
    try:
        with tempfile.TemporaryDirectory(prefix="b1-nginx-auth-test-") as td:
            root = Path(td)
            cert, key = root / "fixture.crt", root / "fixture.key"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-days", "1", "-subj", "/CN=logs.laisky.com",
                            "-addext", "subjectAltName=DNS:logs.laisky.com,DNS:draw.laisky.com,DNS:draw2.laisky.com,DNS:sdxl-turbo.laisky.com",
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            key.chmod(0o600)
            passwd = root / "fixture.htpasswd"
            digest = subprocess.check_output(["openssl", "passwd", "-apr1", "-stdin"],
                                             input=b"fixture-password\n").decode().strip()
            passwd.write_text("fixture:" + digest + "\n")
            passwd.chmod(0o644)
            backend_conf = root / "backend.conf"
            backend_conf.write_text('server { listen 19428; listen 9000; listen 7860; listen 7861; location / { return 200 "$server_port $request_uri"; } }')
            backend = name + "-backend"
            docker("run", "-d", "--pull", "never", "--network", name, "--name", backend,
                   "--mount", f"type=bind,src={backend_conf},dst=/etc/nginx/conf.d/default.conf,readonly", images[0])
            containers.append(backend)
            upstream = ip_of(backend, name)
            www = root / "www"
            www.mkdir()
            all_results = []
            for index, image in enumerate(images):
                stage = root / f"stage-{index}"
                conf = stage / "conf"
                conf.mkdir(parents=True)
                log = stage / "log"
                (log / "nginx").mkdir(parents=True)
                for filename in ("logs.conf", "draw.conf"):
                    text = (ROOT / filename).read_text().replace("100.69.166.78:19428", upstream + ":19428").replace("100.92.237.35:", upstream + ":")
                    for path in re.findall(r"(?m)^\s*(?:access_log|error_log)\s+(/var/log/[^; ]+)", text):
                        (log / path.removeprefix("/var/log/")).parent.mkdir(parents=True, exist_ok=True)
                    (conf / filename).write_text(text)
                frontend = name + f"-front-{index}"
                args = ["--network", name, "--mount", f"type=bind,src={conf},dst=/etc/nginx/conf.d,readonly",
                        "--mount", f"type=bind,src={www},dst=/opt/configs/nginx/www,readonly",
                        "--mount", f"type=bind,src={log},dst=/var/log",
                        "--mount", f"type=bind,src={cert},dst=/opt/configs/nginx/ssl/cloudflare/laisky.com.crt,readonly",
                        "--mount", f"type=bind,src={key},dst=/opt/configs/nginx/ssl/cloudflare/laisky.com.key,readonly"]
                for target in ("passwd/draw", "passwd/stablediffusion", "secrets/logs.htpasswd"):
                    args += ["--mount", f"type=bind,src={passwd},dst=/opt/configs/nginx/{target},readonly"]
                docker("run", "--rm", "--pull", "never", *args, "--entrypoint", "nginx", image, "-t")
                docker("run", "-d", "--pull", "never", "--name", frontend, *args, image)
                containers.append(frontend)
                ip = ip_of(frontend, name)
                observed = []
                for host, path, port in [
                    ("logs.laisky.com", "/select/fixture", 19428), ("draw.laisky.com", "/fixture", 9000),
                    ("draw2.laisky.com", "/fixture", 7860), ("sdxl-turbo.laisky.com", "/fixture", 7861),
                ]:
                    for auth, expected in [(None, 401), ("fixture:wrong", 401), ("fixture:fixture-password", 200)]:
                        last = None
                        for _ in range(10):
                            try:
                                last = request(ip, host, path, cert, auth)
                                if last[0] == expected:
                                    break
                            except (OSError, http.client.HTTPException):
                                pass
                            time.sleep(0.5)
                        assert last and last[0] == expected, (host, expected, last[0] if last else None)
                        if expected == 200:
                            assert last[1] == f"{port} {path}".encode(), host
                        observed.append(last[0])
                all_results.append(observed)
                print(f"candidate {index + 1}: TLS-verified 4 routes, missing/wrong/correct auth and exact upstream paths passed", flush=True)
            assert all_results[0] == all_results[1]
    finally:
        for container in reversed(containers):
            subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        subprocess.run(["docker", "network", "rm", name], capture_output=True)


if __name__ == "__main__":
    main(sys.argv[1:])
