"""Frozen Go Ramjet services and actual typed env transport (synthetic only)."""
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
PREFIX = "VPS_OP_RAMJET_GO_"
OUTPUT = "VPS_RESOLVED_RAMJET_GO_VALUE_"
SERVICE = "go-ramjet"


def read_env(path):
    return dict(line.split("=", 1) for line in (ROOT / path).read_text().splitlines()
                if line and not line.startswith("#"))


def service(host):
    return yaml.safe_load((ROOT / f"{host}-docker-compose.yml").read_text())["services"][SERVICE]


def environment(s):
    value = s["environment"]
    return dict(x.split("=", 1) for x in value) if isinstance(value, list) else value


class GoRamjetVaultTests(unittest.TestCase):
    def test_frozen_services(self):
        for host in ("b1", "home"):
            with self.subTest(host=host):
                new = service(host)
                old = json.loads((ROOT / f"tests/fixtures/{host}-go-ramjet-before.json").read_text())
                old["command"] = old["command"].replace("-c /etc/go-ramjet/settings.yml", "--config=")
                old["volumes"].remove("/opt/configs/go-ramjet/settings.yml:/etc/go-ramjet/settings.yml:ro")
                if not old["volumes"]:
                    del old["volumes"]
                conf = environment(new)
                settings = {k: v for k, v in conf.items() if k.startswith("RAMJET__")}
                self.assertEqual(len(settings), 21 if host == "b1" else 20)
                b1_specific = "RAMJET__TASKS__POSTGRES__ENCRYPTED_DBS"
                self.assertEqual(b1_specific in settings, host == "b1")
                for key, value in settings.items():
                    self.assertTrue(value.startswith(chr(36) + "{" + OUTPUT + key + ":?"))
                if isinstance(new["environment"], list):
                    new["environment"] = [v for v in new["environment"] if not v.startswith("RAMJET__")]
                else:
                    new["environment"] = {k: v for k, v in conf.items() if not k.startswith("RAMJET__")}
                self.assertEqual(new, old)

    def test_reference_only_host_manifests(self):
        common = read_env("ramjet/go-common.env")
        b1 = read_env("ramjet/go-b1.env")
        self.assertIn(PREFIX + "CONFIG_JSON", common)
        self.assertIn(PREFIX + "B1_CONFIG_JSON", b1)
        self.assertFalse(set(common) & set(b1))
        self.assertEqual(len(set(common.values()) | set(b1.values())), len(common) + len(b1))
        for key, value in {**common, **b1}.items():
            self.assertTrue(key.startswith(PREFIX))
            self.assertTrue(value.startswith("op://configs/"))
        for host in ("b1", "home"):
            refs = (ROOT / f"compose-env/{host}.txt").read_text().splitlines()
            self.assertEqual(refs.count("ramjet/go-common.env"), 1)
            self.assertEqual(refs.count("ramjet/go-b1.env"), int(host == "b1"))

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
    def test_actual_compose_container_environment(self):
        # Exact reference names and Compose expressions, synthetic config + values;
        # no production data, no network, never start the disposable container.
        image = "haproxy:2.5.1-alpine"
        known = subprocess.run(["docker", "image", "inspect", image], capture_output=True)
        if known.returncode:
            self.skipTest("cached harmless fixture image required")
        common_refs = read_env("ramjet/go-common.env")
        b1_refs = read_env("ramjet/go-b1.env")
        for host in ("b1", "home"):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as td:
                temp = Path(td)
                settings = {k: v for k, v in environment(service(host)).items() if k.startswith("RAMJET__")}
                b1_key = "RAMJET__TASKS__POSTGRES__ENCRYPTED_DBS"
                values = {k: 'fixture $"quote" \\\\ # 尾\nnext' for k in common_refs if "SECRET_" in k}
                if host == "b1":
                    values.update({k: 'fixture $"backup" \\\\ 尾\nnext' for k in b1_refs if "SECRET_" in k})
                secret_ref = next(iter(values)).removeprefix(PREFIX)
                expected = {key: {"nested": [1, True, None, {"credential": {"$ref": secret_ref}}]}
                            for key in settings if key != b1_key}
                values[PREFIX + "CONFIG_JSON"] = json.dumps(expected, ensure_ascii=False)
                if host == "b1":
                    expected_b1 = [{"password": "", "credential": {"$ref": secret_ref}}]
                    values[PREFIX + "B1_CONFIG_JSON"] = json.dumps({b1_key: expected_b1})
                    expected[b1_key] = expected_b1
                model = {"services": {SERVICE: {"image": image, "environment": settings,
                                                "network_mode": "none"}}}
                (temp / "compose.json").write_text(json.dumps(model))
                project = "go-ramjet-env-" + uuid.uuid4().hex[:10]
                base = ["docker", "compose", "-p", project, "-f", str(temp / "compose.json")]
                env = {k: v for k, v in os.environ.items() if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
                env["COMPOSE_DISABLE_ENV_FILE"] = "1"
                direct = subprocess.run(base + ["config", "--quiet"], env=env, capture_output=True, timeout=30)
                self.assertNotEqual(direct.returncode, 0)
                wrapped = [sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *base]
                try:
                    result = subprocess.run(wrapped + ["create", "--pull", "never"], env={**env, **values},
                                            capture_output=True, timeout=60)
                    self.assertEqual(result.returncode, 0, "synthetic create failed")
                    out = subprocess.check_output(base[:4] + ["-f", str(temp / "compose.json"), "ps", "-aq"],
                                                  env={**env, **{OUTPUT+k: "fixture" for k in settings}})
                    container = out.decode().strip()
                    self.assertTrue(container)
                    actual = json.loads(subprocess.check_output(["docker", "inspect", container]))[0]
                    self.assertEqual(actual["State"]["Status"], "created")
                    self.assertEqual(actual["HostConfig"]["NetworkMode"], "none")
                    actual_env = dict(s.split("=", 1) for s in actual["Config"]["Env"])
                    for key in settings:
                        raw = json.dumps(expected[key], ensure_ascii=False).replace(
                            json.dumps({"$ref": secret_ref}), json.dumps(values[PREFIX + secret_ref], ensure_ascii=False))
                        self.assertEqual(json.loads(actual_env[key]), json.loads(raw))
                finally:
                    subprocess.run(base + ["down"], env={**env, **{OUTPUT+k: "fixture" for k in settings}},
                                   capture_output=True, timeout=60, check=True)


if __name__ == "__main__":
    unittest.main()
