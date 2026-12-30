"""The optional MeTube deployment must not affect sibling services or legacy media."""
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
        self.assertEqual(base.pop("metube")["volumes"][0]["source"], "/var/lib/ytdownload")
        target = staged.pop("metube")
        self.assertEqual(base, staged)
        self.assertIn("METUBE_TENANT_IMAGE:?", target["image"])
        self.assertEqual(target["user"], "1000:1000")
        self.assertEqual(target["cap_drop"], ["ALL"])
        self.assertFalse(target.get("privileged", False))
        self.assertEqual({v["target"] for v in target["volumes"]},
                         {"/tenant", "/run/metube-quota", "/run/metube/ordinary.pem", "/run/metube/scoped.pem"})
        self.assertTrue(all(v["bind"]["create_host_path"] is False for v in target["volumes"]))
        self.assertEqual(len([v for v in target["volumes"] if v.get("read_only")]), 3)
        self.assertNotIn("/var/lib/ytdownload", json.dumps(target))
        env = target["environment"]
        if isinstance(env, list):
            env = dict(v.split("=", 1) for v in env)
        self.assertNotIn("TENANT_CAPACITY", env)
        self.assertEqual(env["TENANT_QUOTA_SOCKET"], "/run/metube-quota/allocator.sock")
        mounts = {v["target"]: v for v in target["volumes"]}
        self.assertEqual(mounts["/tenant"]["source"], "/var/lib/metube-quota-pool")
        self.assertEqual(mounts["/run/metube-quota"]["source"], "/run/metube-quota")
        self.assertTrue(mounts["/run/metube-quota"]["read_only"])
        self.assertEqual(env["TENANT_SCOPED_KEYS"], "true")
        self.assertEqual(env["ALLOW_PRIVATE_ADDRESSES"], "false")


if __name__ == "__main__":
    unittest.main()
