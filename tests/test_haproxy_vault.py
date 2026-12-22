"""HAProxy can render its private backend map without the configs repository."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class HAProxyVaultTests(unittest.TestCase):
    def test_only_vault_reference_backends_and_required_bind(self):
        service = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["haproxy"]
        self.assertEqual(service["env_file"], ["./haproxy/required.env"])
        mount = service["volumes"][0]
        self.assertEqual(mount["source"], "./haproxy/b1.cfg")
        self.assertTrue(mount["read_only"])
        self.assertFalse(mount["bind"]["create_host_path"])
        refs = dict(line.split("=", 1) for line in
                    (ROOT / "haproxy/b1.env").read_text().splitlines() if line)
        self.assertEqual(len(refs), 9)
        self.assertTrue(all(v.startswith("op://configs/vps-b1-haproxy/") for v in refs.values()))
        content = (ROOT / "haproxy/b1.cfg").read_text()
        self.assertEqual(set(re.findall(r'\$\{(HAPROXY_BACKEND_\d+)\}', content)), set(refs))
        guard = (ROOT / "haproxy/required.env").read_text()
        for key in refs:
            self.assertIn(f"{key}=${{{key}:?", guard)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "haproxy").mkdir()
            for name in ("b1.cfg", "required.env"):
                (root / "haproxy" / name).write_bytes((ROOT / "haproxy" / name).read_bytes())
            (root / "compose.json").write_text(json.dumps({
                "services": {"haproxy": service, "unrelated": {"image": "busybox:1.37.0"}},
            }))
            env = {"PATH": os.environ["PATH"], "HOME": str(root), "COMPOSE_DISABLE_ENV_FILE": "1"}
            cmd = ["docker", "compose", "-p", "haproxy-vault-contract", "-f", str(root / "compose.json")]
            fixture = {key: "127.0.0.1:18081" for key in refs}
            rendered = subprocess.run([*cmd, "config", "--format", "json", "haproxy"],
                                      env=dict(env, **fixture), capture_output=True, timeout=60)
            self.assertEqual(rendered.returncode, 0)
            self.assertEqual(json.loads(rendered.stdout)["services"]["haproxy"]["environment"], fixture)
            self.assertNotEqual(subprocess.run([*cmd, "--dry-run", "create", "haproxy"], env=env,
                                               capture_output=True, timeout=60).returncode, 0)
            self.assertEqual(subprocess.run([*cmd, "--dry-run", "create", "unrelated"], env=env,
                                            capture_output=True, timeout=60).returncode, 0)


if __name__ == "__main__":
    unittest.main()
