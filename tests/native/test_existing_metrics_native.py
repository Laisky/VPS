"""Opt-in exact VictoriaMetrics scrape, filtering, and target recovery behavior."""
import http.server
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "victoriametrics/victoria-metrics@sha256:5eff7af5341e401471002f58d106d399e614a62f3d240f2dbc21901e49eed5dd"
PAYLOADS = {
    "/graphql": b"""go_goroutines 12
mcp_auth_decisions_total{result="accepted"} 3
mcp_user_image_object_deletes_total{path="reconciler",result="deleted"} 4
mcp_user_image_object_deletes_total{path="/synthetic-secret-path",result="deleted"} 5
oneapi_rest_calls_total{route="token_balance"} 6
oneapi_rest_calls_total{route="/synthetic-user-route"} 7
gin_requests_total{url="/synthetic-secret-url"} 8
go_goroutines{user_id="synthetic-user-id"} 9
""",
    "/node": b"""node_cpu_seconds_total{cpu="0",mode="idle"} 10
node_memory_MemAvailable_bytes 3123
node_filesystem_avail_bytes{device="/dev/mock",fstype="ext4",mountpoint="/"} 1234
node_dmi_info{serial="synthetic-secret-serial"} 1
node_cpu_seconds_total{cpu="1",mode="idle",serial="synthetic-secret-serial"} 7
""",
}


@unittest.skipUnless(os.getenv("VPS_RUN_NATIVE_METRICS") == "1", "opt-in Docker regression")
class TestNativeMetrics(unittest.TestCase):
    def test_scrape_privacy_and_recovery(self):
        state = {"/graphql": True, "/node": True}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if not state.get(self.path):
                    self.send_error(503)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4")
                self.end_headers()
                self.wfile.write(PAYLOADS[self.path])

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        name = "vps-metrics-test-" + uuid.uuid4().hex[:10]
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            vm_port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{vm_port}"

        def query(expr):
            args = urllib.parse.urlencode({"query": expr, "nocache": "1"})
            with urllib.request.urlopen(base + "/api/v1/query?" + args, timeout=2) as r:
                return json.load(r)["data"]["result"]

        def wait(expr, expected):
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                try:
                    rows = query(expr)
                    if rows and float(rows[0]["value"][1]) == expected:
                        return rows
                except (OSError, ValueError, KeyError):
                    pass
                time.sleep(.3)
            self.fail(f"Timed out: {expr} expected {expected}")

        try:
            with tempfile.TemporaryDirectory(prefix="vps-native-metrics-") as tmp:
                config = yaml.safe_load((ROOT / "configs/home/observability/promscrape.yaml").read_text())
                jobs = [x for x in config["scrape_configs"] if x["job_name"] in {"graphql-b1", "node-home"}]
                self.assertEqual(len(jobs), 2)
                for job in jobs:
                    job["static_configs"][0]["targets"] = [f"127.0.0.1:{server.server_port}"]
                    job["metrics_path"] = "/graphql" if job["job_name"] == "graphql-b1" else "/node"
                    job["scrape_interval"] = "1s"
                    job["scrape_timeout"] = "800ms"
                cfg = Path(tmp) / "scrape.yml"
                initial = yaml.safe_dump({"scrape_configs": jobs[:1]}).encode()
                expanded = yaml.safe_dump({"scrape_configs": jobs}).encode()
                cfg.write_bytes(initial)
                subprocess.run(["docker", "run", "-d", "--rm", "--pull", "never", "--network", "host", "--name", name, "-v", f"{cfg}:/scrape.yml:ro", "--tmpfs", "/storage", IMAGE, f"-httpListenAddr=127.0.0.1:{vm_port}", "-storageDataPath=/storage", "-promscrape.config=/scrape.yml", "-retentionPeriod=1d", "-search.latencyOffset=0s"], check=True, stdout=subprocess.DEVNULL)
                wait('up{job="graphql-b1"}', 1)
                self.assertEqual(query('up{job="node-home"}'), [])
                # Actual file bind follows its inode, not an atomic replacement
                # of the pathname. Hold the original inode, simulate checkout,
                # and prove the stale config does not gain the second target.
                original_inode = cfg.stat().st_ino
                retained = cfg.with_suffix(".retained")
                replacement = cfg.with_suffix(".candidate")
                os.link(cfg, retained)
                replacement.write_bytes(expanded)
                os.replace(replacement, cfg)
                self.assertNotEqual(cfg.stat().st_ino, original_inode)
                subprocess.run(["docker", "kill", "--signal", "HUP", name],
                               check=True, stdout=subprocess.DEVNULL)
                time.sleep(2.2)
                self.assertEqual(query('up{job="node-home"}'), [])
                # No periodic config reloader is enabled. Update the mounted
                # inode with complete validated bytes before signaling reload,
                # then restore the canonical pathname to that same inode.
                with retained.open("r+b") as file:
                    file.write(expanded)
                    file.truncate()
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(retained, cfg)
                self.assertEqual(cfg.stat().st_ino, original_inode)
                self.assertEqual(cfg.read_bytes(), expanded)
                subprocess.run(["docker", "kill", "--signal", "HUP", name],
                               check=True, stdout=subprocess.DEVNULL)
                wait('up{job="graphql-b1"}', 1)
                wait('up{job="node-home"}', 1)
                wait('go_goroutines{service_name="graphql",host_name="b1"}', 12)
                wait('node_memory_MemAvailable_bytes{service_name="node-exporter",host_name="home"}', 3123)
                wait('mcp_user_image_object_deletes_total{path="reconciler"}', 4)
                wait('oneapi_rest_calls_total{route="token_balance"}', 6)
                self.assertEqual(query('gin_requests_total'), [])
                self.assertEqual(query('node_dmi_info'), [])
                self.assertEqual(query('go_goroutines{user_id!=""}'), [])
                self.assertEqual(query('mcp_user_image_object_deletes_total{path="/synthetic-secret-path"}'), [])
                self.assertEqual(query('oneapi_rest_calls_total{route="/synthetic-user-route"}'), [])
                self.assertEqual(query('node_cpu_seconds_total{serial!=""}'), [])
                state["/node"] = False
                wait('up{job="node-home"}', 0)
                state["/node"] = True
                wait('up{job="node-home"}', 1)
                # Recovery can restore the previous complete bytes and reload
                # the same VM process; existing job remains accessible.
                with cfg.open("r+b") as file:
                    file.write(initial)
                    file.truncate()
                    file.flush()
                    os.fsync(file.fileno())
                subprocess.run(["docker", "kill", "--signal", "HUP", name],
                               check=True, stdout=subprocess.DEVNULL)
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    with urllib.request.urlopen(base + "/api/v1/targets", timeout=2) as response:
                        active = {t["labels"]["job"] for t in json.load(response)["data"]["activeTargets"]}
                    if active == {"graphql-b1"}:
                        break
                    time.sleep(.3)
                self.assertEqual(active, {"graphql-b1"})
                wait('up{job="graphql-b1"}', 1)
        finally:
            subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            server.shutdown()
            thread.join()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
