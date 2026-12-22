"""Compare filesystem and Home MinIO configuration with vault-backed credentials."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD")
FIXTURE = {KEYS[0]: "fixture-user", KEYS[1]: "fixture-pw $dollar #hash"}
FS_STATIC_KEYS = ("MINIO_SERVER_URL", "MINIO_VOLUMES", "MINIO_API_REQUESTS_DEADLINE")


class MinioVaultTests(unittest.TestCase):
    def test_both_hosts_preserve_model_and_fail_closed(self):
        for host in ("home", "fs"):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                refs = dict(line.split("=", 1) for line in
                            (ROOT / f"minio/{host}.env").read_text().splitlines() if line)
                self.assertEqual(refs, {
                    KEYS[0]: f"op://configs/vps-{host}-minio/username",
                    KEYS[1]: f"op://configs/vps-{host}-minio/password",
                })
                spec = yaml.safe_load((ROOT / f"{host}-docker-compose.yml").read_text())
                service = spec["services"]["minio"]
                self.assertEqual(service["env_file"], ["./minio/required.env"])
                (root / "minio").mkdir()
                (root / "minio/required.env").write_bytes((ROOT / "minio/required.env").read_bytes())

                before = copy.deepcopy(service)
                before["env_file"] = ["legacy.env"]
                previous = dict(FIXTURE)
                if host == "fs":
                    # These nonsecret settings previously came from the private
                    # envfile. Preserve their current values and Compose precedence.
                    for key in FS_STATIC_KEYS:
                        previous[key] = str(before["environment"].pop(key))
                    previous["MINIO_API_REQUESTS_MAX"] = "42"
                (root / "legacy.env").write_text(
                    "\n".join(f"{k}='{v}'" for k, v in previous.items()) + "\n")

                for name, cfg in (("legacy", before), ("new", service)):
                    (root / f"{name}.json").write_text(json.dumps({
                        "services": {"minio": cfg, "unrelated": {"image": "busybox:1.37.0"}},
                    }))
                env = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1")
                for key in (*KEYS, "COMPOSE_FILE", "COMPOSE_PROFILES"):
                    env.pop(key, None)

                def compose(name, *args, inject=False):
                    return subprocess.run(
                        ["docker", "compose", "-p", f"minio-vault-contract-{host}",
                         "-f", str(root / f"{name}.json"), *args],
                        env=dict(env, **FIXTURE) if inject else env,
                        capture_output=True, text=True, timeout=60,
                    )

                old = compose("legacy", "config", "--format", "json", "minio")
                new = compose("new", "config", "--format", "json", "minio", inject=True)
                self.assertEqual(old.returncode, 0)
                self.assertEqual(new.returncode, 0)
                self.assertEqual(json.loads(old.stdout)["services"]["minio"],
                                 json.loads(new.stdout)["services"]["minio"])
                missing = compose("new", "--dry-run", "create", "minio")
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("required", missing.stderr)
                self.assertEqual(compose("new", "--dry-run", "create", "unrelated").returncode, 0)


if __name__ == "__main__":
    unittest.main()
