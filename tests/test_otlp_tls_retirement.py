"""Final private telemetry receivers preserve exact auth, queue and data model."""
import json
import pathlib
import unittest
import yaml
ROOT = pathlib.Path(__file__).resolve().parents[1]
def read(p):
    return (ROOT/p).read_text()
class RetirementTests(unittest.TestCase):
    def test_edge_primary_loopback_and_no_tls_mount_or_publish(self):
        config=json.loads(read("configs/b1/observability/edge-private.json"))["settings"]["otlp"]
        service=json.loads(read("compose/observability/b1-edge.json"))["services"]["edge"]
        self.assertEqual(config["listen_addr"],"127.0.0.1:0")
        self.assertNotIn("tls_cert_file",config)
        self.assertNotIn("tls_key_file",config)
        self.assertEqual(config["private_http_listen_addr"],"172.19.255.250:4319")
        self.assertEqual(service["ports"],["100.122.41.16:18088:8080"])
        self.assertNotIn("/run/observability",[v["target"] for v in service["volumes"]])
        self.assertEqual(config["destinations"][0]["bearer_token_env"],"GO_FLUENTD_HOME_TOKEN")
        self.assertEqual(config["bearer_token_env"],"GO_FLUENTD_OTLP_TOKEN")
    def test_gateway_private_only_exact_bound_port(self):
        config=yaml.safe_load(read("configs/home/observability/gateway.yaml"))
        service=yaml.safe_load(read("home-docker-compose.yml"))["services"]["observability-gateway"]
        self.assertEqual(set(config["receivers"]),{"otlp/private"})
        for pipeline in config["service"]["pipelines"].values():
            self.assertEqual(pipeline["receivers"],["otlp/private"])
        self.assertEqual(service["ports"],["100.69.166.78:14328:4319","100.69.166.78:18888:8888"])
        self.assertNotIn("/run/observability",[v["target"] for v in service["volumes"]])
        self.assertEqual(config["extensions"]["bearertokenauth"],{"token":"${env:HOME_TOKEN}"})
if __name__=='__main__': unittest.main()
