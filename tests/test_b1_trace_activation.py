"""B1 native trace activation reuses the existing protected log transport."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

@unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
class TestB1TraceActivation(unittest.TestCase):
    def test_default_compose_activates_only_existing_protected_producers(self):
        path = ROOT / "compose/b1.yml"
        keys = set(re.findall(r"\$\{([A-Z_a-z0-9]+)", path.read_text()))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("VPS_OP_", "VPS_RESOLVED_", "COMPOSE_"))}
        env.update({key: "synthetic-fixture" for key in keys})
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        p = subprocess.run(
            ["docker", "compose", "--project-name", "trace-contract",
             "--project-directory", str(ROOT), "-f", str(path),
             "config", "--no-env-resolution", "--format", "json"],
            env=env, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(p.returncode, 0, "synthetic protected deployment must render")
        models = json.loads(p.stdout)["services"]
        enabled = {name for name, spec in models.items()
                   if spec.get("environment", {}).get("APP_TRACE_OTLP_ENABLED") == "true"}
        self.assertEqual(enabled, {"graphql", "go-ramjet", "accounting"})
        for name in enabled:
            spec = models[name]
            values = spec["environment"]
            self.assertEqual(values["APP_LOG_OTLP_ENDPOINT"], "http://observability-edge:4319")
            if name == "accounting":
                self.assertEqual(values["APP_LOG_OTLP_TOKEN"], "synthetic-fixture")
                self.assertNotIn("APP_LOG_OTLP_TOKEN_FILE", values)
                self.assertEqual(values["ACCOUNTING_OTEL_METRICS_ENABLED"], "false")
            else:
                self.assertEqual(values["APP_LOG_OTLP_TOKEN_FILE"], "/run/observability/edge-token")
            self.assertEqual(values["APP_LOG_OTLP_ALLOW_PRIVATE_HTTP"], "true")
            self.assertEqual(values["APP_LOG_OTLP_HOST"], "b1")
            self.assertEqual(values["APP_LOG_OTLP_ENV"], "production")
            if name == "accounting":
                continue
            mounts = [m for m in spec["volumes"] if m["target"] == "/run/observability/edge-token"]
            self.assertEqual(len(mounts), 1)
            self.assertTrue(mounts[0]["read_only"])
            self.assertEqual(mounts[0]["source"], "/var/lib/vps/credentials/observability/edge-token")
