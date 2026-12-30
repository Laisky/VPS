"""Source-only release/config guard for the private tenant directory."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("metube_preflight", ROOT/"scripts/metube-storage-preflight.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class DirectoryPreflightTests(unittest.TestCase):
    def test_release_requires_only_immutable_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp)/"release.env"
            valid = "METUBE_TENANT_IMAGE=ghcr.io/laisky/metube:version@sha256:" + "a"*64 + "\n"
            release.write_text(valid)
            self.assertTrue(mod.validate_release(release).endswith("a"*64))
            for invalid in (valid.replace("@sha256:"+"a"*64, ""), valid+"OTHER=1\n",
                            valid.replace("laisky", "other")):
                release.write_text(invalid)
                with self.assertRaises(ValueError):
                    mod.validate_release(release)

    def test_only_private_regular_directory_above_disk_floor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"tenant"
            root.mkdir(mode=0o700)
            with patch.object(mod.os, "statvfs", return_value=SimpleNamespace(f_blocks=100*mod.GIB,f_bavail=30*mod.GIB,f_frsize=1)):
                self.assertEqual(mod.verify_directory(root, uid=os.getuid(), gid=os.getgid()),(30*mod.GIB,20*mod.GIB))
                with self.assertRaises(ValueError):
                    mod.verify_directory(root, uid=os.getuid()+1, gid=os.getgid())
                root.chmod(0o755)
                with self.assertRaises(ValueError):
                    mod.verify_directory(root, uid=os.getuid(), gid=os.getgid())
                root.chmod(0o700)
                link=Path(tmp)/"link"
                link.symlink_to(root)
                with self.assertRaises(ValueError):
                    mod.verify_directory(link, uid=os.getuid(), gid=os.getgid())
            with patch.object(mod.os, "statvfs", return_value=SimpleNamespace(f_blocks=100*mod.GIB,f_bavail=19*mod.GIB,f_frsize=1)):
                with self.assertRaises(ValueError):
                    mod.verify_directory(root, uid=os.getuid(), gid=os.getgid())


if __name__ == "__main__":
    unittest.main()
