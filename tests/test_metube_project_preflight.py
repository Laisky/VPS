"""Source-only release/config guard for dynamic tenant project quotas."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("metube_preflight", ROOT/"scripts/metube-storage-preflight.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class ProjectPreflightTests(unittest.TestCase):
    def test_release_requires_immutable_image_and_exact_helper_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp)/"release.env"
            valid = "METUBE_TENANT_IMAGE=ghcr.io/laisky/metube:version@sha256:" + "a"*64 + "\nMETUBE_QUOTA_HELPER_SHA256=" + "b"*64 + "\n"
            release.write_text(valid)
            self.assertEqual(mod.validate_release(release)["METUBE_QUOTA_HELPER_SHA256"], "b"*64)
            for invalid in (valid.replace("@sha256:"+"a"*64, ""), valid.splitlines()[0], valid+"OTHER=1\n", valid.replace("b"*64, "not-a-digest")):
                release.write_text(invalid)
                with self.assertRaises(ValueError):
                    mod.validate_release(release)

    def test_allocator_is_local_and_pool_scoped(self):
        unit = (ROOT/"configs/home/metube/metube-quota.service").read_text()
        for expected in ("RequiresMountsFor=/var/lib/metube-quota-pool", "NoNewPrivileges=true", "ProtectSystem=strict",
                         "RestrictAddressFamilies=AF_UNIX", "ReadWritePaths=/var/lib/metube-quota-pool /run/metube-quota",
                         "RuntimeDirectoryMode=0750", "UMask=0077", "TasksMax=16"):
            self.assertIn(expected, unit)
        self.assertNotIn("docker.sock", unit)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                mod.verify_pool(Path(tmp), Path(tmp)/"ordinary-file")


if __name__ == "__main__":
    unittest.main()
