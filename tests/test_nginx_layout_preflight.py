"""Fail-closed behavior for live directory layout preflight."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import json
from unittest.mock import patch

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


    def test_canonical_without_retired_alias(self):
        with tempfile.TemporaryDirectory() as td:
            self.run_guard(Path(td), "canonical", "canonical")

    def test_missing_legacy_layout_fails_closed(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            self.run_guard(Path(td), "legacy", "canonical")

    def test_canonical_without_alias_rejects_wrong_bind(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            self.run_guard(Path(td), "canonical", "legacy")

    def test_canonical_without_alias_rejects_missing_config(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            self.run_guard(Path(td), "canonical", "canonical", config=False)

    def test_canonical_staged_alias_still_works(self):
        with tempfile.TemporaryDirectory() as td:
            self.run_guard(Path(td), "canonical", "canonical", alias=True)

    def test_dangling_legacy_alias_fails_closed(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            self.run_guard(Path(td), "canonical", "canonical", alias="dangling")

    def run_guard(self, root, phase, mount, config=True, alias=False):
        canonical = root / "configs/b1/nginx"
        legacy = root / "nginx/b1"
        canonical.mkdir(parents=True)
        if config:
            (canonical / "test.conf").write_text("server {}")
        if alias:
            legacy.parent.mkdir()
            legacy.symlink_to("../configs/b1/nginx" if alias is True else "missing")
        image = "sha256:" + "a" * 64
        container = "b" * 64
        source = canonical if mount == "canonical" else legacy
        state = [{
            "Image": image, "State": {"Running": True}, "RestartCount": 0,
            "Mounts": [{"Destination": "/etc/nginx/conf.d", "Source": str(source),
                        "Type": "bind", "RW": False}],
        }]
        calls = []
        def fake_docker(*args):
            calls.append(args)
            if args[0] == "ps":
                return (container + "\n").encode()
            if args[0] == "inspect":
                return json.dumps(state).encode()
            if args == ("exec", container, "nginx", "-t"):
                return b""
            raise AssertionError(f"unexpected Docker invocation: {args}")
        with patch("sys.argv", ["guard", "b1", str(root), image, phase,
                                "--expected-container", container]), patch.object(
            guard, "docker", side_effect=fake_docker
        ):
            guard.main()
        self.assertEqual(calls[-1], ("exec", container, "nginx", "-t"))
