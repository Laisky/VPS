#!/usr/bin/env python3
"""Offline SWAG state copy + cert-generation/reload/rollback behavior.

Uses a synthetic certbot-style lineage with two generated local CA-trusted
certificates. Never invokes real ACME, reads live state, or publishes ports.
"""
import json
from pathlib import Path
import os
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import uuid


def command(*args):
    return subprocess.check_output(args, stderr=subprocess.PIPE)


def docker(*args):
    return command("docker", *args).decode().strip()


def certificate(path, generation):
    cert = path / f"fullchain{generation}.pem"
    key = path / f"privkey{generation}.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-days", "1", "-subj", "/CN=argw.laisky.com",
                    "-addext", "subjectAltName=DNS:argw.laisky.com",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    key.chmod(0o600)
    return cert, key


def rotate(live, generation):
    for name in ("fullchain", "privkey"):
        tmp = live / f".{name}-next"
        tmp.symlink_to(f"../../archive/laisky.com/{name}{generation}.pem")
        os.replace(tmp, live / f"{name}.pem")


def peer(ip, cert):
    context = ssl.create_default_context(cafile=str(cert))
    for _ in range(10):
        try:
            with context.wrap_socket(socket.create_connection((ip, 443), 3),
                                     server_hostname="argw.laisky.com") as conn:
                return conn.getpeercert(binary_form=True)
        except (OSError, ssl.SSLError):
            time.sleep(0.4)
    raise AssertionError("trusted TLS generation was not served")


def main(image):
    name = "vps-swag-state-test-" + uuid.uuid4().hex[:10]
    docker("network", "create", "--internal", name)
    containers = []
    try:
        with tempfile.TemporaryDirectory(prefix="vps-swag-state-test-") as td:
            root = Path(td)
            source, durable = root / "source", root / "durable"
            archive = source / "etc/letsencrypt/archive/laisky.com"
            live = source / "etc/letsencrypt/live/laisky.com"
            archive.mkdir(parents=True)
            live.mkdir(parents=True)
            (source / "etc/letsencrypt/accounts").mkdir()
            (source / "etc/letsencrypt/accounts/private-state").write_text("synthetic account state")
            (source / "etc/letsencrypt/accounts/private-state").chmod(0o600)
            (source / "dns-conf").mkdir()
            (source / "dns-conf/provider.ini").write_text("synthetic provider credential")
            os.link(source / "dns-conf/provider.ini", source / "dns-conf/provider-hardlink.ini")
            cert1, key1 = certificate(archive, 1)
            rotate(live, 1)
            durable.mkdir(mode=0o700)
            # Exact intended copy primitive and checksum-based acceptance (no overwrite).
            command("rsync", "-aHAX", "--numeric-ids", str(source) + "/", str(durable) + "/")
            assert command("rsync", "-aHAXnci", "--numeric-ids", "--delete", str(source) + "/", str(durable) + "/") == b""
            assert (durable / "dns-conf/provider.ini").stat().st_ino == (durable / "dns-conf/provider-hardlink.ini").stat().st_ino
            assert stat.S_IMODE((durable / "etc/letsencrypt/archive/laisky.com/privkey1.pem").stat().st_mode) == 0o600
            darchive = durable / "etc/letsencrypt/archive/laisky.com"
            dlive = durable / "etc/letsencrypt/live/laisky.com"
            assert (dlive / "fullchain.pem").read_bytes() == cert1.read_bytes()
            assert (dlive / "privkey.pem").read_bytes() == key1.read_bytes()
            conf = root / "nginx.conf"
            conf.write_text("""server {
                listen 443 ssl;
                server_name argw.laisky.com;
                ssl_certificate /opt/configs/swag/b1/etc/letsencrypt/live/laisky.com/fullchain.pem;
                ssl_certificate_key /opt/configs/swag/b1/etc/letsencrypt/live/laisky.com/privkey.pem;
                location / { return 200 "fixture"; }
            }""")
            def launch(state, container):
                base = "opt/configs/swag/b1/etc/letsencrypt"
                args = ["--network", name, "--mount", f"type=bind,src={conf},dst=/etc/nginx/conf.d/default.conf,readonly"]
                for folder in ("live", "archive"):
                    args += ["--mount", f"type=bind,src={state}/etc/letsencrypt/{folder}/laisky.com,dst=/{base}/{folder}/laisky.com,readonly"]
                docker("run", "-d", "--pull", "never", "--name", container, *args, image)
                containers.append(container)
                info = json.loads(docker("inspect", container))[0]
                return info["NetworkSettings"]["Networks"][name]["IPAddress"]
            candidate = name + "-candidate"
            ip = launch(durable, candidate)
            before = peer(ip, cert1)
            # Other consumers see only the lineage dirs and resolve relative links.
            reader = name + "-reader"
            docker("run", "-d", "--pull", "never", "--name", reader, "--network", "none",
                   "--mount", f"type=bind,src={dlive},dst=/etc/letsencrypt/live/laisky.com,readonly",
                   "--mount", f"type=bind,src={darchive},dst=/etc/letsencrypt/archive/laisky.com,readonly",
                   "--entrypoint", "sh", image, "-c", "sleep 180")
            containers.append(reader)
            assert command("docker", "exec", reader, "cat", "/etc/letsencrypt/live/laisky.com/fullchain.pem") == cert1.read_bytes()
            assert subprocess.run(["docker", "exec", reader, "test", "-e", "/etc/letsencrypt/accounts/private-state"], capture_output=True).returncode != 0
            # Simulate certbot generation without touching live DNS/ACME.
            cert2, key2 = certificate(darchive, 2)
            rotate(dlive, 2)
            assert command("docker", "exec", reader, "cat", "/etc/letsencrypt/live/laisky.com/fullchain.pem") == cert2.read_bytes()
            assert command("docker", "exec", reader, "cat", "/etc/letsencrypt/live/laisky.com/privkey.pem") == key2.read_bytes()
            assert peer(ip, cert1) == before  # Existing Nginx process caches until reload.
            docker("exec", candidate, "nginx", "-t")
            docker("exec", candidate, "nginx", "-s", "reload")
            assert peer(ip, cert2) != before
            assert (live / "fullchain.pem").read_bytes() == cert1.read_bytes()
            # Rollback from retained source and exact image; old certificate still works.
            rollback = name + "-rollback"
            oldip = launch(source, rollback)
            assert peer(oldip, cert1) == before
            print("Exact copy/metadata + next generation links + directory visibility + native TLS reload + original-state rollback passed.")
    finally:
        for container in reversed(containers):
            subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        subprocess.run(["docker", "network", "rm", name], capture_output=True)


if __name__ == "__main__":
    main(sys.argv[1])
