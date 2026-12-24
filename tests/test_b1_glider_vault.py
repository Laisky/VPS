"""B1 Glider vault migration preserves all native service topology."""
import unittest
from glider_vault_fixture import assert_frozen_services, assert_vault_routing

class B1GliderVaultTests(unittest.TestCase):
    def test_frozen_services(self):
        assert_frozen_services(self, "b1", ("glider", "glider-isp", "glider-sg", "glider-warp"))

    def test_selected_config_never_crosses_instances_or_accepts_literal_refs(self):
        assert_vault_routing(self, "b1", ("glider", "glider-isp", "glider-sg", "glider-warp"))

if __name__ == "__main__":
    unittest.main()
