"""Static isolation contract; native payload/restart fixture runs separately."""
from pathlib import Path
import json
import configparser
import os
import re
import shutil
import subprocess
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class B1IngressContract(unittest.TestCase):
    def test_default_compose_has_scoped_ingress_and_private_mounts(self):
        services = yaml.safe_load((ROOT / "compose/b1.yml").read_text())["services"]
        self.assertTrue("ingress-collector" in services, "routine B1 up must retain ingress telemetry")
        self.assertFalse((ROOT / "compose/overlays/b1/ingress-telemetry.yml").exists())
        added = {m["target"]: (m["source"], m.get("read_only", False), m["bind"]["create_host_path"])
                 for m in services["nginx"]["volumes"] if isinstance(m, dict)
                 and m["target"] in {"/etc/nginx/ingress-observability/access.conf", "/var/log/nginx-ingress"}}
        self.assertEqual(added, {
            "/etc/nginx/ingress-observability/access.conf": ("./configs/b1/observability/b1-ingress-access.conf", True, False),
            "/var/log/nginx-ingress": ("/var/lib/vps/observability/ingress/logs", False, False),
        })
        c = services["ingress-collector"]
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

    def test_dedicated_hourly_logrotate(self):
        config = ROOT / "configs/b1/observability"
        service = configparser.ConfigParser()
        timer = configparser.ConfigParser()
        self.assertTrue(service.read(config / "vps-ingress-logrotate.service"))
        self.assertTrue(timer.read(config / "vps-ingress-logrotate.timer"))
        self.assertEqual(timer["Timer"]["OnCalendar"], "hourly")
        self.assertEqual(timer["Timer"]["Unit"], "vps-ingress-logrotate.service")
        self.assertEqual(timer["Timer"]["Persistent"], "true")
        self.assertEqual(timer["Install"]["WantedBy"], "timers.target")
        self.assertEqual(service["Service"]["Type"], "oneshot")
        self.assertEqual(service["Service"]["ExecStart"].split(), [
            "/usr/sbin/logrotate", "--state",
            "/var/lib/vps/observability/ingress/logrotate.status",
            "/home/laisky/repo/VPS/configs/b1/observability/b1-ingress.logrotate",
        ])
        self.assertNotIn("/etc/logrotate.d", service["Service"]["ExecStart"])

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
    def test_default_native_compose_model_includes_ingress(self):
        raw = (ROOT / "compose/b1.yml").read_text()
        keys = set(re.findall(r"\$\{([A-Z_a-z0-9]+)", raw))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("VPS_OP_", "VPS_RESOLVED_", "COMPOSE_"))}
        env.update({key: "synthetic-fixture" for key in keys})
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        args = ["docker", "compose", "--project-name", "ingress-contract",
                "--project-directory", str(ROOT), "-f", str(ROOT / "compose/b1.yml"),
                "config", "--no-env-resolution", "--format", "json"]
        p = subprocess.run(args, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, "Synthetic B1 model must render")
        services = json.loads(p.stdout)["services"]
        self.assertTrue("ingress-collector" in services, "canonical model omits ingress collector")
        collector = services["ingress-collector"]
        self.assertNotIn("ports", collector)
        self.assertEqual(collector["networks"], {"default": None})
        self.assertEqual({m["target"] for m in services["nginx"]["volumes"]}
                         & {"/etc/nginx/ingress-observability/access.conf", "/var/log/nginx-ingress"},
                         {"/etc/nginx/ingress-observability/access.conf", "/var/log/nginx-ingress"})
