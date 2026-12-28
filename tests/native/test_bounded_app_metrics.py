#!/usr/bin/env python3
"""Native VictoriaMetrics scrape/relabel regression; isolated synthetic targets only."""
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode
from urllib.request import urlopen
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/home/observability/promscrape.yaml"
def image_for_role(role):
    if role == "legacy":
        return "victoriametrics/victoria-metrics:v1.132.0@sha256:6bf82afbd51dcdadf5f908d80e38c78be01232aa94f945ce93fae99daa84d0d9"
    if role != "active":
        raise ValueError("Unknown VictoriaMetrics test role")
    compose = yaml.safe_load((ROOT / "compose/home.yml").read_text())
    image = compose["services"]["observability-victoria-metrics"]["image"]
    if not re.fullmatch(r"victoriametrics/victoria-metrics(?::[A-Za-z0-9_.-]+)?@sha256:[a-f0-9]{64}", image):
        raise ValueError("Active VictoriaMetrics image must be immutable")
    return image


IMAGE = image_for_role(os.environ.get("VPS_VM_TEST_ROLE", "active"))
JOBS = ("graphql-b1", "go-ramjet-b1")
GIN_DIMS = {"__name__", "job", "instance", "service_name", "host_name",
            "deployment_environment_name", "code", "method", "route", "host", "le"}
JOB_DIMS = {"__name__", "job", "instance", "service_name", "host_name",
            "deployment_environment_name", "task", "outcome", "le"}


def sample(name, labels, value=1):
    return name + "{" + ",".join(f"{k}={json.dumps(v)}" for k, v in labels.items()) + "} " + str(value)


def fixture(host, route, ramjet):
    counter = {"code": "200", "method": "GET", "handler": "synthetic.compiled.handler",
               "host": host, "url": route}
    duration = {"code": "200", "method": "GET", "url": route}
    lines = [
        "go_goroutines 7",
        sample("gin_requests_total", counter),
        sample("gin_requests_total", dict(counter, code="404", method="OTHER", host="other", url="unmatched")),
        sample("gin_request_duration_seconds_bucket", dict(duration, le="0.005")),
        sample("gin_request_duration_seconds_bucket", dict(duration, le="+Inf")),
        sample("gin_request_duration_seconds_count", duration),
        sample("gin_request_duration_seconds_sum", duration),
        "gin_request_size_bytes_sum 1",
        "gin_request_size_bytes_count 1",
        "gin_response_size_bytes_sum 1",
        "gin_response_size_bytes_count 1",
        # Known forbidden dimensions are rejected rather than turned into a
        # duplicated safe series. Unknown extra labels are sanitized.
        sample("gin_requests_total", dict(counter, code="201", user_id="synthetic-customer-marker")),
        sample("gin_requests_total", dict(counter, code="202", route="synthetic-forged-route")),
        sample("gin_requests_total", dict(counter, code="203", query="synthetic-query-marker")),
        sample("gin_requests_total", dict(counter, code="204", path="/synthetic-user-path")),
        sample("gin_requests_total", dict(counter, code="205", unknown_label="synthetic-extra")),
        sample("gin_requests_total", dict(counter, code="206", url="/synthetic-secret-user")),
        sample("gin_requests_total", dict(counter, code="207", host="synthetic-untrusted.invalid")),
        sample("gin_requests_total", dict(counter, code="208", method="SYNTHETIC")),
        sample("gin_requests_total", dict(counter, code="999")),
        sample("gin_request_duration_seconds_bucket", dict(duration, le="0.123456789")),
        sample("gin_request_duration_seconds_count", dict(duration, code="209", host="synthetic-untrusted.invalid")),
        sample("gin_request_size_bytes_count", {"user_id": "synthetic-customer-marker"}),
        sample("gin_unexpected_family", {"url": "/synthetic-user"}),
    ]
    if not ramjet:
        lines += [
            sample("mcp_user_image_object_deletes_total", {"path": "compensation"}),
            sample("mcp_user_image_object_deletes_total", {"path": "/synthetic-customer"}),
            sample("oneapi_rest_calls_total", {"route": "token_balance"}),
            sample("oneapi_rest_calls_total", {"route": "/synthetic-route"}),
            sample("gin_requests_total", dict(counter, code="210", url="/runtime-config.json")),
            sample("gin_requests_total", dict(counter, code="211", url="/runtime-configXjson")),
            sample("ramjet_queued_job_duration_seconds_count", {"task": "gptchat", "outcome": "success"}),
        ]
    if ramjet:
        lines += [
            sample("gin_requests_total", dict(counter, code="210", url="/gptchat/ramjet/*any")),
            sample("gin_requests_total", dict(counter, code="211", url="/gptchat/ramjet/synthetic-customer")),
        ]
        job = {"task": "gptchat", "outcome": "success"}
        lines += [
            sample("ramjet_queued_job_duration_seconds_bucket", dict(job, le="0.01")),
            sample("ramjet_queued_job_duration_seconds_bucket", dict(job, le="+Inf")),
            sample("ramjet_queued_job_duration_seconds_sum", job),
            sample("ramjet_queued_job_duration_seconds_count", job),
            sample("ramjet_queued_job_duration_seconds_count", dict(job, task="other", outcome="interrupted")),
            sample("ramjet_queued_job_duration_seconds_count", dict(job, task="synthetic-user-job")),
            sample("ramjet_queued_job_duration_seconds_count", dict(job, outcome="synthetic-error")),
            sample("ramjet_queued_job_duration_seconds_bucket", dict(job, le="0.123456789")),
            sample("ramjet_queued_job_duration_seconds_count", dict(job, task="crawler", job_id="synthetic-job-id")),
        ]
    return "\n".join(lines) + "\n"


def start_target(body):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def query(port, path, params):
    with urlopen(f"http://127.0.0.1:{port}{path}?{urlencode(params)}", timeout=2) as response:
        result = json.load(response)
    if result.get("status") != "success":
        raise RuntimeError("native VM query failed")
    return result["data"]


class NativeBoundedMetrics(unittest.TestCase):
    def test_full_config_loads_in_native_vm(self):
        subprocess.run([
            "docker", "run", "--rm", "--network", "none",
            "-v", f"{CONFIG}:/etc/test-scrape.yaml:ro", IMAGE,
            "-promscrape.config=/etc/test-scrape.yaml", "-promscrape.config.dryRun",
        ], check=True, capture_output=True, timeout=30)

    def test_real_scrape_relabel_filters_legacy_and_unknown_dimensions(self):
        targets = {
            "graphql-b1": start_target(fixture("mcp.laisky.com", "/health", False)),
            "go-ramjet-b1": start_target(fixture("chat.laisky.com", "/gptchat/deepresearch/:task_id", True)),
        }
        name = "vps-bounded-metrics-test-" + uuid.uuid4().hex[:12]
        port = free_port()
        try:
            config = yaml.safe_load(CONFIG.read_text())
            jobs = []
            for job in config["scrape_configs"]:
                if job["job_name"] in JOBS:
                    job["static_configs"][0]["targets"] = [
                        f'127.0.0.1:{targets[job["job_name"]].server_port}'
                    ]
                    job["scrape_interval"] = "1s"
                    job["scrape_timeout"] = "1s"
                    jobs.append(job)
            self.assertTrue(jobs)
            with tempfile.TemporaryDirectory() as tmp:
                conf = Path(tmp) / "scrape.yaml"
                conf.write_text(yaml.safe_dump({"global": {"scrape_interval": "1s"}, "scrape_configs": jobs}))
                # Container users may only need read access to this synthetic file.
                conf.chmod(0o644)
                subprocess.run([
                    "docker", "run", "-d", "--name", name, "--network", "host",
                    "-v", f"{conf}:/etc/test-scrape.yaml:ro", IMAGE,
                    f"-httpListenAddr=127.0.0.1:{port}", "-storageDataPath=/tmp/vm-test",
                    "-retentionPeriod=1d", "-search.latencyOffset=0s",
                    "-promscrape.config=/etc/test-scrape.yaml",
                ], check=True, capture_output=True, timeout=30)
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    try:
                        data = query(port, "/api/v1/query", {"query": 'up{job=~"graphql-b1|go-ramjet-b1"}'})
                        if len(data["result"]) == len(jobs) and all(x["value"][1] == "1" for x in data["result"]):
                            break
                    except (OSError, RuntimeError):
                        pass
                    time.sleep(1)
                else:
                    logs = subprocess.run(["docker", "logs", "--tail", "20", name], capture_output=True, text=True, timeout=5)
                    self.fail("isolated VM did not successfully scrape synthetic targets: " + logs.stderr[-1500:])
                time.sleep(2)
                series = query(port, "/api/v1/series", {
                    "match[]": '{job=~"graphql-b1|go-ramjet-b1"}',
                    "start": str(time.time() - 60),
                })
                by_job = {job: [x for x in series if x.get("job") == job] for job in JOBS}
                # Baseline fails here: it intentionally excluded Gin.
                for job in JOBS:
                    names = {x["__name__"] for x in by_job[job]}
                    self.assertIn("go_goroutines", names, job)
                    self.assertIn("gin_requests_total", names, job)
                    self.assertIn("gin_request_duration_seconds_bucket", names, job)
                    self.assertIn("gin_request_duration_seconds_count", names, job)
                    self.assertIn("gin_request_duration_seconds_sum", names, job)
                    for metric in ("gin_request_size_bytes_count", "gin_request_size_bytes_sum",
                                   "gin_response_size_bytes_count", "gin_response_size_bytes_sum"):
                        self.assertIn(metric, names)
                    self.assertNotIn("gin_unexpected_family", names)
                    counters = [x for x in by_job[job] if x["__name__"] == "gin_requests_total"]
                    self.assertEqual({x["code"] for x in counters}, {"200", "404", "205", "210"})
                    expected_routes = ({"unmatched", "/health", "/runtime-config.json"} if job == "graphql-b1"
                                       else {"unmatched", "/gptchat/deepresearch/:task_id", "/gptchat/ramjet/*any"})
                    self.assertEqual({x["route"] for x in counters}, expected_routes)
                    for x in by_job[job]:
                        if x["__name__"].startswith("gin_"):
                            self.assertLessEqual(set(x), GIN_DIMS)
                            self.assertNotIn("synthetic-", json.dumps(x))
                            self.assertNotEqual(x.get("le"), "0.123456789")
                retained = query(port, "/api/v1/query", {
                    "query": 'scrape_samples_post_metric_relabeling{job=~"graphql-b1|go-ramjet-b1"}'
                })
                counts = {x["metric"]["job"]: int(float(x["value"][1]))
                          for x in retained["result"]}
                # Verify the actual scraper dropped invalid duplicate samples,
                # not merely erased sensitive labels and collided with a safe
                # series in storage.
                self.assertEqual(counts, {"graphql-b1": 15, "go-ramjet-b1": 18})
                for job in JOBS:
                    duration = [x for x in by_job[job] if x["__name__"].startswith("gin_request_duration_seconds_")]
                    self.assertEqual({x["code"] for x in duration}, {"200"})
                    self.assertEqual({x["le"] for x in duration if "le" in x}, {"0.005", "+Inf"})
                graphql = by_job["graphql-b1"]
                self.assertEqual({x.get("path") for x in graphql if x["__name__"] == "mcp_user_image_object_deletes_total"}, {"compensation"})
                self.assertEqual({x.get("route") for x in graphql if x["__name__"] == "oneapi_rest_calls_total"}, {"token_balance"})
                self.assertFalse(any(x["__name__"].startswith("ramjet_queued_job_duration_seconds_") for x in graphql))
                jobs_seen = [x for x in by_job["go-ramjet-b1"] if x["__name__"].startswith("ramjet_queued_job_duration_seconds_")]
                self.assertEqual({x["task"] for x in jobs_seen}, {"gptchat", "other"})
                self.assertEqual({x["outcome"] for x in jobs_seen}, {"success", "interrupted"})
                self.assertTrue(any(x["__name__"].endswith("_bucket") for x in jobs_seen))
                for x in jobs_seen:
                    self.assertLessEqual(set(x), JOB_DIMS)
                    self.assertNotIn("synthetic-", json.dumps(x))
                    self.assertNotEqual(x.get("le"), "0.123456789")
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)
            for server in targets.values():
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
