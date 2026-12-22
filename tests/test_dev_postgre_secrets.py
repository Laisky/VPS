"""Exercise the dev PostgreSQL 1Password-to-Compose credential contract."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("POSTGRES_USER", "POSTGRES_PASSWORD")


class DevPostgreSecretsTests(unittest.TestCase):
    def setUp(self):
        self.dev = yaml.safe_load((ROOT / "dev-docker-compose.yml").read_text())
        self.envfile = ROOT / "postgre/dev.env"

    def test_reference_only_envfile_and_no_private_repo_dependency(self):
        refs = dict(line.split("=", 1) for line in self.envfile.read_text().splitlines()
                    if line and not line.startswith("#"))
        self.assertEqual(refs, {
            "POSTGRES_USER": "op://configs/vps-dev-postgre/username",
            "POSTGRES_PASSWORD": "op://configs/vps-dev-postgre/password",
        })
        service = self.dev["services"]["postgre"]
        self.assertEqual(service["env_file"], ["./postgre/required.env"])
        guard = (ROOT / "postgre/required.env").read_text()
        for key in KEYS:
            self.assertIn(f"{key}=${{{key}:?", guard)
        # Other applications remain separately configured during the migration.
        self.assertIn("env_file", self.dev["services"]["postgres"])
        self.assertIn("env_file", self.dev["services"]["artex"])

    def test_rendered_environment_matches_legacy_file_without_private_repo(self):
        # Extract the service as-is into a fresh project without /opt/configs.
        # Only test credentials are used. Nothing is started or persisted.
        service = copy.deepcopy(self.dev["services"]["postgre"])
        fixture = {"POSTGRES_USER": "fixture-user",
                   "POSTGRES_PASSWORD": "fixture-pass#word-with-spaces and $literal"}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "postgre").mkdir()
            (root / "postgre/required.env").write_bytes((ROOT / "postgre/required.env").read_bytes())
            candidate = root / "compose.json"
            baseline = root / "legacy.json"
            baseline_service = copy.deepcopy(service)
            baseline_service.pop("env_file")
            baseline_service["env_file"] = ["fixture.env"]
            (root / "fixture.env").write_text(
                "\n".join(f"{key}='{value}'" for key, value in fixture.items()) + "\n")
            for file, config in ((candidate, service), (baseline, baseline_service)):
                file.write_text(json.dumps({"services": {"postgre": config}}))

            def render(path, env):
                result = subprocess.run(
                    ["docker", "compose", "--project-name", "vps-postgre-contract",
                     "--project-directory", str(root), "--file", str(path),
                     "config", "--format", "json", "postgre"],
                    capture_output=True, text=True, env=env, timeout=30,
                )
                self.assertEqual(result.returncode, 0, "Compose fixture must render")
                return json.loads(result.stdout)["services"]["postgre"]

            clean = dict(os.environ)
            for key in (*KEYS, "COMPOSE_FILE", "COMPOSE_PROFILES"):
                clean.pop(key, None)
            clean["COMPOSE_DISABLE_ENV_FILE"] = "1"
            old = render(baseline, clean)
            new = render(candidate, dict(clean, **fixture))
            self.assertEqual(old, new)
            # Compose's canonical JSON may escape dollar signs for a later parse;
            # equality of old/new is the primary wire-format contract.
            rendered = new["environment"]
            self.assertEqual(rendered["POSTGRES_USER"], fixture["POSTGRES_USER"])
            self.assertIn(rendered["POSTGRES_PASSWORD"],
                          (fixture["POSTGRES_PASSWORD"], fixture["POSTGRES_PASSWORD"].replace("$", "$$")))
            # Missing vault injection must fail closed for the migrated service
            # while unrelated services can still be selected at runtime.
            (root / "guard.json").write_text(json.dumps({
                "services": {"postgre": service, "unrelated": {"image": "busybox:1.37.0"}},
            }))
            cmd = ["docker", "compose", "--project-name", "vps-postgre-contract",
                   "--project-directory", str(root), "--file", str(root / "guard.json"),
                   "--dry-run", "create"]
            missing = subprocess.run([*cmd, "postgre"], env=clean,
                                     capture_output=True, text=True, timeout=30)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("required", missing.stderr)
            unrelated = subprocess.run([*cmd, "unrelated"], env=clean,
                                       capture_output=True, text=True, timeout=60)
            self.assertEqual(unrelated.returncode, 0)


if __name__ == "__main__":
    unittest.main()
