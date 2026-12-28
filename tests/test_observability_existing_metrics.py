"""Bound new native scrape targets without changing existing collectors."""
from pathlib import Path
import re
import os
import runpy
from unittest.mock import patch
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/home/observability/promscrape.yaml"


class ExistingMetricsTests(unittest.TestCase):
    def setUp(self):
        self.jobs = {x["job_name"]: x for x in yaml.safe_load(CONFIG.read_text())["scrape_configs"]}

    def test_graphql_private_bounded(self):
        job = self.jobs["graphql-b1"]
        self.assertEqual(job["static_configs"], [{"targets": ["100.122.41.16:17800"], "labels": {"service_name": "graphql", "host_name": "b1", "deployment_environment_name": "production"}}])
        self.assertLessEqual(job["sample_limit"], 2000)
        self.assertLessEqual(job["series_limit"], 2000)
        allowed = re.compile(job["metric_relabel_configs"][0]["regex"])
        for name in ["go_goroutines", "process_resident_memory_bytes", "mcp_auth_decisions_total", "mcp_user_image_claims_due", "mcp_user_image_object_deletes_total", "fileio_atomic_retained_receipts", "http_request_body_inflight_bytes"]:
            self.assertIsNotNone(allowed.fullmatch(name), name)
        for name in ["gin_requests_total", "gin_request_duration_seconds_bucket", "gin_request_size_bytes_count"]:
            self.assertIsNotNone(allowed.fullmatch(name), name)
        for name in ["gin_unknown_metric", "ramjet_queued_job_duration_seconds_count", "unexpected_new_metric"]:
            self.assertIsNone(allowed.fullmatch(name), name)

    def test_ramjet_single_private_bounded_scrape(self):
        job = self.jobs["go-ramjet-b1"]
        self.assertEqual(job["static_configs"], [{
            "targets": ["100.122.41.16:24456"],
            "labels": {"service_name": "go-ramjet", "host_name": "b1",
                       "deployment_environment_name": "production"},
        }])
        self.assertLessEqual(job["sample_limit"], 2000)
        self.assertLessEqual(job["series_limit"], 2000)
        targets = [target for scrape in self.jobs.values()
                   for group in scrape["static_configs"] for target in group["targets"]]
        self.assertEqual(targets.count("100.122.41.16:17800"), 1)
        self.assertEqual(targets.count("100.122.41.16:24456"), 1)
        allowed = re.compile(job["metric_relabel_configs"][0]["regex"])
        for name in ["go_goroutines", "gin_requests_total", "ramjet_queued_job_duration_seconds_bucket",
                     "ramjet_queued_job_duration_seconds_sum", "ramjet_queued_job_duration_seconds_count"]:
            self.assertIsNotNone(allowed.fullmatch(name), name)
        for name in ["gin_unknown_metric", "ramjet_queued_job_duration_seconds", "unexpected_new_metric"]:
            self.assertIsNone(allowed.fullmatch(name), name)
        # Shared anchored rules must resolve identically in both producer jobs.
        shared = [r for r in self.jobs["graphql-b1"]["metric_relabel_configs"]
                  if r.get("if", "").startswith('{__name__=~"gin_') or r.get("if", "").startswith('{__name__="gin_')]
        self.assertTrue(shared)
        self.assertGreaterEqual(sum(r in job["metric_relabel_configs"] for r in shared), 12)

    def test_node_exporter_private_bounded(self):
        job = self.jobs["node-home"]
        self.assertEqual(job["static_configs"], [{"targets": ["100.69.166.78:9100"], "labels": {"service_name": "node-exporter", "host_name": "home", "deployment_environment_name": "production"}}])
        self.assertLessEqual(job["sample_limit"], 2000)
        self.assertLessEqual(job["series_limit"], 2000)
        allowed = re.compile(job["metric_relabel_configs"][0]["regex"])
        for name in ["node_cpu_seconds_total", "node_memory_MemAvailable_bytes", "node_filesystem_avail_bytes", "node_disk_read_bytes_total", "node_network_receive_bytes_total", "node_scrape_collector_success"]:
            self.assertIsNotNone(allowed.fullmatch(name), name)
        for name in ["node_dmi_info", "node_network_address_assign_type", "node_disk_info", "node_uname_info", "node_network_info", "unexpected_new_metric"]:
            self.assertIsNone(allowed.fullmatch(name), name)

    def test_existing_jobs_unchanged(self):
        for name, target in [("otel-gateway", "gateway:8888"), ("victoria-metrics", "victoria-metrics:8428"), ("victoria-logs", "victoria-logs:9428"), ("victoria-traces", "victoria-traces:10428")]:
            self.assertEqual(self.jobs[name], {"job_name": name, "static_configs": [{"targets": [target]}]})
        self.assertEqual(self.jobs["go-fluentd-b1"], {"job_name": "go-fluentd-b1", "scrape_interval": "30s", "scrape_timeout": "5s", "static_configs": [{"targets": ["100.122.41.16:18088"]}], "metric_relabel_configs": [{"source_labels": ["__name__"], "regex": "gofluentd_logging_(pending_upper_bound|recovery_ready|filesystem_available_bytes|filesystem_free_inodes|admission_rejected_total|codec_admission_rejected_total|scan_budget_rejected_total|shared_budget_rejected_total)", "action": "keep"}]})


class NativeMetricsImageContract(unittest.TestCase):
    def test_default_native_image_is_exact_active_compose_image(self):
        with patch.dict(os.environ, {"VPS_VM_TEST_ROLE": "active"}):
            native = runpy.run_path(str(ROOT / "tests/native/test_bounded_app_metrics.py"))
        compose = yaml.safe_load((ROOT / "compose/home.yml").read_text())
        self.assertEqual(native["IMAGE"], compose["services"]["observability-victoria-metrics"]["image"])

    def test_hosted_runs_active_and_legacy_roles(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/compose-compatibility.yml").read_text())
        job = workflow["jobs"]["bounded-app-metrics-native"]
        self.assertEqual(set(job["strategy"]["matrix"]["vm-role"]), {"active", "legacy"})
        self.assertEqual(job["env"]["VPS_VM_TEST_ROLE"], "${{ matrix.vm-role }}")

    def test_legacy_role_stays_explicit_and_unknown_role_fails_closed(self):
        with patch.dict(os.environ, {"VPS_VM_TEST_ROLE": "legacy"}):
            native = runpy.run_path(str(ROOT / "tests/native/test_bounded_app_metrics.py"))
        self.assertEqual(native["IMAGE"], "victoriametrics/victoria-metrics:v1.132.0@sha256:6bf82afbd51dcdadf5f908d80e38c78be01232aa94f945ce93fae99daa84d0d9")
        with patch.dict(os.environ, {"VPS_VM_TEST_ROLE": "unknown"}):
            with self.assertRaisesRegex(ValueError, "Unknown VictoriaMetrics test role"):
                runpy.run_path(str(ROOT / "tests/native/test_bounded_app_metrics.py"))
