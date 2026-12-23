"""The shared preflight rejects direct/unresolved values without exposing them."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/vault-compose-env.py"


class VaultComposeEnvTests(unittest.TestCase):
    def test_maps_exact_values_and_clears_stale_resolved_namespace(self):
        value = "fixture $value #hash\nline two "
        code = ("import os,json; print(json.dumps({"
                "'mapped':os.getenv('VPS_RESOLVED_FIXTURE'),"
                "'source':os.getenv('VPS_OP_FIXTURE'),"
                "'stale':os.getenv('VPS_RESOLVED_STALE'),"
                "'unrelated':os.getenv('UNRELATED_FIXTURE')}))")
        env = dict({k: v for k, v in os.environ.items()
                    if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}, VPS_OP_FIXTURE=value,
                   VPS_RESOLVED_FIXTURE="stale", VPS_RESOLVED_STALE="stale",
                   UNRELATED_FIXTURE="kept")
        result = subprocess.run([sys.executable, str(SCRIPT), sys.executable, "-c", code],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {
            "mapped": value, "source": None, "stale": None, "unrelated": "kept",
        })

    def test_empty_or_unresolved_input_never_executes_or_prints_value(self):
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "executed"
            for value in ("", "op://configs/fixture/private-reference"):
                with self.subTest(value_is_empty=not value):
                    env = dict({k: v for k, v in os.environ.items()
                                if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}, VPS_OP_FIXTURE=value)
                    result = subprocess.run(
                        [sys.executable, str(SCRIPT), sys.executable, "-c",
                         f"from pathlib import Path; Path({str(marker)!r}).touch()"],
                        env=env, capture_output=True, text=True, timeout=30,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(marker.exists())
                    if value:
                        self.assertNotIn(value, result.stderr + result.stdout)

    def test_typed_json_whole_leaf_resolution(self):
        secret = 'quote"$\\\\\\n尾'
        common = {"RAMJET__OPENAI": {"user_tokens": [
            {"username": "fixture", "token": {"$ref": "SECRET_TOKEN"}}]},
            "RAMJET__TASKS__POSTGRES__DBS": [{"port": 5432, "active": True}]}
        b1 = {"RAMJET__TASKS__POSTGRES__ENCRYPTED_DBS": [
            {"password": {"$ref": "SECRET_TOKEN"}}]}
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
        env.update(VPS_OP_RAMJET_GO_CONFIG_JSON=json.dumps(common),
                   VPS_OP_RAMJET_GO_B1_CONFIG_JSON=json.dumps(b1),
                   VPS_OP_RAMJET_GO_SECRET_TOKEN=secret)
        child = "import json,os;print(json.dumps({k:json.loads(v) for k,v in os.environ.items() if k.startswith('VPS_RESOLVED_RAMJET_GO_VALUE_')}))"
        result = subprocess.run([sys.executable, str(SCRIPT), sys.executable, "-c", child],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        values = json.loads(result.stdout)
        self.assertEqual(values["VPS_RESOLVED_RAMJET_GO_VALUE_RAMJET__OPENAI"]["user_tokens"][0]["token"], secret)
        self.assertEqual(values["VPS_RESOLVED_RAMJET_GO_VALUE_RAMJET__TASKS__POSTGRES__DBS"], [{"port": 5432, "active": True}])
        self.assertEqual(values["VPS_RESOLVED_RAMJET_GO_VALUE_RAMJET__TASKS__POSTGRES__ENCRYPTED_DBS"][0]["password"], secret)
        env.pop("VPS_OP_RAMJET_GO_B1_CONFIG_JSON")
        home = subprocess.run([sys.executable, str(SCRIPT), sys.executable, "-c", child],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(home.returncode, 0)
        self.assertNotIn("VPS_RESOLVED_RAMJET_GO_VALUE_RAMJET__TASKS__POSTGRES__ENCRYPTED_DBS", json.loads(home.stdout))

    def test_invalid_json_credentials_fail_closed_without_leaks(self):
        marker = "PRIVATE_FIXTURE_MARKER"
        cases = [
            "{invalid" + marker,
            '{"RAMJET__X":"one","RAMJET__X":"two"}',
            json.dumps({"RAMJET__X": {"$ref": "SECRET_MISSING"}}),
            json.dumps({"RAMJET__X": {"$ref": "SECRET_TOKEN", "other": marker}}),
            json.dumps({"RAMJET__X": "op://configs/fixture/" + marker}),
            json.dumps({"OUTSIDE_PREFIX": marker}),
        ]
        for value in cases:
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
            env.update(VPS_OP_RAMJET_GO_CONFIG_JSON=value,
                       VPS_OP_RAMJET_GO_SECRET_TOKEN=marker)
            result = subprocess.run([sys.executable, str(SCRIPT), sys.executable,
                                     "-c", "print('EXECUTED')"],
                                    env=env, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("EXECUTED", result.stdout)
            self.assertNotIn(marker, result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
