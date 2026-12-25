"""Frozen Home and FS MinIO behavior contracts."""
import json
import unittest
from pathlib import Path

from vault_model_fixture import assert_vault_contract

ROOT = Path(__file__).resolve().parents[1]


class MinioVaultTests(unittest.TestCase):
    def test_both_hosts_match_frozen_legacy_models(self):
        credentials = {"MINIO_ROOT_USER": "fixture-user",
                       "MINIO_ROOT_PASSWORD": "fixture password #hash $literal"}
        refs = {"home": {'MINIO_ROOT_USER': 'op://configs/vps-home-minio/username', 'MINIO_ROOT_PASSWORD': 'op://configs/vps-home-minio/password'}, "fs": {'MINIO_ROOT_USER': 'op://configs/vps-fs-minio/username', 'MINIO_ROOT_PASSWORD': 'op://configs/vps-fs-minio/password'}}
        for host in ("home", "fs"):
            with self.subTest(host=host):
                additions = (json.loads((ROOT / "tests/fixtures/fs-minio-legacy-public-values.json").read_text())
                             if host == "fs" else None)
                assert_vault_contract(
                    self, ROOT, f"{host}-docker-compose.yml", "minio",
                    f"tests/fixtures/{host}-minio-before.json",
                    "configs/common/minio/required.env", f"configs/{host}/minio/credentials.env",
                    refs[host], credentials, additions,
                )


if __name__ == "__main__":
    unittest.main()
