"""Native file credential materializer behavior; synthetic bytes only."""
import importlib.util
import json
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


class NativeJSONTests(unittest.TestCase):
    def test_typed_leaf_resolution_and_exact_no_clobber(self):
        with tempfile.TemporaryDirectory() as td:
            public = Path(td) / "source"
            public.mkdir()
            root = Path(td) / "credentials"
            secret = ('synthetic "quote" $dollar ' + chr(92) + ' slash' + chr(10) + 'Unicode 尾' + chr(10)).encode()
            (public / "native.json").write_text(json.dumps({
                "auth": {"password": "op://configs/component/password"},
                "other": ["op://configs/component/password", True, 7, None],
                "literal": "unchanged", "empty": "",
            }))
            m = {"files": [{"path": "native/server.json", "json_source": "native.json", "mode": "0600"}]}
            self.assertEqual(materializer.materialize(m, root, lambda _: secret, public), 1)
            file = root / "native/server.json"
            result = json.loads(file.read_bytes())
            self.assertEqual(result, {"auth": {"password": secret.decode()},
                                      "other": [secret.decode(), True, 7, None],
                                      "literal": "unchanged", "empty": ""})
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            inode = file.stat().st_ino
            self.assertEqual(materializer.materialize(m, root, lambda _: secret, public), 0)
            self.assertEqual(file.stat().st_ino, inode)
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize(m, root, lambda _: b"different", public)
            self.assertEqual(json.loads(file.read_bytes()), result)

    def test_invalid_source_reference_and_utf8_fail_before_writing(self):
        with tempfile.TemporaryDirectory() as td:
            public = Path(td) / "source"
            public.mkdir()
            root = Path(td) / "credentials"
            file = public / "native.json"
            base = {"path": "native/server.json", "json_source": "native.json", "mode": "0600"}
            bad = [
                '{"password":"prefix op://configs/item/field"}',
                '{"password":"op://pieverse/item/field"}',
                '{"password":"op://configs/item/field","password":"different"}',
                '{"op://configs/item/field":"value"}',
                '{"password":42}', '{"password":"plaintext-no-reference"}',
                '["op://configs/item/field"]',
            ]
            for text in bad:
                file.write_text(text)
                with self.subTest(text=text), self.assertRaises(materializer.MaterializeError):
                    materializer.materialize({"files": [base]}, root, lambda _: b"secret", public)
                self.assertFalse(root.exists())
            file.write_text('{"password":"op://configs/item/field"}')
            for value in (b"", bytes([255]), "not-bytes"):
                with self.assertRaises(materializer.MaterializeError):
                    materializer.materialize({"files": [base]}, root, lambda _: value, public)
                self.assertFalse(root.exists())
            for change in ({"json_source": "../native.json"}, {"json_source": 42},
                           {"mode": "0644"}, {"path": "../outside"}):
                with self.assertRaises(materializer.MaterializeError):
                    materializer.materialize({"files": [{**base, **change}]}, root,
                                             lambda _: b"secret", public)
                self.assertFalse(root.exists())
            (public / "alias.json").symlink_to(file)
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize({"files": [{**base, "json_source": "alias.json"}]},
                                         root, lambda _: b"secret", public)
            self.assertFalse(root.exists())

    def test_bounded_total_and_redacted_lookup_failure(self):
        with tempfile.TemporaryDirectory() as td:
            public = Path(td) / "source"
            public.mkdir()
            root = Path(td) / "credentials"
            (public / "native.json").write_text(
                '{"a":"op://configs/item/one","b":"op://configs/item/two"}')
            m = {"files": [{"path": "native/server.json", "json_source": "native.json", "mode": "0600"}]}
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize(m, root,
                    lambda _: b"x" * (materializer.MAX_FILE_BYTES // 2 + 1), public)
            self.assertFalse(root.exists())
            def fail(_):
                raise ValueError("private-fixture-sentinel")
            with self.assertRaises(materializer.MaterializeError) as failure:
                materializer.materialize(m, root, fail, public)
            self.assertNotIn("private-fixture-sentinel", str(failure.exception))
            self.assertFalse(root.exists())
            with self.assertRaises(materializer.MaterializeError):
                materializer.materialize(manifest(reference=42), root, lambda _: b"fixture")
            self.assertFalse(root.exists())


if __name__ == "__main__":
    unittest.main()
