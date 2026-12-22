"""Frozen live-model invariants for the private B1 OTLP transition."""
import copy
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load(path):
    return json.loads((ROOT / path).read_text())


class EdgePrivateTest(unittest.TestCase):
    def test_native_config_only_transport_changes(self):
        old, _ = load("tests/fixtures/observability-edge-legacy.json")
        actual = load("observability/edge-private.json")
        expected = copy.deepcopy(old)
        otlp = expected["settings"]["otlp"]
        otlp["private_http_listen_addr"] = "eth1:4319"
        dest = otlp["destinations"][0]
        self.assertEqual(dest["id"], "home-observability-v1")
        for signal in ("logs", "metrics", "traces"):
            dest[signal + "_endpoint"] = "http://100.69.166.78:14328/v1/" + signal
        del dest["ca_file"]
        self.assertEqual(actual, expected)

    def test_exact_legacy_service_and_private_network(self):
        _, old = load("tests/fixtures/observability-edge-legacy.json")
        actual = load("observability/edge-private.compose.json")
        expected = copy.deepcopy(old)
        expected["name"] = "observability-qualification"
        edge = expected["services"]["edge"]
        edge["image"] = "$"+"{VPS_EDGE_IMAGE:?Set the independently verified immutable Go Fluentd image}"
        edge["user"] = "1000:1000"
        edge["environment"].update({
            "GO_FLUENTD_OTLP_TOKEN": "$"+"{VPS_RESOLVED_GO_FLUENTD_OTLP_TOKEN:?Resolve existing B1 edge token using op run}",
            "GO_FLUENTD_HOME_TOKEN": "$"+"{VPS_RESOLVED_GO_FLUENTD_HOME_TOKEN:?Resolve existing Home gateway token using op run}",
            "NO_PROXY": "100.69.166.78",
        })
        edge["ports"] = ["100.122.41.16:14319:4318", "100.122.41.16:18088:8080"]
        edge["volumes"] = [
            {"type": "bind", "source": "./edge-private.json", "target": "/etc/edge.json", "read_only": True, "bind": {"create_host_path": False}},
            {"type": "bind", "source": "/opt/configs/observability/secrets", "target": "/run/observability", "read_only": True, "bind": {"create_host_path": False}},
            {"type": "bind", "source": "/home/laisky/observability-state/task20261017-07-active/edge-live", "target": "/state", "bind": {"create_host_path": False}},
        ]
        edge["networks"] = {"default": {"interface_name": "eth0"}, "vps": {"interface_name": "eth1", "aliases": ["observability-edge"]}}
        expected["networks"] = {"default": {"external": True, "name": "observability-qualification_default"}, "vps": {"external": True, "name": "vps_default"}}
        self.assertEqual(actual, expected)

    def test_canonical_refs(self):
        self.assertEqual(
            (ROOT / "observability/b1-edge-server.env").read_text().splitlines(),
            [
                "VPS_OP_GO_FLUENTD_OTLP_TOKEN=op://configs/atssm4bh4xba3bej24w5fgjjde/fxjjnzc2h7le3w5i6fo334mzty",
                "VPS_OP_GO_FLUENTD_HOME_TOKEN=op://configs/3nk3jouw2r4o4dgran5efjdxoa/quccruljss6ekozptriwa5x5be",
            ],
        )


if __name__ == "__main__":
    unittest.main()
