"""Synthetic tests for the relocated disabled B1 boot helper."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/observability"))
import start_observation as boot


def edge():
    return {
        "id": "fixture-id", "image": boot.IMAGES["edge"], "running": False,
        "oom": False, "dead": False, "memory": 134217728, "swap": 134217728,
        "cpu": 250000000, "restart": {"Name": "on-failure", "MaximumRetryCount": 5},
        "mounts": [
            {"Type": "bind", "Source": "/home/laisky/observability-state/edge",
             "Destination": "/state", "RW": True},
            {"Type": "bind", "Source": "/opt/configs/observability/secrets",
             "Destination": "/run/observability", "RW": False},
        ],
        "ports": {
            "4318/tcp": [{"HostIp": "100.122.41.16", "HostPort": "14319"}],
            "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18088"}],
        },
        "user": "1000:1000", "project": "observability-qualification", "service": "edge",
    }


class BootRelocationTests(unittest.TestCase):
    def test_check_only_never_starts_stopped_member(self):
        item = edge()
        with patch.object(boot.os, "getuid", return_value=1000), patch.object(
            boot.Path, "exists", return_value=False
        ), patch.object(boot, "run", side_effect=["fixture-id", json.dumps(item)]) as run:
            result = boot.operate("b1", check=True)
            self.assertEqual(result, {"passed": True, "host": "b1", "check_only": True,
                                      "members": 1, "started": 0})
            self.assertEqual(run.call_count, 2)
            self.assertTrue(all(c.args[0][0] in ("ps", "inspect") for c in run.call_args_list))

    def test_wrong_image_state_tls_or_identity_rejected(self):
        original = edge()
        self.assertEqual(boot.validate(original, "b1", "edge", boot.IMAGES["edge"]), original)
        for field, value in (("image", "wrong"), ("user", "root"), ("oom", True),
                             ("restart", {"Name": "always", "MaximumRetryCount": 0})):
            item = {**original, field: value}
            with self.subTest(field=field), self.assertRaises(ValueError):
                boot.validate(item, "b1", "edge", boot.IMAGES["edge"])
        for index in (0, 1):
            item = copy.deepcopy(original)
            item["mounts"][index]["Source"] = "/unexpected"
            with self.assertRaises(ValueError):
                boot.validate(item, "b1", "edge", boot.IMAGES["edge"])

    def test_boot_hold_and_wrong_identity_do_not_call_docker(self):
        with patch.object(boot.os, "getuid", return_value=1000), patch.object(
            boot.Path, "exists", return_value=True
        ), patch.object(boot, "run") as run:
            with self.assertRaises(ValueError):
                boot.operate("b1", check=True)
            run.assert_not_called()
        with patch.object(boot.os, "getuid", return_value=0), patch.object(boot, "run") as run:
            with self.assertRaises(ValueError):
                boot.operate("b1")
            run.assert_not_called()

    def test_unit_uses_public_checkout_and_preserves_safety_options(self):
        text = (ROOT / "scripts/observability/b1-observability-start.service").read_text()
        self.assertIn("ExecStart=/usr/bin/python3 /home/laisky/repo/VPS/scripts/observability/start_observation.py\n", text)
        self.assertNotIn("/opt/configs/observability/start_observation.py", text)
        self.assertIn("ExecStartPre=+/usr/bin/python3 /usr/local/libexec/observability-restore-acl.py --check\n", text)
        self.assertIn("NoNewPrivileges=yes\nUMask=0077\n", text)
        self.assertIn("User=laisky\nGroup=laisky\n", text)
