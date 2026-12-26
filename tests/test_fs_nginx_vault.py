"""FS nginx migration keeps all existing service settings and data mounts."""
import hashlib
import json
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class FSNginxVaultTests(unittest.TestCase):
    def test_frozen_live_routing_semantics(self):
        # Frozen actual live FS config (not stale private repo). Full comments
        # are not executable; retain every noncomment directive byte-for-byte.
        expected = {'minio.conf': '6ecd51a622cdb950a6ae2acff8c9cad5bd382f22cca49943b55bab89389be8bb', 's3.conf': 'ba3153b04be6859f1ddce9e43d0c02ac14f168fd7897080fee97334f626ea9ea'}
        for name, digest in expected.items():
            text = (ROOT / "configs/fs/nginx" / name).read_text()
            meaningful = "\n".join(line.rstrip() for line in text.splitlines()
                                   if line.strip() and not line.lstrip().startswith("#")) + "\n"
            self.assertEqual(hashlib.sha256(meaningful.encode()).hexdigest(), digest)

    def test_exact_service_and_narrow_readonly_mounts(self):
        old = json.loads((ROOT / "tests/fixtures/fs-nginx-before.json").read_text())
        new = yaml.safe_load((ROOT / "compose/fs.yml").read_text())["services"]["nginx"]
        old_mounts = old.pop("volumes")
        new_mounts = new.pop("volumes")
        self.assertEqual(old, new)
        self.assertEqual(new_mounts[:3], old_mounts[:3])
        self.assertEqual(old_mounts[3:], [
            "/opt/configs/nginx/conf.d/fs:/etc/nginx/conf.d:ro",
            "/opt/configs/nginx:/opt/configs/nginx:ro",
        ])
        expected = [
            ("./configs/fs/nginx", "/etc/nginx/conf.d"),
            ("/var/lib/vps/credentials/tls/cloudflare/laisky.com.crt", "/opt/configs/nginx/ssl/cloudflare/laisky.com.crt"),
            ("/var/lib/vps/credentials/tls/cloudflare/laisky.com.key", "/opt/configs/nginx/ssl/cloudflare/laisky.com.key"),
        ]
        self.assertEqual(new_mounts[3:], [
            {"type": "bind", "source": src, "target": dst, "read_only": True, "bind": {"create_host_path": False}}
            for src, dst in expected
        ])
        manifest = json.loads((ROOT / "configs/fs/files.json").read_text())
        self.assertEqual([(v["path"], v["mode"]) for v in manifest["files"]], [
            ("tls/cloudflare/laisky.com.crt", "0644"), ("tls/cloudflare/laisky.com.key", "0600"),
        ])
        self.assertTrue(all(v["reference"].startswith("op://configs/") for v in manifest["files"]))
        self.assertEqual({f.name for f in (ROOT / "configs/fs/nginx").glob("*.conf")}, {"minio.conf", "s3.conf"})


if __name__ == "__main__":
    unittest.main()
