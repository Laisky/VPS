"""Synthetic independent-health tests; no firewall or boot helper is owned here."""

import json
from pathlib import Path
import unittest
from unittest.mock import call, patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/observability"))
import health_check as health


class HealthTests(unittest.TestCase):
    def setUp(self):
        for name in ("private_auth_refused", "edge_recovery_ready"):
            probe = patch.object(health, name, return_value=True)
            probe.start()
            self.addCleanup(probe.stop)

    def test_default_health_does_not_probe_retired_tls_or_require_old_ca(self):
        with patch.object(
            health, "read", return_value={"success": True, "database": "ok"}
        ), patch.object(health, "metric", side_effect=[10, 0]), patch(
            "ssl.create_default_context", side_effect=FileNotFoundError("retired-ca")
        ) as tls_context, patch.object(
            health, "private_auth_refused", return_value=True
        ) as private_auth:
            result = health.checks()
        self.assertTrue(result["passed"], result["failures"])
        self.assertEqual(private_auth.call_args_list, [
            call(health.EDGE_PRIVATE, 4319), call(health.HOME, 14328)
        ])
        tls_context.assert_not_called()
        self.assertNotIn("edge_tls_remaining_days", result["checks"])
        self.assertNotIn("home_tls_remaining_days", result["checks"])

    def test_home_down_is_failure_visible_without_notifications(self):
        def read(host, port, path):
            if host == health.HOME:
                raise OSError("synthetic-private-sentinel")
            return {"success": True}

        with patch.object(health, "read", side_effect=read):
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
            ), patch.object(health, "metric", side_effect=metric):
                result = health.checks()
            self.assertFalse(result["passed"])
            self.assertIn("app_metric_age_seconds", result["failures"])
            self.assertEqual(result["checks"]["app_metric_age_seconds"], age)

    def test_high_queue_pressure_is_failure_visible(self):
        with patch.object(
            health, "read", return_value={"success": True, "database": "ok"}
        ), patch.object(health, "metric", side_effect=[10, 0.9]):
            result = health.checks()
        self.assertEqual(result["failures"], ["home_max_queue_fraction"])

    def test_private_failures_reported(self):
        with patch.object(
            health, "read", return_value={"success": True, "database": "ok"}
        ), patch.object(
            health, "metric", side_effect=[10, 0]
        ), patch.object(
            health, "private_auth_refused", side_effect=[False, True]
        ), patch.object(health, "edge_recovery_ready", return_value=False):
            result = health.checks()
        self.assertEqual(result["failures"], ["edge_private_auth", "edge_recovery_ready"])

    def test_existing_cron_flags_are_accepted_and_private_checks_still_run(self):
        # Exercise main with the exact legacy cron arguments and the new
        # flag-free invocation. The old command must not fail after upgrade.
        for healthy in (True, False):
            for flags in ([], ["--retired-tls", "edge", "--retired-tls", "home"]):
                with self.subTest(healthy=healthy, flags=flags), patch.object(
                    sys, "argv", ["health_check.py", "--persist", *flags]
                ), patch.object(health.os, "getuid", return_value=1000), patch.object(
                    health.socket, "gethostname", return_value="b1.laisky.com"
                ), patch.object(
                    health, "read", return_value={"success": True, "database": "ok"}
                ), patch.object(
                    health, "metric", side_effect=[10, 0]
                ), patch.object(
                    health, "private_auth_refused", side_effect=[healthy, True]
                ) as auth, patch.object(health, "persist") as persist, patch(
                    "builtins.print"
                ) as output:
                    self.assertEqual(health.main(), 0 if healthy else 2)
                    self.assertEqual(auth.call_count, 2)
                    result = persist.call_args.args[0]
                    expected_failures = [] if healthy else ["edge_private_auth"]
                    self.assertEqual(result["failures"], expected_failures)
                    self.assertNotIn("edge_tls_remaining_days", result["checks"])
                    self.assertNotIn("home_tls_remaining_days", result["checks"])
                    self.assertEqual(
                        json.loads(output.call_args.args[0])["passed"], healthy
                    )
