"""Frozen B1 Tinyproxy credential-source behavior contract."""
import unittest
from pathlib import Path

from vault_model_fixture import assert_vault_contract

ROOT = Path(__file__).resolve().parents[1]


class TinyproxyVaultTests(unittest.TestCase):
    def test_vault_reference_and_frozen_legacy_model(self):
        assert_vault_contract(
            self, ROOT, "b1-docker-compose.yml", "proxy_bbt", 'tests/fixtures/b1-tinyproxy-before.json',
            "configs/b1/tinyproxy/required.env", "configs/b1/tinyproxy/credentials.env", {'AUTH_USER': 'op://configs/vps-b1-tinyproxy/username', 'AUTH_PASSWORD': 'op://configs/vps-b1-tinyproxy/password'},
            {"AUTH_USER": "fixture-user", "AUTH_PASSWORD": "fixture password #hash $literal"},
        )


if __name__ == "__main__":
    unittest.main()
