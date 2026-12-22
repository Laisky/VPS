"""Home Python Ramjet frozen service and vault-backed environment contract."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
SERVICE = "ramjet"
REFS = "ramjet/home-python.env"
REQUIRED = "ramjet/home-python-required.env"
PREFIX = "RAMJET_PYTHON_"
EXPECTED_KEYS = {
    "SETTINGS_JSON",
    "AWS_ACCESS_KEY", "AWS_SECRET_KEY", "MONGO_ADMIN_PASSWD", "MONGO_PASSWD",
    "OPENAI_TOKEN", "S3_SECRET", "SECRET_KEY", "TENCENT_CLOUD_SECRET_KEY",
    "TWITTER_ACCESS_TOKEN", "TWITTER_ACCESS_TOKEN_SECRET", "TWITTER_BEARER_TOKEN",
    "TWITTER_CLIENT_SECRET", "TWITTER_CONSUMER_SECRET", "AZURE_SPEECH_KEY",
    "S3_KEY", "MONGO_HOST", "MONGO_PORT", "MONGO_DB", "MONGO_USER",
    "MONGO_ADMIN_USER", "AKORD_APIKEYS", "TENCENT_CLOUD_SECRET_ID",
    "TENCENT_CLOUD_UID", "TENCENT_CLOUD_SIGNATURE", "TWITTER_CONSUMER_KEY",
    "TWITTER_CLIENT_ID",
}


def read_env(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines()
                if line and not line.startswith("#"))


class HomePythonRamjetTests(unittest.TestCase):
    def test_frozen_service_contract(self):
        service = yaml.safe_load((ROOT / "home-docker-compose.yml").read_text())["services"][SERVICE]
        old = json.loads((ROOT / "tests/fixtures/home-python-ramjet-before.json").read_text())
        self.assertEqual(service.pop("env_file"), ["./" + REQUIRED])
        old["volumes"].remove("/opt/configs/ramjet/prd.py:/app/ramjet/settings/prd.py:ro")
        # Entire service model matches, including exact index mount, published
        # port, command, replica count and logging/restart policy.
        self.assertEqual(service, old)
        self.assertEqual(service["volumes"], ["/home/laisky/data/langchain/index-azure:/var/lib/openai/index"])
        manifests = (ROOT / "compose-env/home.txt").read_text().splitlines()
        self.assertEqual(manifests.count(REFS), 1)

    def test_reference_and_required_names(self):
        refs = read_env(ROOT / REFS)
        self.assertEqual(set(refs), {"VPS_OP_" + PREFIX + key for key in EXPECTED_KEYS})
        self.assertTrue(all(value.startswith("op://configs/") for value in refs.values()))
        required = read_env(ROOT / REQUIRED)
        self.assertEqual(required.pop("RAMJET_CONFIG_MODE"), "env")
        self.assertEqual(set(required), {
            "RAMJET_SETTINGS_JSON" if key == "SETTINGS_JSON" else "RAMJET_VALUE_" + key
            for key in EXPECTED_KEYS
        })
        for key in EXPECTED_KEYS:
            name = "RAMJET_SETTINGS_JSON" if key == "SETTINGS_JSON" else "RAMJET_VALUE_" + key
            self.assertTrue(required[name].startswith(chr(36) + "{VPS_RESOLVED_" + PREFIX + key + ":?"))

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
    def test_resolved_environment_and_direct_op_refusal(self):
        # Only synthetic values; no real credentials or actual data mounts
        # are involved. Create but never run a disposable no-network container.
        values = {key: 'fixture-$"quote" # hash 尾\n' for key in EXPECTED_KEYS}
        values["SETTINGS_JSON"] = '{"user":"$literal","items":["尾","line\\nnext"]}'
        values["MONGO_PORT"] = "27017"
        values["AKORD_APIKEYS"] = '["a","b"]'
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        expected = {"RAMJET_CONFIG_MODE": "env", **{
            "RAMJET_SETTINGS_JSON" if key == "SETTINGS_JSON" else "RAMJET_VALUE_" + key: value
            for key, value in values.items()
        }}
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            for relative in [REFS, REQUIRED]:
                target = temp / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
            (temp / "compose.json").write_text(json.dumps({"services": {
                SERVICE: {"image": "ppcelery/ramjet:latest",
                          "env_file": ["./" + REQUIRED], "network_mode": "none"},
                "unrelated": {"image": "ppcelery/ramjet:latest"}
            }}))
            project = "ramjet-vault-" + uuid.uuid4().hex[:10]
            base = ["docker", "compose", "--project-name", project,
                    "--project-directory", str(temp), "--file", str(temp / "compose.json")]

            def run(args, injected=False, direct=False):
                command = base + (["--env-file", str(temp / REFS)] if direct else []) + args
                child = env.copy()
                if injected:
                    child.update({"VPS_OP_" + PREFIX + key: value for key, value in values.items()})
                    command = [sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *command]
                return subprocess.run(command, env=child, capture_output=True, text=True, timeout=60)

            self.assertNotEqual(run(["--dry-run", "create", SERVICE], direct=True).returncode, 0)
            self.assertNotEqual(run(["--dry-run", "create", SERVICE]).returncode, 0)
            self.assertEqual(run(["--dry-run", "create", "unrelated"]).returncode, 0)
            rendered = run(["config", "--format", "json", SERVICE], injected=True)
            self.assertEqual(rendered.returncode, 0, "Synthetic service must render")
            actual = json.loads(rendered.stdout)["services"][SERVICE]["environment"]
            # Canonical Compose JSON escapes literal dollars. Actual container
            # environment is also verified when the local image is available.
            self.assertEqual({k: v.replace("$$", "$") for k, v in actual.items()}, expected)
            available = subprocess.run(["docker","image","inspect","ppcelery/ramjet:latest"],capture_output=True)
            if available.returncode == 0:
                try:
                    self.assertEqual(run(["create", SERVICE], injected=True).returncode, 0)
                    cid = run(["ps", "-a", "-q", SERVICE], injected=True).stdout.strip()
                    self.assertTrue(cid)
                    inspect = subprocess.run(["docker","inspect",cid],capture_output=True,text=True,check=True)
                    container_env = dict(item.split("=",1) for item in json.loads(inspect.stdout)[0]["Config"]["Env"])
                    self.assertEqual({k:container_env.get(k) for k in expected},expected)
                finally:
                    run(["down"], injected=True)


if __name__ == "__main__":
    unittest.main()
