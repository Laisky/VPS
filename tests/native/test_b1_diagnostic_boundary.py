"""Native public ingress diagnostic boundary with synthetic upstream and TLS."""
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[2]
CONF = ROOT / "configs/b1/nginx"
IMAGES = (os.getenv("VPS_INGRESS_TEST_NGINX"),) if os.getenv("VPS_INGRESS_TEST_NGINX") else ("nginx:1.30.7", "nginx:1.30.8")
HOSTS = ("sso.laisky.com", "gq.laisky.com", "gq-dev.laisky.com", "mcp.laisky.com", "mcp2.laisky.com", "cv.laisky.com", "chat.laisky.com", "chat2.laisky.com")
BLOCKED = ("/metrics", "/metrics?x=synthetic", "/metrics/", "/pprof", "/pprof/", "/pprof/goroutine", "/debug/pprof", "/debug/pprof/", "/%6detrics", "//pprof/")


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.PIPE).strip()


def ip_of(container, network):
    return json.loads(docker("inspect", container))[0]["NetworkSettings"]["Networks"][network]["IPAddress"]


def request(ip, host, path, cert=None):
    if cert:
        c = http.client.HTTPSConnection(host, 443, context=ssl.create_default_context(cafile=str(cert)), timeout=4)
        port = 443
    else:
        c = http.client.HTTPConnection(host, 80, timeout=4)
        port = 80
    c._create_connection = lambda *args, **kwargs: socket.create_connection((ip, port), timeout=4)
    try:
        c.request("GET", path)
        response = c.getresponse()
        return response.status, response.read()
    finally:
        c.close()


@unittest.skipUnless(os.getenv("VPS_RUN_NATIVE_NGINX_DIAGNOSTICS") == "1", "opt-in native Docker regression")
class TestDiagnosticBoundary(unittest.TestCase):
    def test_public_rejects_diagnostics_preserves_application(self):
        network = "vps-diagnostics-" + uuid.uuid4().hex[:10]
        docker("network", "create", "--internal", network)
        containers = []
        try:
            with tempfile.TemporaryDirectory(prefix=network) as tmp:
                root = Path(tmp)
                cert, key = root / "fixture.crt", root / "fixture.key"
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=sso.laisky.com", "-addext", "subjectAltName=" + ",".join("DNS:"+h for h in HOSTS), "-out", str(cert), "-keyout", str(key)], check=True, capture_output=True)
                backend_conf = root / "backend.conf"
                backend_conf.write_text('server { listen 17800; location / { return 200 "fixture upstream $request_uri"; } }')
                backend = network + "-backend"
                docker("run", "-d", "--pull", "never", "--network", network, "--name", backend, "--mount", f"type=bind,src={backend_conf},dst=/etc/nginx/conf.d/default.conf,readonly", IMAGES[0])
                containers.append(backend)
                upstream = ip_of(backend, network)
                conf, logs, www = root / "conf", root / "logs", root / "www"
                conf.mkdir(); logs.mkdir(); www.mkdir()
                for fname in ("graphql.conf", "mcp.conf", "sso.conf", "chat.conf", "cv.conf"):
                    content = (CONF/fname).read_text().replace("100.122.41.16:17800", upstream + ":17800").replace("100.75.198.70:17800", upstream + ":17800").replace("100.122.41.16:24456", upstream + ":17800").replace("100.75.198.70:25173", upstream + ":17800")
                    for path in re.findall(r"(?m)^\s*(?:access_log|error_log)\s+(/var/log/[^; ]+)", content):
                        (logs/path.removeprefix("/var/log/")).parent.mkdir(parents=True, exist_ok=True)
                    (conf/fname).write_text(content)
                snippet = CONF / "private-diagnostics.inc"
                if snippet.exists(): shutil.copyfile(snippet, conf / snippet.name)
                for i, image in enumerate(IMAGES):
                    frontend = network + f"-front-{i}"
                    args = ["--network", network, "--mount", f"type=bind,src={conf},dst=/etc/nginx/conf.d,readonly", "--mount", f"type=bind,src={logs},dst=/var/log", "--mount", f"type=bind,src={www},dst=/opt/configs/nginx/www,readonly", "--mount", f"type=bind,src={cert},dst=/opt/configs/nginx/ssl/cloudflare/laisky.com.crt,readonly", "--mount", f"type=bind,src={key},dst=/opt/configs/nginx/ssl/cloudflare/laisky.com.key,readonly"]
                    docker("run", "--rm", "--pull", "never", *args, "--entrypoint", "nginx", image, "-t")
                    docker("run", "-d", "--pull", "never", "--name",frontend,*args,image)
                    containers.append(frontend)
                    ip=ip_of(frontend,network)
                    for _ in range(10):
                        try:
                            if request(ip, HOSTS[0], "/api/fixture", cert)[0] == 200: break
                        except (OSError, http.client.HTTPException): pass
                        time.sleep(.3)
                    for host in HOSTS:
                        for path in BLOCKED:
                            with self.subTest(image=image,host=host,path=path):
                                status, body = request(ip,host,path,cert)
                                self.assertEqual(status,404)
                                self.assertNotIn(b"fixture upstream",body)
                        for path in ("/api/fixture?keep=1", "/metrics-help", "/pprof-guide"):
                            upstream_path = "/mcp" + path if host in ("mcp.laisky.com", "mcp2.laisky.com") else ("/gptchat" + path if host == "chat.laisky.com" else path)
                            self.assertEqual(request(ip,host,path,cert),(200,("fixture upstream "+upstream_path).encode()))
                    # The private backend itself is intentionally unaffected.
                    direct = http.client.HTTPConnection(upstream,17800,timeout=4)
                    try:
                        direct.request("GET", "/metrics")
                        native = direct.getresponse()
                        self.assertEqual((native.status,native.read()), (200,b"fixture upstream /metrics"))
                    finally:
                        direct.close()
                    for host in ("sso.laisky.com","mcp.laisky.com","mcp2.laisky.com","cv.laisky.com","chat.laisky.com","chat2.laisky.com"):
                        self.assertEqual(request(ip,host,"/metrics")[0],404)
                        self.assertEqual(request(ip,host,"/api/fixture")[0],301)
        finally:
            for c in reversed(containers): subprocess.run(["docker","rm","-f",c],capture_output=True)
            subprocess.run(["docker","network","rm",network],capture_output=True)

if __name__ == "__main__": unittest.main()
