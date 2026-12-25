"""Frozen pre-migration behavior contract for b1 PostgreSQL."""
import unittest
from pathlib import Path

from vault_model_fixture import assert_vault_contract

ROOT = Path(__file__).resolve().parents[1]


class B1PostgreVaultTests(unittest.TestCase):
    def test_vault_reference_and_frozen_legacy_model(self):
        assert_vault_contract(
            self, ROOT, 'b1-docker-compose.yml', "postgre", 'tests/fixtures/b1-postgre-before.json',
            'configs/common/postgre/required.env', 'configs/b1/postgre/credentials.env', {'POSTGRES_USER': 'op://configs/zzwnubd5njjqukhrrrvmfzwyuy/h4faazjv6bgh2pjcsxshjzvovm', 'POSTGRES_PASSWORD': 'op://configs/zzwnubd5njjqukhrrrvmfzwyuy/54hxtpr2qwc36b5jzzixt6rd4m'},
            {"POSTGRES_USER": "fixture-user",
             "POSTGRES_PASSWORD": "fixture password #hash $literal"},
        )


if __name__ == "__main__":
    unittest.main()
