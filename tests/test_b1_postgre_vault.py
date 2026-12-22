"""Check B1 PostgreSQL uses only a vault-backed, fail-closed environment."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class B1PostgreVaultTests(unittest.TestCase):
    def test_reference_only_and_selected_service_guard(self):
        refs = dict(line.split("=", 1) for line in
                    (ROOT / "postgre/b1.env").read_text().splitlines() if line)
        self.assertEqual(refs, {
            "POSTGRES_USER": "op://configs/Database/postgre-b1/user",
            "POSTGRES_PASSWORD": "op://configs/Database/postgre-b1/password",
        })
        source = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["postgre"]
        self.assertEqual(source["env_file"], ["./postgre/required.env"])
        fixture = {"POSTGRES_USER": "fixture-user",
                   "POSTGRES_PASSWORD": "fixture password $value #literal"}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "postgre").mkdir()
            (root / "postgre/required.env").write_bytes(
                (ROOT / "postgre/required.env").read_bytes())
            legacy = copy.deepcopy(source)
            legacy["env_file"] = ["legacy.env"]
            (root / "legacy.env").write_text(
                "\n".join(f"{key}='{value}'" for key, value in fixture.items()) + "\n")
            for name, service in (("legacy", legacy), ("new", source)):
                (root / f"{name}.json").write_text(json.dumps({
                    "services": {"postgre": service, "unrelated": {"image": "busybox:1.37.0"}},
                }))
            env = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1")
            for key in (*fixture, "COMPOSE_FILE", "COMPOSE_PROFILES"):
                env.pop(key, None)

            def compose(name, *args, injected=False):
                return subprocess.run(
                    ["docker", "compose", "-p", "b1-postgre-vault-contract",
                     "-f", str(root / f"{name}.json"), *args],
                    env=dict(env, **fixture) if injected else env,
                    capture_output=True, text=True, timeout=60)

            old = compose("legacy", "config", "--format", "json", "postgre")
            new = compose("new", "config", "--format", "json", "postgre", injected=True)
            self.assertEqual(old.returncode, 0)
            self.assertEqual(new.returncode, 0)
            self.assertEqual(json.loads(old.stdout)["services"]["postgre"],
                             json.loads(new.stdout)["services"]["postgre"])
            missing = compose("new", "--dry-run", "create", "postgre")
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("required", missing.stderr)
            self.assertEqual(compose("new", "--dry-run", "create", "unrelated").returncode, 0)


if __name__ == "__main__":
    unittest.main()
