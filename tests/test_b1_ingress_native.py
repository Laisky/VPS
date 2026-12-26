#!/usr/bin/env python3
"""Native isolated Nginx + Collector ingress regression; no production inputs."""
import collections
import gzip
import http.client
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
NGINX = os.environ.get("VPS_INGRESS_TEST_NGINX", "nginx:1.30.8")
COLLECTOR = "otel/opentelemetry-collector-contrib:0.161.0"
TOKEN = "synthetic-ingress-token"
SECRETS = ["query-secret", "agent-secret", "auth-secret", "referrer-secret", "path-secret"]


def docker(*args):
    p = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    if p.returncode:
        raise RuntimeError(f"isolated Docker {args[0]} failed: {p.stderr[-1800:]}")
    return p.stdout.strip()


def ip_of(name, network):
    return json.loads(docker("inspect", name))[0]["NetworkSettings"]["Networks"][network]["IPAddress"]


def request(ip, path):
    c = http.client.HTTPConnection(ip, 8080, timeout=5)
    try:
        c.request("GET", path, headers={"Host": "fixture.test", "User-Agent": "agent-secret",
                  "Authorization": "Bearer auth-secret", "Referer": "https://referrer-secret.test/"})
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def wait_for(predicate, seconds=20):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            if predicate():
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(.15)
    raise AssertionError("native fixture condition not reached")


def main():
    name = "ingress-fixture-" + uuid.uuid4().hex[:10]
    docker("network", "create", name)
    created = []
    peer = None
    try:
        gateway = json.loads(docker("network", "inspect", name))[0]["IPAM"]["Config"][0]["Gateway"]
        records = []
        accepted = threading.Event()
        accepted.set()
        class Peer(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.headers.get("Authorization") != "Bearer " + TOKEN or self.path != "/v1/logs":
                    self.send_error(401)
                    return
                if not accepted.is_set():
                    self.send_error(503)
                    return
                if self.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                obj = json.loads(raw)
                for res in obj["resourceLogs"]:
                    for scope in res["scopeLogs"]:
                        for record in scope["logRecords"]:
                            records.append((res["resource"], record))
                payload = b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
        peer = http.server.ThreadingHTTPServer((gateway, 4319), Peer)
        threading.Thread(target=peer.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory(prefix=name) as td:
            d = Path(td); d.chmod(0o755)
            logs = d / "logs"; logs.mkdir(mode=0o755)
            state = d / "state"; state.mkdir(); state.chmod(0o777)  # isolated fixture only
            raw = d / "legacy"; raw.mkdir(mode=0o755)
            conf = d / "conf"; conf.mkdir(mode=0o755)
            token = d / "token"; token.write_text(TOKEN); token.chmod(0o644)
            (conf / "00-format.conf").write_text((ROOT / "configs/b1/nginx/00-ingress-observability-format.conf").read_text())
            (conf / "site.conf").write_text("""
server { listen 8081; server_name backend;
  location / { return 503 "upstream unavailable"; }
}
server { listen 8080; server_name fixture.test;
  access_log /legacy/access.log;
  include /etc/nginx/ingress-observability/*.conf;
  location /api/ { proxy_pass http://127.0.0.1:8081; }
  location / { return 200 "fixture body"; }
}
""")
            base = ["--network", name,
                    "--mount", f"type=bind,src={conf},dst=/etc/nginx/conf.d,readonly",
                    "--mount", f"type=bind,src={raw},dst=/legacy"]
            # Inert source is safe when the independently deployed overlay is absent.
            docker("run", "--rm", "--pull", "never", *base, "--entrypoint", "nginx", NGINX, "-t")
            front = name + "-nginx"
            mounted = base + ["--mount", f"type=bind,src={ROOT/'configs/b1/observability/b1-ingress-access.conf'},dst=/etc/nginx/ingress-observability/access.conf,readonly",
                              "--mount", f"type=bind,src={logs},dst=/var/log/nginx-ingress"]
            docker("run", "--rm", "--pull", "never", *mounted, "--entrypoint", "nginx", NGINX, "-t")
            docker("run", "-d", "--pull", "never", "--name", front, *mounted, NGINX)
            created.append(front)
            ip = ip_of(front, name)
            # Actual native request red/green: legacy access log contains raw path
            # and query; dedicated secondary log is separate, privacy-minimized.
            wait_for(lambda: request(ip, "/assets/bootstrap-B9rkr31n.css?query-secret")[0] == 200)
            assert request(ip, "/api/path-secret?query-secret") == (503, b"upstream unavailable")
            assert request(ip, "/unknown/path-secret?query-secret") == (200, b"fixture body")
            wait_for(lambda: (logs/"access.log").exists() and len((logs/"access.log").read_text().splitlines()) >= 3)
            lines = (logs/"access.log").read_text().splitlines()
            sanitized = [json.loads(l) for l in lines]
            assert any(r["route"] == "/assets/bootstrap-B9rkr31n.css" and r["status"] == "200" for r in sanitized)
            assert any(r["route"] == "/api/*" and r["status"] == "503" and r["upstream_status"] == "503" for r in sanitized)
            assert any(r["route"] == "/other" for r in sanitized)
            assert all(set(r) == {"timestamp","epoch","site","route","status","upstream_status","request_duration_seconds","upstream_duration_seconds"} for r in sanitized)
            assert all(s not in "\n".join(lines) for s in SECRETS)
            assert "query-secret" in (raw/"access.log").read_text()  # legacy unchanged
            initial = len(lines)
            col = name+"-collector"
            mounts = ["--network", name, "--add-host", f"observability-edge:{gateway}", "--user", "1000:1000",
                      "--read-only", "--cap-drop", "ALL",
                      "--mount", f"type=bind,src={ROOT/'configs/b1/observability/b1-ingress-collector.yaml'},dst=/etc/otelcol/config.yaml,readonly",
                      "--mount", f"type=bind,src={logs},dst=/logs,readonly",
                      "--mount", f"type=bind,src={state},dst=/state",
                      "--mount", f"type=bind,src={token},dst=/run/observability/edge-token,readonly"]
            docker("run","--rm","--pull","never",*mounts,COLLECTOR,"validate","--config=/etc/otelcol/config.yaml")
            docker("run","-d","--pull","never","--name",col,*mounts,COLLECTOR,"--config=/etc/otelcol/config.yaml")
            created.append(col)
            wait_for(lambda: len(records) >= initial, 30)
            def attrs(rec):
                return {a["key"]: a["value"].get("stringValue", "") for a in rec["attributes"]}
            assert len(records) == initial
            assert all(r["body"]["stringValue"] == "ingress request" for _,r in records)
            assert all(s not in json.dumps(records) for s in SECRETS)
            assert all(any(a["key"]=="service.name" and a["value"]["stringValue"]=="nginx-ingress" for a in res["attributes"]) for res,_ in records)
            assert any(attrs(r)["upstream_status"]=="503" and attrs(r)["route"]=="/api/*" for _,r in records)
            # Edge failure, persistent cursor, process restart and rotation.
            accepted.clear()
            assert request(ip, "/assets/index-CeklWdrC.js?query-secret")[0] == 200
            time.sleep(1.5)
            assert len(records) == initial
            accepted.set()
            wait_for(lambda: len(records) >= initial+1, 35)
            docker("stop", "--time", "25", col)
            (logs/"access.log").rename(logs/"access.log.1")
            (logs/"access.log").touch(mode=0o644)
            docker("kill", "--signal=USR1", front)
            time.sleep(.3)
            assert request(ip, "/assets/third-Abcdef123.js")[0] == 200
            docker("start", col)
            wait_for(lambda: len(records) >= initial+2, 35)
            time.sleep(1)
            assert len(records)==initial+2, "unexpected replay after clean restart/rotation"
            routes=collections.Counter(attrs(r)["route"] for _,r in records)
            assert routes["/assets/index-CeklWdrC.js"]==1 and routes["/assets/third-Abcdef123.js"]==1
            assert all(s not in json.dumps(records) for s in SECRETS)
            print(f"PASS: native Nginx absent/present overlay parse, original legacy log retained, {initial+2} exact sanitized authenticated OTLP records, retry/restart/rotation no duplicate; no secrets/query/IP/UA/header/body fields")
    finally:
        for c in reversed(created):
            subprocess.run(["docker","rm","-f",c],capture_output=True)
        if peer:
            peer.shutdown();peer.server_close()
        docker("network","rm",name)


if __name__ == "__main__":
    main()
