"""Preserve selected service settings while narrowing shared SWAG cert lineage bindings."""
import hashlib
import json
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class B1SWAGStateTests(unittest.TestCase):
    def test_selected_services_same_settings_and_exact_mounts(self):
        expected = json.loads((ROOT / "tests/fixtures/b1-swag-before.json").read_text())
        services = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]
        for name, before in expected.items():
            s = services[name]
            v = {k: value for k, value in s.items() if k != "volumes"}
            encoded = json.dumps(v, sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual(hashlib.sha256(encoded).hexdigest(), before["nonvolume_sha256"], name)
            original = [m for m in s["volumes"] if "/var/lib/swag/b1" not in str(m)]
            expected_noncert = []
            for mount in before["unrelated_mounts"]:
                if name == "nginx" and isinstance(mount, dict) and mount["source"] == "/opt/configs/nginx/www":
                    mount = dict(mount, source="/var/lib/nginx/www")
                expected_noncert.append(mount)
            self.assertEqual(original, expected_noncert, name)
            cert_mounts = [m for m in s["volumes"] if "/var/lib/swag/b1" in str(m)]
            target = "/opt/configs/swag/b1/etc/letsencrypt" if name == "nginx" else "/etc/letsencrypt"
            expected_mounts = [
                {"type": "bind", "source": "/var/lib/swag/b1/etc/letsencrypt/" + dir + "/laisky.com",
                 "target": target + "/" + dir + "/laisky.com", "read_only": True,
                 "bind": {"create_host_path": False}}
                for dir in ("live", "archive")
            ]
            if name == "swag":
                expected_mounts = [{"type": "bind", "source": "/var/lib/swag/b1",
                                    "target": "/config", "read_only": False,
                                    "bind": {"create_host_path": False}}]
            self.assertEqual(cert_mounts, expected_mounts, name)
            self.assertTrue(all(not (isinstance(m, str) and m.startswith("/opt/configs/swag/b1")) for m in s["volumes"]))


if __name__ == "__main__":
    unittest.main()
