"""Home Glider vault migration preserves native service topology."""
import unittest
from glider_vault_fixture import assert_frozen_services, assert_vault_routing

class HomeGliderVaultTests(unittest.TestCase):
    def test_frozen_services(self):
        assert_frozen_services(self, "home", ("glider", "glider-gfw"))

    def test_selected_config_never_crosses_instances_or_accepts_literal_refs(self):
        assert_vault_routing(self, "home", ("glider", "glider-gfw"))

if __name__ == "__main__":
    unittest.main()
