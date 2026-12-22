"""B1 Glider vault migration preserves all native service topology."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("glider",)
HELD = ("glider-isp", "glider-sg", "glider-warp")


class B1GliderVaultTests(unittest.TestCase):
    def test_frozen_services(self):
        before = json.loads((ROOT / "tests/fixtures/b1-glider-before.json").read_text())
        after = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]
        refs = dict(line.split("=", 1) for line in (ROOT / "glider/b1.env").read_text().splitlines())
        self.assertEqual(len(set(refs.values())), len(NAMES))
        for name in HELD:
            self.assertEqual(after[name], before[name], "unqualified proxy must remain unchanged")
        for name in NAMES:
            with self.subTest(name=name):
                old, new = dict(before[name]), dict(after[name])
                self.assertEqual(old.pop("image"), "ppcelery/glider:latest")
                self.assertEqual(new.pop("image"), "ppcelery/glider:0.16.3-vault.1")
                self.assertEqual(old.pop("volumes"), [f"/opt/configs/glider/b1/{name}.conf:/app/glider.conf:ro"])
                self.assertEqual(new.pop("tmpfs"), ["/run/glider:rw,noexec,nosuid,mode=0700"])
                self.assertEqual(new.pop("env_file"), [f"./glider/b1-{name}-required.env"])
                self.assertEqual(old, new)
                field = "GLIDER_B1_" + name.upper().replace("-", "_") + "_CONFIG"
                self.assertTrue(refs["VPS_OP_" + field].startswith("op://configs/"))
                self.assertIn("${VPS_RESOLVED_" + field + ":?", (ROOT / f"glider/b1-{name}-required.env").read_text())

    def test_selected_config_never_crosses_instances_or_accepts_literal_refs(self):
        all_services = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "glider").mkdir()
            for name in NAMES:
                shutil.copyfile(ROOT / f"glider/b1-{name}-required.env", root / f"glider/b1-{name}-required.env")
            shutil.copyfile(ROOT / "glider/b1.env", root / "glider/b1.env")
            (root / "compose.json").write_text(json.dumps({"services": {name: all_services[name] for name in NAMES}}))
            env = {k: v for k, v in os.environ.items() if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
            env["COMPOSE_DISABLE_ENV_FILE"] = "1"
            cmd = ["docker", "compose", "--project-directory", td, "-f", str(root / "compose.json")]
            direct = subprocess.run(cmd + ["--env-file", str(root / "glider/b1.env"),
                                           "--dry-run", "create", "glider"], env=env, capture_output=True, text=True)
            self.assertNotEqual(direct.returncode, 0)
            expected = {}
            for name in NAMES:
                value = f"# fixture {name} literal $value\nlisten=http://:1234\n"
                expected[name] = value
                env["VPS_OP_GLIDER_B1_" + name.upper().replace("-", "_") + "_CONFIG"] = value
            q = subprocess.run([sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *cmd,
                                "config", "--format", "json"], env=env, capture_output=True, text=True)
            self.assertEqual(q.returncode, 0)
            services = json.loads(q.stdout)["services"]
            for name in NAMES:
                self.assertEqual(services[name]["environment"], {
                    "GLIDER_CONFIG": expected[name].replace("$", "$$"),
                })


if __name__ == "__main__":
    unittest.main()
