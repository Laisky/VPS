"""Dormant ARTEX secret and persistent state contract; synthetic values only."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import stat
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("materializer", ROOT / "scripts/vps-materialize.py")
materializer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(materializer)

class ArtexVaultTests(unittest.TestCase):
    def test_canonical_sources_and_single_dedicated_db_tuple(self):
        services = yaml.safe_load((ROOT / "compose/dev.yml").read_text())["services"]
        for service in (services["postgres"], services["artex"]):
            self.assertNotIn("/opt/configs", json.dumps(service))
        refs = dict(line.split("=", 1) for line in (ROOT / "configs/dev/artex/credentials.env").read_text().splitlines() if line and not line.startswith("#"))
        native = json.loads((ROOT / "configs/dev/artex/config.json").read_text())
        for field, key in (("dbname", "DB_NAME"), ("user", "DB_USER"), ("password", "DB_PASSWORD")):
            self.assertEqual(native["database"][field], refs["VPS_OP_ARTEX_" + key])
        self.assertIn("configs/dev/artex/credentials.env", (ROOT / "configs/dev/env-files.txt").read_text())
        self.assertEqual(services["postgres"]["volumes"], ["artex-pgdata:/var/lib/postgresql/data"])
        data = next(m for m in services["artex"]["volumes"] if isinstance(m, dict) and m["target"] == "/app/data")
        self.assertEqual(data["source"], "/var/lib/artex/data")
        self.assertFalse(data["bind"]["create_host_path"])

    def test_native_materializer_exact_jwt_and_typed_json(self):
        manifest = json.loads((ROOT / "configs/dev/files.json").read_text())
        values = {
            "op://configs/postgresql-dev-artex/db-name": b"db-fixture",
            "op://configs/postgresql-dev-artex/username": b"fixture-user",
            "op://configs/postgresql-dev-artex/password": b"p$ with # and \"quotes\"",
            "op://configs/vps-dev-artex/jwt-key": b"synthetic-signing-key-32bytes!!!",
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "keys"
            self.assertEqual(materializer.materialize(manifest, root, values.__getitem__, ROOT / "configs"), 2)
            cfg = json.loads((root / "artex/config.json").read_text())
            self.assertEqual(cfg["database"]["password"], values["op://configs/postgresql-dev-artex/password"].decode())
            self.assertEqual(cfg["database"]["port"], 5432)
            self.assertEqual((root / "artex/jwt.key").read_bytes(), values["op://configs/vps-dev-artex/jwt-key"])
            for name in ("config.json", "jwt.key"):
                self.assertEqual(stat.S_IMODE((root / "artex" / name).stat().st_mode), 0o600)
            self.assertEqual(materializer.materialize(manifest, root, values.__getitem__, ROOT / "configs"), 0)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
    def test_native_env_equivalence_and_missing_credentials(self):
        source = yaml.safe_load((ROOT / "compose/dev.yml").read_text())
        old = {k: source[k] for k in ("networks", "volumes")}
        new = {k: source[k] for k in ("networks", "volumes")}
        import copy
        new["services"] = {name: copy.deepcopy(source["services"][name]) for name in ("postgres", "artex")}
        old["services"] = copy.deepcopy(new["services"])
        db = {"POSTGRES_DB": "fixture-db", "POSTGRES_USER": "fixture-user",
              "POSTGRES_PASSWORD": "p$literal #hash"}
        app = {"ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "fixture-key",
               "ARTEX_LLM_BASE_URL": "https://example.invalid/v1", "ARTEX_LLM_MODEL": "fixture-model",
               "ARTEX_LLM_PROVIDER": "openai", "ARTEX_LLM_PROXY": ""}
        inputs = {"DB_NAME": db["POSTGRES_DB"], "DB_USER": db["POSTGRES_USER"],
                  "DB_PASSWORD": db["POSTGRES_PASSWORD"], "OPENAI_API_KEY": app["OPENAI_API_KEY"],
                  "LLM_BASE_URL": app["ARTEX_LLM_BASE_URL"], "LLM_MODEL": app["ARTEX_LLM_MODEL"],
                  "LLM_PROVIDER": app["ARTEX_LLM_PROVIDER"]}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name, values in (("postgres", db), ("artex", app)):
                cfg = old["services"][name]
                cfg["environment"] = {key: value for key, value in cfg["environment"].items() if key not in values}
                cfg["env_file"] = [{"path": name + ".env", "format": "raw"}]
                (root / (name + ".env")).write_text("\n".join(key + "=" + value for key, value in values.items()) + "\n")
            for name, model in (("old", old), ("new", new)):
                (root / (name + ".json")).write_text(json.dumps(model))
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
            env["COMPOSE_DISABLE_ENV_FILE"] = "1"
            def render(name, injected=False):
                cmd = ["docker", "compose", "-p", "artex-vault-contract", "--project-directory", str(root),
                       "-f", str(root / (name + ".json")), "config", "--format", "json"]
                child = dict(env)
                if injected:
                    child.update({"VPS_OP_ARTEX_" + key: value for key, value in inputs.items()})
                    cmd = [sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *cmd]
                return subprocess.run(cmd, env=child, capture_output=True, text=True, timeout=60)
            before, after = render("old"), render("new", True)
            self.assertEqual(before.returncode, 0, "Historical raw env fixture must render")
            self.assertEqual(after.returncode, 0, "Vault env fixture must render")
            for name in ("postgres", "artex"):
                self.assertEqual(json.loads(before.stdout)["services"][name]["environment"],
                                 json.loads(after.stdout)["services"][name]["environment"])
            self.assertNotEqual(render("new").returncode, 0, "Missing vault inputs must fail closed")
