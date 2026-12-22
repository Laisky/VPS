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


if __name__ == "__main__":
    unittest.main()
