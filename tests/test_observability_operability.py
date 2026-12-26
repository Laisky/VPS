"""Synthetic independent-health tests; no firewall or boot helper is owned here."""

import os
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/observability"))
import health_check as health
import health_network


class HealthTests(unittest.TestCase):
    def test_shared_fixed_role_network_validation(self):
        self.assertEqual(health_network.served_address("edge","observability-qualification"),"100.122.41.16")
        self.assertEqual(health_network.served_address("gateway","vps"),"100.69.166.78")
        with self.assertRaises(ValueError): health_network.served_address("edge","vps")
        with self.assertRaises(ValueError): health_network.served_address("edge","unknown")

    def setUp(self):
        self.expiry = patch.object(
            health, "served_address", return_value="100.122.41.16"
        )
        self.expiry.start()
        for name in ("private_auth_refused", "edge_recovery_ready"):
            probe = patch.object(health, name, return_value=True)
            probe.start()
            self.addCleanup(probe.stop)
        self.addCleanup(self.expiry.stop)

    def test_edge_tls_probe_uses_tailscale_address_and_preserves_failure_visibility(
        self,
    ):
        with patch.object(
            health, "read", return_value={"success": True, "database": "ok"}
        ), patch.object(health, "metric", side_effect=[10, 0]), patch.object(
            health, "tls", return_value=80
        ) as tls_probe:
            self.assertTrue(health.checks()["passed"])
        tls_probe.assert_any_call("100.122.41.16", 14319, "b1.snake-carp.ts.net")
        with patch.object(
            health, "served_address", side_effect=ValueError("private sentinel")
        ), patch.object(
            health, "read", return_value={"success": True, "database": "ok"}
        ), patch.object(
            health, "metric", side_effect=[10, 0]
        ), patch.object(
            health, "tls", return_value=80
        ):
            result = health.checks()
        self.assertIsNone(result["checks"]["edge_tls_remaining_days"])
        self.assertIn("edge_tls_remaining_days", result["failures"])
        self.assertNotIn("private sentinel", json.dumps(result))

    def test_home_down_is_failure_visible_without_notifications(self):
        def read(host, port, path):
            if host == health.HOME:
                raise OSError("synthetic-private-sentinel")
            return {"success": True}

        with patch.object(health, "read", side_effect=read), patch.object(
            health, "tls", return_value=80
        ):
            result = health.checks()
        self.assertFalse(result["passed"])
        self.assertIn("home_grafana_database", result["failures"])
        self.assertNotIn("synthetic-private-sentinel", json.dumps(result))

    def test_stale_or_missing_metrics_do_not_become_zero(self):
        for age in (181, None):

            def metric(q):
                if "time()-" in q:
                    if age is None:
                        raise ValueError("sentinel")
                    return age
                return 0

            with patch.object(
                health, "read", return_value={"success": True, "database": "ok"}
            ), patch.object(health, "tls", return_value=80), patch.object(
                health, "metric", side_effect=metric
            ):
                result = health.checks()
            self.assertFalse(result["passed"])
            self.assertIn("app_metric_age_seconds", result["failures"])
            self.assertEqual(result["checks"]["app_metric_age_seconds"], age)

    def test_high_queue_pressure_is_failure_visible(self):
        with patch.object(
            health, "read", return_value={"success": True, "database": "ok"}
        ), patch.object(health, "tls", return_value=80), patch.object(
            health, "metric", side_effect=[10, 0.9]
        ):
            result = health.checks()
        self.assertEqual(result["failures"], ["home_max_queue_fraction"])

    def test_private_failures_reported(self):
        with patch.object(health, "read", return_value={"success": True, "database": "ok"}), patch.object(health, "metric", side_effect=[10, 0]), patch.object(health, "tls", return_value=80), patch.object(health, "private_auth_refused", side_effect=[False, True]), patch.object(health, "edge_recovery_ready", return_value=False):
            result = health.checks()
        self.assertEqual(result["failures"], ["edge_private_auth", "edge_recovery_ready"])

    def test_independent_retirement_preserves_private_health_and_remaining_tls_probe(self):
        for retired, expected_port in ((["edge"], 14318), (["home"], 14319), (["edge","home"], None)):
            with self.subTest(retired=retired), patch.object(
                health, "read", return_value={"success": True, "database": "ok"}
            ), patch.object(health, "metric", side_effect=[10, 0]), patch.object(
                health, "tls", return_value=80
            ) as tls_probe, patch.object(health, "private_auth_refused", return_value=True) as auth:
                result=health.checks(retired_tls=retired)
                self.assertTrue(result["passed"])
                self.assertEqual(auth.call_count,2)
                self.assertEqual([c.args[1] for c in tls_probe.call_args_list], [] if expected_port is None else [expected_port])
                for role in retired:
                    self.assertNotIn(role+"_tls_remaining_days",result["checks"])
    def test_retired_tls_does_not_skip_private_failure(self):
        with patch.object(health, "read", return_value={"success": True, "database": "ok"}), patch.object(
            health, "metric", side_effect=[10, 0]), patch.object(health, "tls") as tls_probe, patch.object(
            health,"private_auth_refused",side_effect=[False,True]
        ):
            result=health.checks(retired_tls=["edge","home"])
        self.assertFalse(result["passed"])
        self.assertIn("edge_private_auth",result["failures"])
        tls_probe.assert_not_called()
