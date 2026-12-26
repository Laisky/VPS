"""Static isolation contract; native payload/restart fixture runs separately."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class B1IngressContract(unittest.TestCase):
    def test_only_scoped_overlay_and_private_mounts(self):
        overlay = yaml.safe_load((ROOT / "compose/overlays/b1/ingress-telemetry.yml").read_text())["services"]
        self.assertEqual(set(overlay), {"nginx", "ingress-collector"})
        self.assertEqual(set(overlay["nginx"]), {"volumes"})
        self.assertEqual({m["target"] for m in overlay["nginx"]["volumes"]},
                         {"/etc/nginx/ingress-observability/access.conf", "/var/log/nginx-ingress"})
        c = overlay["ingress-collector"]
        self.assertNotIn("ports", c)
        self.assertNotIn("network_mode", c)
        self.assertTrue(c["read_only"])
        self.assertEqual(c["user"], "1000:1000")
        sources = {m["target"]: (m["source"], m.get("read_only", False)) for m in c["volumes"]}
        self.assertEqual(sources, {
            "/etc/otelcol/config.yaml": ("./configs/b1/observability/b1-ingress-collector.yaml", True),
            "/logs": ("/var/lib/vps/observability/ingress/logs", True),
            "/state": ("/var/lib/vps/observability/ingress/state", False),
            "/run/observability/edge-token": ("/var/lib/vps/credentials/observability/edge-token", True),
        })

    def test_persistence_and_authenticated_private_edge(self):
        cfg = yaml.safe_load((ROOT / "configs/b1/observability/b1-ingress-collector.yaml").read_text())
        r = cfg["receivers"]["filelog/ingress"]
        self.assertEqual(r["include"], ["/logs/access.log", "/logs/access.log.[1-7]"])
        self.assertEqual(r["storage"], "file_storage")
        self.assertTrue(r["retry_on_failure"]["enabled"])
        self.assertEqual(cfg["extensions"]["bearertokenauth"]["filename"], "/run/observability/edge-token")
        e = cfg["exporters"]["otlphttp/edge"]
        self.assertEqual(e["endpoint"], "http://observability-edge:4319")
        self.assertEqual(e["auth"]["authenticator"], "bearertokenauth")
        self.assertFalse(e["sending_queue"]["enabled"])
        f = (ROOT / "configs/b1/nginx/00-ingress-observability-format.conf").read_text()
        for forbidden in ("$request_uri", "$args", "$remote_addr", "$http_", "$request_body", "$request_method"):
            self.assertNotIn(forbidden, f)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required for full model render")
    def test_full_native_compose_model_parity(self):
        raw = (ROOT / "compose/b1.yml").read_text()
        keys = set(re.findall(r"\$\{([A-Z_a-z0-9]+)", raw))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("VPS_OP_", "VPS_RESOLVED_", "COMPOSE_"))}
        env.update({key: "synthetic-fixture" for key in keys})
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        base = ["docker", "compose", "--project-name", "ingress-contract",
                "--project-directory", str(ROOT), "-f", str(ROOT / "compose/b1.yml")]
        def render(extra):
            p = subprocess.run(base + extra + ["config", "--no-env-resolution", "--format", "json"],
                               env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, "Synthetic B1 model must render")
            return json.loads(p.stdout)
        before = render([])
        after = render(["-f", str(ROOT / "compose/overlays/b1/ingress-telemetry.yml")])
        collector = after["services"].pop("ingress-collector")
        self.assertNotIn("ports", collector)
        self.assertEqual(collector["networks"], {"default": None})
        after["services"]["nginx"]["volumes"] = [
            mount for mount in after["services"]["nginx"]["volumes"]
            if mount["target"] not in ("/etc/nginx/ingress-observability/access.conf",
                                        "/var/log/nginx-ingress")]
        self.assertEqual(before, after)
