"""Frozen pre-migration behavior contract for b1 PostgreSQL."""
import unittest
from pathlib import Path

from vault_model_fixture import assert_vault_contract

ROOT = Path(__file__).resolve().parents[1]


class B1PostgreVaultTests(unittest.TestCase):
    def test_vault_reference_and_frozen_legacy_model(self):
        assert_vault_contract(
            self, ROOT, 'b1-docker-compose.yml', "postgre", 'tests/fixtures/b1-postgre-before.json',
            'postgre/required.env', 'postgre/b1.env', {'POSTGRES_USER': 'op://configs/Database/postgre-b1/user', 'POSTGRES_PASSWORD': 'op://configs/Database/postgre-b1/password'},
            {"POSTGRES_USER": "fixture-user",
             "POSTGRES_PASSWORD": "fixture password #hash $literal"},
        )


if __name__ == "__main__":
    unittest.main()
