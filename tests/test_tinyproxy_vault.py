"""Exercise B1 proxy credentials without the private configuration repository."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class TinyproxyVaultTests(unittest.TestCase):
    def test_reference_only_credentials_and_runtime_guard(self):
        fixture = {"AUTH_USER": "fixture-user", "AUTH_PASSWORD": "fixture $password #literal"}
        refs = dict(line.split("=", 1) for line in
                    (ROOT / "tinyproxy/b1.env").read_text().splitlines() if line)
        self.assertEqual(refs, {
            "AUTH_USER": "op://configs/vps-b1-tinyproxy/username",
            "AUTH_PASSWORD": "op://configs/vps-b1-tinyproxy/password",
        })
        service = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["proxy_bbt"]
        self.assertEqual(service["env_file"], ["./tinyproxy/required.env"])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tinyproxy").mkdir()
            (root / "tinyproxy/required.env").write_bytes((ROOT / "tinyproxy/required.env").read_bytes())
            legacy = copy.deepcopy(service)
            legacy["env_file"] = ["legacy.env"]
            (root / "legacy.env").write_text(
                "\n".join(f"{k}='{v}'" for k, v in fixture.items()) + "\n")
            for name, cfg in (("legacy", legacy), ("new", service)):
                (root / f"{name}.json").write_text(json.dumps({
                    "services": {"proxy_bbt": cfg, "unrelated": {"image": "busybox:1.37.0"}},
                }))
            env = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1")
            for key in (*fixture, "COMPOSE_FILE", "COMPOSE_PROFILES"):
                env.pop(key, None)

            def compose(name, *args, inject=False):
                return subprocess.run(
                    ["docker", "compose", "-p", "tinyproxy-vault-contract",
                     "-f", str(root / f"{name}.json"), *args],
                    env=dict(env, **fixture) if inject else env,
                    capture_output=True, text=True, timeout=60,
                )

            old = compose("legacy", "config", "--format", "json", "proxy_bbt")
            new = compose("new", "config", "--format", "json", "proxy_bbt", inject=True)
            self.assertEqual(old.returncode, 0)
            self.assertEqual(new.returncode, 0)
            self.assertEqual(json.loads(old.stdout)["services"]["proxy_bbt"],
                             json.loads(new.stdout)["services"]["proxy_bbt"])
            missing = compose("new", "--dry-run", "create", "proxy_bbt")
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("required", missing.stderr)
            self.assertEqual(compose("new", "--dry-run", "create", "unrelated").returncode, 0)


if __name__ == "__main__":
    unittest.main()
