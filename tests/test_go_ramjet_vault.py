"""Frozen Go Ramjet service models and actual typed template transport."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "configs/common/go-ramjet/settings.json"
REFS = "configs/common/go-ramjet/credentials.env"
PREFIX = "VPS_OP_RAMJET_GO_"
OUTPUT = "VPS_RESOLVED_RAMJET_GO_VALUE_"
SERVICE = "go-ramjet"


def refs():
    return dict(line.split("=", 1) for line in (ROOT / REFS).read_text().splitlines()
                if line and not line.startswith("#"))


def template():
    return json.loads((ROOT / CONFIG).read_text())


def refs_in(value):
    if isinstance(value, list):
        for item in value:
            yield from refs_in(item)
    elif isinstance(value, dict):
        if "$ref" in value:
            if set(value) != {"$ref"}:
                raise ValueError("reference must be an entire JSON leaf")
            yield value["$ref"]
        else:
            for item in value.values():
                yield from refs_in(item)


def resolved(value, inputs):
    if isinstance(value, list):
        return [resolved(v, inputs) for v in value]
    if isinstance(value, dict):
        if "$ref" in value:
            return inputs[PREFIX + value["$ref"]]
        return {k: resolved(v, inputs) for k, v in value.items()}
    return value


def service(host):
    return yaml.safe_load((ROOT / f"compose/{host}.yml").read_text())["services"][SERVICE]


def environment(s):
    value = s["environment"]
    return dict(x.split("=", 1) for x in value) if isinstance(value, list) else value


class GoRamjetVaultTests(unittest.TestCase):
    def test_frozen_services(self):
        expected = {"RAMJET__" + k.upper() for k in template()}
        for host in ("b1", "home"):
            with self.subTest(host=host):
                new = service(host)
                old = json.loads((ROOT / f"tests/fixtures/{host}-go-ramjet-before.json").read_text())
                old["command"] = old["command"].replace("-c /etc/go-ramjet/settings.yml", "--config=")
                old["volumes"].remove("/opt/configs/go-ramjet/settings.yml:/etc/go-ramjet/settings.yml:ro")
                if not old["volumes"]:
                    del old["volumes"]
                cfg = environment(new)
                settings = {k: v for k, v in cfg.items() if k.startswith("RAMJET__")}
                self.assertEqual(set(settings), expected)
                self.assertEqual(len(settings), 8)
                for key, value in settings.items():
                    self.assertTrue(value.startswith(chr(36) + "{" + OUTPUT + key + ":?"))
                if isinstance(new["environment"], list):
                    new["environment"] = [v for v in new["environment"] if not v.startswith("RAMJET__")]
                else:
                    new["environment"] = {k: v for k, v in cfg.items() if not k.startswith("RAMJET__")}
                if host == "b1":
                    # The native trace opt-in is the only deliberate change to
                    # the existing protected B1 Go Ramjet environment.
                    at = old["environment"].index("APP_LOG_OTLP_ENDPOINT=http://observability-edge:4319") + 1
                    old["environment"].insert(at, "APP_TRACE_OTLP_ENABLED=true")
                self.assertEqual(new, old)

    def test_public_template_and_reference_only_host_manifests(self):
        inputs = refs()
        config = template()
        declared = set(refs_in(config))
        self.assertEqual(set(inputs), {PREFIX + k for k in declared})
        self.assertEqual(len(set(inputs.values())), len(inputs))
        self.assertTrue(all(re.fullmatch(r"(?:SECRET|META)_[A-Z0-9_]+", x) for x in declared))
        self.assertTrue(all(value.startswith("op://configs/") for value in inputs.values()))
        self.assertFalse(any("CONFIG_JSON" in k for k in inputs))
        backup = config["tasks"]["postgres"]["encrypted_dbs"]
        self.assertEqual(len(backup), 1)
        ordinary = config["tasks"]["postgres"]["dbs"][0]
        self.assertEqual(backup[0]["user"], ordinary["user"])
        self.assertEqual(backup[0]["password"], ordinary["password"])
        self.assertNotEqual(backup[0]["backup_encryption_password"], ordinary["password"])
        self.assertEqual(backup[0]["backup_encryption_password"],
                         {"$ref": "SECRET_TASKS_POSTGRES_ENCRYPTED_DBS_0_BACKUP_ENCRYPTION_PASSWORD"})
        for host in ("b1", "home"):
            paths = (ROOT / f"configs/{host}/env-files.txt").read_text().splitlines()
            self.assertEqual(paths.count(REFS), 1)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
    def test_actual_compose_container_environment(self):
        # Real selected template and expressions, synthetic refs only;
        # no production mounts or network, never start the container.
        image = "haproxy:2.5.1-alpine"
        if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode:
            self.skipTest("cached harmless fixture image required")
        values = {key: 'fixture $"quote" \\\\ # 尾\nnext' for key in refs()}
        expected = {"RAMJET__" + key.upper(): resolved(value, values) for key, value in template().items()}
        for host in ("b1", "home"):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as td:
                temp = Path(td)
                settings = {k: v for k, v in environment(service(host)).items() if k.startswith("RAMJET__")}
                (temp / "compose.json").write_text(json.dumps({"services": {SERVICE: {
                    "image": image, "environment": settings, "network_mode": "none"}}}))
                project = "go-ramjet-env-" + uuid.uuid4().hex[:10]
                base = ["docker", "compose", "-p", project, "-f", str(temp / "compose.json")]
                env = {k: v for k, v in os.environ.items() if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
                env["COMPOSE_DISABLE_ENV_FILE"] = "1"
                direct = subprocess.run(base + ["config", "--quiet"], env=env, capture_output=True, timeout=30)
                self.assertNotEqual(direct.returncode, 0)
                wrapped = [sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *base]
                synthetic = {**env, **{OUTPUT+k: "fixture" for k in settings}}
                try:
                    result = subprocess.run(wrapped + ["create", "--pull", "never"], env={**env, **values},
                                            capture_output=True, timeout=60)
                    self.assertEqual(result.returncode, 0, "synthetic create failed")
                    container = subprocess.check_output(base + ["ps", "-aq"], env=synthetic).decode().strip()
                    self.assertTrue(container)
                    actual = json.loads(subprocess.check_output(["docker", "inspect", container]))[0]
                    self.assertEqual(actual["State"]["Status"], "created")
                    self.assertEqual(actual["HostConfig"]["NetworkMode"], "none")
                    actual_env = dict(s.split("=", 1) for s in actual["Config"]["Env"])
                    self.assertEqual({k:json.loads(actual_env[k]) for k in settings}, expected)
                finally:
                    subprocess.run(base + ["down"], env=synthetic, capture_output=True, timeout=60, check=True)


if __name__ == "__main__":
    unittest.main()
