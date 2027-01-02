"""Frozen Home Grafana configuration and vault-resolution contract."""
import unittest
from pathlib import Path

import yaml

from vault_model_fixture import assert_vault_contract

ROOT = Path(__file__).resolve().parents[1]


class GrafanaVaultTests(unittest.TestCase):
    def test_matches_frozen_legacy_model(self):
        networks = {"observability-home": {
            "external": True, "name": "observability-qualification_default",
        }, "ramjet-telemetry": {"driver": "bridge", "internal": True}}
        self.assertEqual(
            yaml.safe_load((ROOT / "compose/home.yml").read_text())["networks"],
            networks,
        )
        def normalize_canonical_mounts(current, legacy):
            for target, suffix in (("/etc/grafana/provisioning", "provisioning"), ("/var/lib/grafana/dashboards", "dashboards")):
                new = next(v for v in current["volumes"] if v["target"] == target)
                old = next(v for v in legacy["volumes"] if v["target"] == target)
                self.assertEqual(Path(new["source"]).parts[-5:], ("configs", "home", "observability", "grafana", suffix))
                new["source"] = old["source"]

        assert_vault_contract(
            self, ROOT, "compose/home.yml", "observability-grafana",
            "tests/fixtures/home-grafana-before.json",
            "configs/home/observability/grafana-required.env",
            "configs/home/observability/home-grafana.env",
            {"GF_SECURITY_ADMIN_PASSWORD": "op://configs/llqe2a7fcvzqdeclswlo3skg6e/wzek7c4ymli7a2y35zudtx6vva"},
            {"GF_SECURITY_ADMIN_PASSWORD": "fixture password #hash $literal"},
            top_level={"networks": networks}, normalize_current=normalize_canonical_mounts,
        )


if __name__ == "__main__":
    unittest.main()
