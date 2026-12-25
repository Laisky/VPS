"""HAProxy private backend map: frozen public service/config and fail-closed inputs."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class HAProxyVaultTests(unittest.TestCase):
    def test_frozen_model_backend_refs_and_required_bind(self):
        service = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["haproxy"]
        before = json.loads((ROOT / "tests/fixtures/b1-haproxy-before.json").read_text())
        self.assertEqual({k: v for k, v in service.items() if k not in ("volumes", "env_file")},
                         {k: v for k, v in before.items() if k != "volumes"})
        self.assertEqual(service["env_file"], ["./configs/b1/haproxy/required.env"])
        self.assertEqual(len(before["volumes"]), 1)
        self.assertEqual(service["volumes"], [{
            "type": "bind",
            "source": "./configs/b1/haproxy/haproxy.cfg",
            "target": "/etc/haproxy/b1.cfg",
            "read_only": True,
            "bind": {"create_host_path": False},
        }])
        mount = service["volumes"][0]
        self.assertEqual(mount["source"], "./configs/b1/haproxy/haproxy.cfg")
        self.assertEqual(mount["target"], "/etc/haproxy/b1.cfg")
        self.assertTrue(mount["read_only"])
        self.assertFalse(mount["bind"]["create_host_path"])
        keys = [f"HAPROXY_BACKEND_{i:02d}" for i in range(1, 10)]
        refs = dict(line.split("=", 1) for line in
                    (ROOT / "configs/b1/haproxy/credentials.env").read_text().splitlines() if line)
        self.assertEqual(refs, {"VPS_OP_" + key: "op://configs/vps-b1-haproxy/" + key for key in keys})
        content = (ROOT / "configs/b1/haproxy/haproxy.cfg").read_bytes()
        self.assertEqual(hashlib.sha256(content).hexdigest(), "b0a64e95b11277f7b4116604de1388cf28437f6fe1d5737830e9c7085d7373ac")
        self.assertEqual(set(re.findall(r'\$\{(HAPROXY_BACKEND_\d+)\}', content.decode())), set(keys))
        guard = (ROOT / "configs/b1/haproxy/required.env").read_text()
        for key in keys:
            self.assertIn(f"{key}=${{VPS_RESOLVED_{key}:?", guard)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "configs/b1/haproxy").mkdir(parents=True)
            for name in ("haproxy.cfg", "required.env", "credentials.env"):
                (root / "configs/b1/haproxy" / name).write_bytes((ROOT / "configs/b1/haproxy" / name).read_bytes())
            (root / "compose.json").write_text(json.dumps({
                "services": {"haproxy": service, "unrelated": {"image": "busybox:1.37.0"}},
            }))
            env = {"PATH": os.environ["PATH"], "HOME": str(root), "COMPOSE_DISABLE_ENV_FILE": "1"}
            cmd = ["docker", "compose", "-p", "haproxy-vault-contract",
                   "-f", str(root / "compose.json")]
            values = {key: "127.0.0.1:18081" for key in keys}
            resolved = {"VPS_OP_" + key: value for key, value in values.items()}
            wrapper = [sys.executable, str(ROOT / "scripts/vault-compose-env.py")]
            rendered = subprocess.run([*wrapper, *cmd, "config", "--format", "json", "haproxy"],
                                      env=dict(env, **resolved), capture_output=True, timeout=60)
            self.assertEqual(rendered.returncode, 0)
            self.assertEqual(json.loads(rendered.stdout)["services"]["haproxy"]["environment"], values)
            direct = [*cmd, "--env-file", str(root / "configs/b1/haproxy/credentials.env"), "--dry-run", "create", "haproxy"]
            for stale in (env, dict(env, **values)):
                self.assertNotEqual(subprocess.run(direct, env=stale, capture_output=True,
                                                    timeout=60).returncode, 0)
            unrelated = subprocess.run([*cmd, "--dry-run", "create", "unrelated"], env=env,
                                       capture_output=True, timeout=60)
            self.assertEqual(unrelated.returncode, 0)


if __name__ == "__main__":
    unittest.main()
