"""The additive cutover keeps live old source files unchanged until recreation."""
from pathlib import Path
import hashlib
import json
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]
B1={
    "haproxy/b1.cfg":"configs/b1/haproxy/haproxy.cfg",
    "pccs/default.json":"configs/b1/pccs/default.json",
    "pccs/custom-environment-variables.json":"configs/b1/pccs/custom-environment-variables.json",
    "redis/b1.conf":"configs/b1/redis/redis.conf",
}
HOME={f"observability/{name}":f"configs/home/observability/{name}" for name in (
    "gateway.yaml","legacy-home-collector.yaml","gateway-required.env","grafana-required.env",
    "legacy-collector-required.env","home-gateway.env","home-grafana.env","home-legacy-collector.env",
    "home-private-ingress.nft","home-private-ingress.service")}
HISTORICAL={
 "promscrape.yaml":"d6184a234796eaefc6cf93c5c8e6df90696475016a5b884cc8a6d988ea79ee90",
 "grafana/provisioning/dashboards/observability.yaml":"90db2c01474cef78a414ed76be1cee629c97bec2112ee219a2ac1ec74aee8782",
 "grafana/provisioning/datasources/observability.yaml":"528741c3e5d916680db3bdc42b0cd44c132af87b7e502acd2d7336e82f8bff8b",
 "grafana/dashboards/pipeline.json":"f945ea31fd26b645c1424a183e9284298c8ee4323a2920a72ab0c5ac25f24e20",
}
class CanonicalPathCutoverTests(unittest.TestCase):
    def test_legacy_sources_preserved_and_canonical_bytes_identical(self):
        for old,new in {**B1,**HOME,"observability/edge-private.json":"configs/b1/observability/edge-private.json"}.items():
            with self.subTest(source=old):
                self.assertTrue((ROOT/old).is_file())
                self.assertTrue((ROOT/new).is_file() and not (ROOT/new).is_symlink())
                self.assertEqual(hashlib.sha256((ROOT/old).read_bytes()).digest(),
                                 hashlib.sha256((ROOT/new).read_bytes()).digest())
    def test_exact_historical_public_metrics_grafana_source_inventory(self):
        root=ROOT/"configs/home/observability"
        for name,digest in HISTORICAL.items():
            with self.subTest(source=name):
                self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),digest)
                self.assertFalse((root/name).is_symlink())
        actual={str(p.relative_to(root)) for p in (root/"grafana").rglob("*") if p.is_file()}
        self.assertEqual(actual,{p for p in HISTORICAL if p.startswith("grafana/")})
    def test_selected_native_bind_paths_only(self):
        for host,service,target,source in [
             ("b1","haproxy","/etc/haproxy/b1.cfg","configs/b1/haproxy/haproxy.cfg"),
             ("b1","pccs","/opt/intel/pccs/config/default.json","configs/b1/pccs/default.json"),
             ("b1","redis","/usr/local/etc/redis/redis.conf","configs/b1/redis/redis.conf"),
             ("home","otel-collector","/etc/otel-collector-config.yaml","configs/home/observability/legacy-home-collector.yaml"),
             ("home","observability-gateway","/etc/otelcol/config.yaml","configs/home/observability/gateway.yaml"),
             ("home","observability-victoria-metrics","/etc/promscrape.yaml","configs/home/observability/promscrape.yaml"),
             ("home","observability-grafana","/etc/grafana/provisioning","configs/home/observability/grafana/provisioning"),
             ("home","observability-grafana","/var/lib/grafana/dashboards","configs/home/observability/grafana/dashboards")]:
            with self.subTest(service=service,target=target):
                svc=yaml.safe_load((ROOT/f"compose/{host}.yml").read_text())["services"][service]
                selected=[m for m in svc["volumes"] if isinstance(m,dict) and m.get("target")==target]
                self.assertEqual(len(selected),1)
                m=selected[0]
                self.assertEqual(m["source"],"./"+source)
                self.assertTrue(m["read_only"])
                self.assertFalse(m["bind"]["create_host_path"])
    def test_edge_role_persistent_model_exact_except_canonical_file(self):
        a=json.loads((ROOT/"observability/edge-private.compose.json").read_text())
        b=json.loads((ROOT/"compose/observability/b1-edge.json").read_text())
        a["services"]["edge"]["volumes"][0]["source"]="./configs/b1/observability/edge-private.json"
        self.assertEqual(a,b)
