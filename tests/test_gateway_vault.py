"""Home observability gateway credential migration, exact native model."""
import unittest
from pathlib import Path
import yaml
from vault_model_fixture import assert_vault_contract

ROOT = Path(__file__).resolve().parents[1]


class GatewayVaultTests(unittest.TestCase):
    def test_matches_frozen_legacy_model(self):
        networks = {"observability-home": {
            "external": True, "name": "observability-qualification_default",
        }}
        self.assertEqual(yaml.safe_load((ROOT / "home-docker-compose.yml").read_text())["networks"], networks)
        assert_vault_contract(
            self, ROOT, "home-docker-compose.yml", "observability-gateway",
            "tests/fixtures/home-observability-gateway-before.json",
            "observability/gateway-required.env", "observability/home-gateway.env",
            {"HOME_TOKEN": "op://configs/3nk3jouw2r4o4dgran5efjdxoa/quccruljss6ekozptriwa5x5be"},
            {"HOME_TOKEN": "fixture token #hash $literal"},
            top_level={"networks": networks},
        )


if __name__ == "__main__":
    unittest.main()
