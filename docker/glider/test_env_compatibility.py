"""E2E regression for the glider image's file and env config modes.

Usage: python3 glider/test_env_compatibility.py CANDIDATE_IMAGE LEGACY_IMAGE
Uses only synthetic data, an internal network, and disposable containers.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

CANDIDATE, LEGACY = sys.argv[1:3]
HELPER = "postgres:15-alpine"
PREFIX = "glider-contract-" + uuid.uuid4().hex[:10]
NETWORK = PREFIX + "-net"
BACKEND = PREFIX + "-backend"
PROXY = PREFIX + "-proxy"
MARKER = "synthetic-config-" + uuid.uuid4().hex
CONFIG = f"# {MARKER}\nlisten=http://:18080\n"
EXPECTED = b"glider-fixture"


def docker(*args, env=None, check=True, timeout=60):
    result = subprocess.run(["docker", *args], env=env, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"docker {args[0]} failed (rc {result.returncode})")
    return result


def remove(name):
    docker("rm", "-f", name, check=False)


def wait_request(proxy, port=18080):
    for _ in range(25):
        request = docker("run", "--rm", "--network", NETWORK, "--pull", "never",
                         "--entrypoint", "/bin/sh", "-e", f"http_proxy=http://{proxy}:{port}",
                         HELPER, "-c", f"wget -qO- -T 2 http://{BACKEND}:18081/", check=False)
        if request.returncode == 0 and request.stdout == EXPECTED:
            return
        time.sleep(0.3)
    raise RuntimeError("synthetic HTTP proxy request did not succeed")


def run_mode(image, mode, config_file, port=18080):
    env = dict(os.environ)
    env.pop("GLIDER_CONFIG", None)
    args = ["run", "-d", "--name", PROXY, "--network", NETWORK, "--pull", "never"]
    if mode in ("legacy-file", "new-file", "explicit-file"):
        args += ["--mount", f"type=bind,source={config_file},target=/app/glider.conf,readonly"]
    if mode in ("env", "explicit-file"):
        args += ["-e", "GLIDER_CONFIG"]
        env["GLIDER_CONFIG"] = CONFIG if mode == "env" else "invalid alternate config"
    if mode == "env":
        args += ["--tmpfs", "/run/glider:rw,noexec,nosuid,mode=0700"]
    args += [image]
    if mode == "explicit-file":
        args += ["-config", "/app/glider.conf"]
    try:
        docker(*args, env=env)
        wait_request(PROXY, port)
        logs = docker("logs", PROXY).stdout + docker("logs", PROXY).stderr
        assert MARKER.encode() not in logs
        if mode == "env":
            digest = docker("exec", PROXY, "sha256sum", "/run/glider/glider.conf").stdout.split()[0]
            assert digest.decode() == hashlib.sha256(CONFIG.encode()).hexdigest()
            process_env = docker("exec", PROXY, "cat", "/proc/1/environ").stdout
            assert b"GLIDER_CONFIG=" not in process_env
            mode_bits = docker("exec", PROXY, "stat", "-c", "%a", "/run/glider/glider.conf").stdout.strip()
            assert mode_bits == b"600"
            with tempfile.TemporaryFile() as exported:
                subprocess.run(["docker", "export", PROXY], stdout=exported,
                                        stderr=subprocess.PIPE, check=True, timeout=90)
                exported.seek(0)
                with tarfile.open(fileobj=exported) as tar:
                    assert not any(item.name.lstrip("./") == "run/glider/glider.conf" for item in tar)
        print(mode + ": proxy request and secret-handling checks passed")
    finally:
        remove(PROXY)


try:
    docker("network", "create", "--internal", NETWORK)
    # A simple synthetic HTTP server; no external network or listening host port.
    server = "while true; do printf 'HTTP/1.0 200 OK\\r\\nContent-Length: 14\\r\\n\\r\\nglider-fixture' | nc -l -p 18081 >/dev/null; done"
    docker("run", "-d", "--name", BACKEND, "--network", NETWORK, "--pull", "never",
           "--entrypoint", "/bin/sh", HELPER, "-c", server)
    with tempfile.TemporaryDirectory() as td:
        config = Path(td) / "glider.conf"
        config.write_text(CONFIG)
        # The old image cannot consume GLIDER_CONFIG without a config mount.
        try:
            docker("run", "-d", "--name", PROXY, "--network", NETWORK, "--pull", "never",
                   "--tmpfs", "/run/glider:rw,noexec,nosuid,mode=0700", "-e", "GLIDER_CONFIG",
                   LEGACY, env=dict(os.environ, GLIDER_CONFIG=CONFIG))
            failed = docker("run", "--rm", "--network", NETWORK, "--pull", "never",
                            "--entrypoint", "/bin/sh", "-e", f"http_proxy=http://{PROXY}:18080",
                            HELPER, "-c", f"wget -qO- -T 2 http://{BACKEND}:18081/", check=False)
            assert failed.returncode != 0
            print("legacy env-only request fails as expected")
        finally:
            remove(PROXY)
        for image, mode in ((LEGACY, "legacy-file"), (CANDIDATE, "new-file"),
                            (CANDIDATE, "env"), (CANDIDATE, "explicit-file")):
            run_mode(image, mode, config)
        # Historical offline sh: unchanged unauthenticated public listener.
        sh_config = Path(__file__).resolve().parents[2] / "configs/sh/glider/glider.conf"
        run_mode(LEGACY, "legacy-file", sh_config, 17777)
        run_mode(CANDIDATE, "new-file", sh_config, 17777)
        for payload, expected in ((CONFIG, b"requires a tmpfs mount"),
                                  ("", b"must not be empty")):
            env = dict(os.environ, GLIDER_CONFIG=payload)
            denied = docker("run", "--rm", "--network", "none", "--pull", "never",
                            "-e", "GLIDER_CONFIG", CANDIDATE, env=env, check=False)
            assert denied.returncode != 0 and expected in denied.stderr
            assert MARKER.encode() not in denied.stderr
        print("missing tmpfs and empty env fail closed")
        # A credential-bearing synthetic listener must not expose its password
        # in startup logs. The real configuration is never used by this suite.
        marker = "synthetic-password-" + uuid.uuid4().hex
        auth = f"listen=http://fixture:{marker}@:18080\nverbose=true\n"
        try:
            docker("run", "-d", "--name", PROXY, "--network", "none", "--pull", "never",
                   "--tmpfs", "/run/glider:rw,noexec,nosuid,mode=0700", "-e", "GLIDER_CONFIG",
                   CANDIDATE, env=dict(os.environ, GLIDER_CONFIG=auth))
            time.sleep(1)
            assert docker("inspect", "--format", "{{.State.Running}}", PROXY).stdout.strip() == b"true"
            log = docker("logs", PROXY)
            assert marker.encode() not in log.stdout + log.stderr
            print("synthetic authenticated listener does not log password")
        finally:
            remove(PROXY)
finally:
    remove(PROXY)
    remove(BACKEND)
    docker("network", "rm", NETWORK, check=False)
