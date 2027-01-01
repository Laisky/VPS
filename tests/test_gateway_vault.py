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
        }, "ramjet-telemetry": {"driver": "bridge", "internal": True}}
        self.assertEqual(yaml.safe_load((ROOT / "compose/home.yml").read_text())["networks"], networks)
        def normalize_private_receiver(current, legacy):
            self.assertEqual(current["environment"].pop("RAMJET_PYTHON_OTLP_TOKEN"), "")
            self.assertEqual(current["command"].pop(), "--config=/etc/otelcol/ramjet-python-disabled.yml")
            self.assertEqual(current["networks"].pop("ramjet-telemetry"), {"aliases": ["observability-ramjet"]})
            for target in ("ramjet-python-disabled.yml", "ramjet-python-receiver.yml"):
                mount = next(v for v in current["volumes"] if v["target"] == "/etc/otelcol/" + target)
                self.assertTrue(mount["read_only"])
                self.assertFalse(mount["bind"]["create_host_path"])
                current["volumes"].remove(mount)

            # The sole approved additive differences are pinned by the native
            # receiver test and this exact rendered publish/path assertion.
            extra = [p for p in current["ports"] if p not in legacy["ports"]]
            self.assertEqual(len(extra), 1)
            self.assertEqual(extra[0]["host_ip"], "100.69.166.78")
            self.assertEqual(str(extra[0]["published"]), "14328")
            self.assertEqual(extra[0]["target"], 4319)
            self.assertEqual(extra[0]["protocol"], "tcp")
            current["ports"].remove(extra[0])
            old_tls=[p for p in legacy["ports"] if str(p["published"])=="14318"]
            self.assertEqual(len(old_tls),1)
            self.assertNotIn(old_tls[0],current["ports"])
            current["ports"].insert(0,old_tls[0])
            old_mount=[v for v in legacy["volumes"] if v["target"]=="/run/observability"]
            self.assertEqual(len(old_mount),1)
            self.assertFalse(any(v["target"]=="/run/observability" for v in current["volumes"]))
            current["volumes"].insert(1,old_mount[0])
            config = [v for v in current["volumes"] if v["target"] == "/etc/otelcol/config.yaml"]
            old = [v for v in legacy["volumes"] if v["target"] == "/etc/otelcol/config.yaml"]
            self.assertEqual(len(config), 1)
            self.assertEqual(len(old), 1)
            self.assertEqual(Path(config[0]["source"]).parts[-2:], ("observability", "gateway.yaml"))
            config[0]["source"] = old[0]["source"]

        assert_vault_contract(
            self, ROOT, "compose/home.yml", "observability-gateway",
            "tests/fixtures/home-observability-gateway-before.json",
            "configs/home/observability/gateway-required.env", "configs/home/observability/home-gateway.env",
            {"HOME_TOKEN": "op://configs/3nk3jouw2r4o4dgran5efjdxoa/quccruljss6ekozptriwa5x5be"},
            {"HOME_TOKEN": "fixture token #hash $literal"},
            top_level={"networks": networks}, normalize_current=normalize_private_receiver,
        )


if __name__ == "__main__":
    unittest.main()
