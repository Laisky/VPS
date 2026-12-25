"""Legacy Home Collector credential source and program config parity."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class LegacyCollectorVaultTests(unittest.TestCase):
    def test_frozen_config_and_service(self):
        before = yaml.safe_load((ROOT / "tests/fixtures/home-legacy-collector-config-before.yaml").read_text())
        after = yaml.safe_load((ROOT / "configs/home/observability/legacy-home-collector.yaml").read_text())
        pg = after["receivers"]["postgresql"]
        self.assertEqual(pg["username"], "${env:OTEL_POSTGRES_USERNAME}")
        self.assertEqual(pg["password"], "${env:OTEL_POSTGRES_PASSWORD}")
        pg["username"] = "fixture-pg-user"
        pg["password"] = "fixture password #literal $value"
        self.assertEqual(before, after)
        old = json.loads((ROOT / "tests/fixtures/home-legacy-collector-before.json").read_text())
        new = yaml.safe_load((ROOT / "home-docker-compose.yml").read_text())["services"]["otel-collector"]
        self.assertEqual(new.pop("env_file"), ["./configs/home/observability/legacy-collector-required.env"])
        self.assertEqual(new.pop("volumes"), [{
            "type": "bind", "source": "./configs/home/observability/legacy-home-collector.yaml",
            "target": "/etc/otel-collector-config.yaml", "read_only": True,
            "bind": {"create_host_path": False},
        }])
        self.assertEqual(old.pop("volumes"), ["/opt/configs/otel/home/otel-collector-config.yaml:/etc/otel-collector-config.yaml"])
        self.assertEqual(new, old)


    def test_resolved_env_and_unresolved_reference_guard(self):
        service = yaml.safe_load((ROOT / "home-docker-compose.yml").read_text())["services"]["otel-collector"]
        refs = {"OTEL_POSTGRES_USERNAME": "fixture-pg-user",
                "OTEL_POSTGRES_PASSWORD": "fixture password #literal $value"}
        paths = ("configs/home/observability/home-legacy-collector.env",
                 "configs/home/observability/legacy-collector-required.env",
                 "configs/home/observability/legacy-home-collector.yaml")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for path in paths:
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, target)
            (root / "compose.json").write_text(json.dumps({
                "services": {"otel-collector": service, "unrelated": {"image": "busybox:1.37.0"}},
            }))
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("VPS_OP_", "VPS_RESOLVED_")) and k not in refs}
            env["COMPOSE_DISABLE_ENV_FILE"] = "1"
            cmd = ["docker", "compose", "--project-directory", td,
                   "--project-name", "legacy-collector-contract", "-f", str(root / "compose.json")]
            direct = subprocess.run(cmd + ["--env-file", str(root / paths[0]), "--dry-run",
                                           "create", "otel-collector"], env=env,
                                    capture_output=True, text=True, timeout=60)
            self.assertNotEqual(direct.returncode, 0)
            self.assertEqual(subprocess.run(cmd + ["--dry-run", "create", "unrelated"], env=env,
                                           capture_output=True, text=True, timeout=60).returncode, 0)
            env.update({"VPS_OP_" + k: v for k, v in refs.items()})
            rendered = subprocess.run([sys.executable, str(ROOT / "scripts/vault-compose-env.py"),
                                       *cmd, "config", "--format", "json", "otel-collector"],
                                      env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(rendered.returncode, 0)
            got = json.loads(rendered.stdout)["services"]["otel-collector"]["environment"]
            self.assertEqual({k: v.replace("$$", "$") for k, v in got.items()}, refs)


if __name__ == "__main__":
    unittest.main()
