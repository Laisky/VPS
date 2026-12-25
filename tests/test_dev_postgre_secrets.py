"""Frozen pre-migration behavior contract for dev PostgreSQL."""
import unittest
from pathlib import Path

from vault_model_fixture import assert_vault_contract

ROOT = Path(__file__).resolve().parents[1]


class DevPostgreSecretsTests(unittest.TestCase):
    def test_vault_reference_and_frozen_legacy_model(self):
        assert_vault_contract(
            self, ROOT, 'dev-docker-compose.yml', "postgre", 'tests/fixtures/dev-postgre-before.json',
            'configs/common/postgre/required.env', 'configs/dev/postgre/credentials.env', {'POSTGRES_USER': 'op://configs/vps-dev-postgre/username', 'POSTGRES_PASSWORD': 'op://configs/vps-dev-postgre/password'},
            {"POSTGRES_USER": "fixture-user",
             "POSTGRES_PASSWORD": "fixture password #hash $literal"},
        )


if __name__ == "__main__":
    unittest.main()
