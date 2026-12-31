"""The canonical MeTube deployment and candidate override must be tenant-safe."""
import json
import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


def render(*files):
    command = ["docker", "compose", "-p", "vps-metube-contract", "--project-directory", str(ROOT)]
    for file in files:
        command += ["-f", file]
    command += ["config", "--no-env-resolution", "--no-interpolate", "--format", "json"]
    result = subprocess.run(command, cwd=ROOT, env=dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1"),
                            capture_output=True, text=True, check=True, timeout=30)
    return json.loads(result.stdout)


class TenantOverlayTests(unittest.TestCase):
    def test_only_target_changes(self):
        base = render("compose/home.yml")["services"]
        staged = render("compose/home.yml", "compose/overlays/home/metube-tenants.yml")["services"]
        canonical = base.pop("metube")
        self.assertRegex(canonical["image"], r"^ghcr[.]io/laisky/metube:[a-zA-Z0-9._-]+@sha256:[0-9a-f]{64}$")
        self.assertNotIn("/var/lib/ytdownload", json.dumps(canonical))
        target = staged.pop("metube")
        self.assertEqual(base, staged)
        self.assertIn("METUBE_TENANT_IMAGE:?", target["image"])
        self.assertEqual({k: v for k, v in canonical.items() if k != "image"},
                         {k: v for k, v in target.items() if k != "image"})
        self.assertEqual(target["user"], "1000:1000")
        self.assertEqual(target["cap_drop"], ["ALL"])
        self.assertFalse(target.get("privileged", False))
        self.assertEqual({v["target"] for v in target["volumes"]},
                         {"/tenant", "/run/metube/ordinary.pem", "/run/metube/scoped.pem"})
        self.assertTrue(all(v["bind"]["create_host_path"] is False for v in target["volumes"]))
        self.assertEqual(len([v for v in target["volumes"] if v.get("read_only")]), 2)
        self.assertNotIn("/var/lib/ytdownload", json.dumps(target))
        env = target["environment"]
        if isinstance(env, list):
            env = dict(v.split("=", 1) for v in env)
        self.assertNotIn("TENANT_CAPACITY", env)
        self.assertNotIn("TENANT_QUOTA_SOCKET", env)
        mounts = {v["target"]: v for v in target["volumes"]}
        self.assertEqual(mounts["/tenant"]["source"], "/var/lib/metube-tenants")
        self.assertEqual(env["TENANT_SCOPED_KEYS"], "true")
        self.assertEqual(env["ALLOW_PRIVATE_ADDRESSES"], "false")


if __name__ == "__main__":
    unittest.main()
