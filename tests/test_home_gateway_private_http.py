"""Additive private authenticated OTLP receiver, preserve legacy TLS and data queues."""
import copy
import json
from pathlib import Path
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]


class HomePrivateHTTPTests(unittest.TestCase):
    def test_same_pipelines_and_legacy_receiver(self):
        before=json.loads((ROOT/"tests/fixtures/home-gateway-legacy-tls.json").read_text())["gateway"]
        after=yaml.safe_load((ROOT/"configs/home/observability/gateway.yaml").read_text())
        private=after["receivers"].pop("otlp/private")
        self.assertEqual(private,{"protocols":{"http":{"endpoint":"0.0.0.0:4319",
            "max_request_body_size":8388608,"auth":{"authenticator":"bearertokenauth"}}}})
        for pipeline in after["service"]["pipelines"].values():
            self.assertEqual(pipeline["receivers"],["otlp/private"])
            pipeline["receivers"]=["otlp"]
        after["receivers"]["otlp"]=before["receivers"]["otlp"]
        self.assertEqual(before,after)

    def test_narrow_ingress_guard_is_pre_dnat_and_no_global_policy(self):
        rules=(ROOT/"configs/home/observability/home-private-ingress.nft").read_text()
        self.assertIn("hook prerouting priority -310; policy accept",rules)
        self.assertNotIn("flush ruleset", "\n".join(x for x in rules.splitlines() if not x.startswith("#")))
        drops=[line for line in rules.splitlines() if line.startswith("add rule")]
        self.assertEqual(len(drops),2)
        self.assertTrue(all("ip daddr 100.69.166.78 tcp dport 14328" in line and " drop " in line for line in drops))
        self.assertIn('iifname != "tailscale0"', drops[0])
        self.assertIn("ip saddr != 100.122.41.16",drops[1])
        unit=(ROOT/"configs/home/observability/home-private-ingress.service").read_text()
        self.assertIn("Before=docker.service",unit)
        self.assertNotIn("RequiredBy=docker.service",unit)

    def test_exact_host_publish_and_same_persistent_mount(self):
        before=json.loads((ROOT/"tests/fixtures/home-gateway-legacy-tls.json").read_text())["service"]
        after=yaml.safe_load((ROOT/"compose/home.yml").read_text())["services"]["observability-gateway"]
        self.assertEqual(after["environment"].pop("RAMJET_PYTHON_OTLP_TOKEN"), "${VPS_RESOLVED_HOME_RAMJET_TELEMETRY_TOKEN}")
        self.assertEqual(after["command"].pop(), "--config=${VPS_RESOLVED_HOME_RAMJET_TELEMETRY_CONFIG:-/etc/otelcol/ramjet-python-disabled.yml}")
        self.assertEqual(after["networks"].pop("ramjet-telemetry"), {"aliases": ["observability-ramjet"]})
        for target in ("ramjet-python-disabled.yml", "ramjet-python-receiver.yml"):
            mount = next(v for v in after["volumes"] if v["target"] == "/etc/otelcol/" + target)
            self.assertTrue(mount["read_only"])
            self.assertFalse(mount["bind"]["create_host_path"])
            after["volumes"].remove(mount)
        self.assertEqual(after["ports"],["100.69.166.78:14328:4319","100.69.166.78:18888:8888"])
        after["ports"].remove("100.69.166.78:14328:4319")
        after["ports"].insert(0,"100.69.166.78:14318:4318")
        self.assertNotIn("/run/observability",[v["target"] for v in after["volumes"]])
        after["volumes"].insert(1,before["volumes"][1])
        self.assertEqual(after["volumes"][0]["source"],"./configs/home/observability/gateway.yaml")
        after["volumes"][0]["source"]=before["volumes"][0]["source"]
        self.assertEqual(after["env_file"], ["./configs/home/observability/gateway-required.env"])
        after["env_file"] = before["env_file"]
        self.assertEqual(before,after)


if __name__=="__main__":
    unittest.main()
