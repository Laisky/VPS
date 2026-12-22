"""Native file credential materializer behavior; synthetic bytes only."""
import importlib.util
import os
from pathlib import Path
import stat
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("materializer", ROOT / "scripts/vps-materialize.py")
materializer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(materializer)


def manifest(path="tls/test.key", mode="0600", reference="op://configs/component/key"):
    return {"files": [{"path": path, "reference": reference, "mode": mode}]}


class MaterializeTests(unittest.TestCase):
    def test_exact_bytes_permissions_and_idempotent_no_clobber(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "credentials"
            value = b"synthetic secret\nwith trailing newline\n"
            m = manifest()
            self.assertEqual(materializer.materialize(m, root, lambda _: value), 1)
            f = root / "tls/test.key"
            self.assertEqual(f.read_bytes(), value)
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(f.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            inode = f.stat().st_ino
            self.assertEqual(materializer.materialize(m, root, lambda _: value), 0)
            self.assertEqual(f.stat().st_ino, inode)
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize(m, root, lambda _: b"rotation must be explicit")
            self.assertEqual(f.read_bytes(), value)
            self.assertEqual(f.stat().st_ino, inode)
            self.assertEqual(list(f.parent.iterdir()), [f])

    def test_missing_source_and_invalid_manifest_never_create_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "credentials"
            for invalid in [manifest("../outside"), manifest("/absolute"), manifest("x//y"),
                            manifest(mode="0666"), manifest(reference="op://pieverse/component/key")]:
                with self.assertRaises(materializer.MaterializeError):
                    materializer.materialize(invalid, root, lambda _: b"synthetic")
                self.assertFalse(root.exists())
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize(manifest(), root, lambda _: b"")
            self.assertFalse(root.exists())

    def test_symlink_path_file_and_wrong_permissions_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "credentials"
            root.mkdir(mode=0o700)
            outside = Path(td) / "outside"
            outside.mkdir()
            (root / "tls").symlink_to(outside, target_is_directory=True)
            with self.assertRaises((OSError, materializer.MaterializeError)):
                materializer.materialize(manifest(), root, lambda _: b"synthetic")
            self.assertEqual(list(outside.iterdir()), [])
            (root / "tls").unlink()
            (root / "tls").mkdir(mode=0o700)
            f = root / "tls/test.key"
            f.symlink_to(outside / "target")
            with self.assertRaises((OSError, materializer.MaterializeError)):
                materializer.materialize(manifest(), root, lambda _: b"synthetic")
            self.assertFalse((outside / "target").exists())
            f.unlink()
            f.write_bytes(b"synthetic")
            f.chmod(0o644)
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize(manifest(), root, lambda _: b"synthetic")
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o644)

    def test_existing_hardlink_rejected_and_public_cert_mode(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "credentials"
            m = manifest("tls/public.crt", "0644")
            self.assertEqual(materializer.materialize(m, root, lambda _: b"public fixture"), 1)
            f = root / "tls/public.crt"
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o644)
            os.link(f, root / "tls/alias")
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize(m, root, lambda _: b"public fixture")


if __name__ == "__main__":
    unittest.main()
