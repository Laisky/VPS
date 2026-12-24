"""Fail-closed behavior for live directory layout preflight."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("guard", ROOT / "scripts/nginx-layout-preflight.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class GuardTests(unittest.TestCase):
    def test_inventory_rejects_symlink_and_missing_config(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with self.assertRaises(ValueError):
                guard.inventory(root)
            (root / "test.conf").write_text("server {}")
            (root / "test.conf").chmod(0o644)
            original = guard.inventory(root)
            (root / "test.conf").chmod(0o600)
            self.assertNotEqual(original, guard.inventory(root))
            (root / "alias.conf").symlink_to("test.conf")
            with self.assertRaises(ValueError):
                guard.inventory(root)

    def test_unique_service_match(self):
        self.assertEqual(guard.selected_container(["one"]), "one")
        for ids in ([], ["one", "two"]):
            with self.assertRaises(ValueError):
                guard.selected_container(ids)
