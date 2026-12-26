"""Exercise the configured DNS health probe through a real HTTP endpoint."""
import http.server
import os
from pathlib import Path
import subprocess
import socket
import threading
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class TestDNSHealthcheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check = yaml.safe_load((ROOT / "compose/b1.yml").read_text())["services"]["doh"]["healthcheck"]
        assert check["test"][0] == "CMD-SHELL"
        cls.command = check["test"][1].replace("$$", "$")

    def probe(self, status, body):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.server.paths.append(self.path)
                self.send_response(status)
                self.send_header("Content-Type", "application/dns-json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.paths = []
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            env = dict(os.environ, DOH_SERVER_LISTEN=f"0.0.0.0:{server.server_port}", DOH_HTTP_PREFIX="/test-query")
            result = subprocess.run(["sh", "-c", self.command], env=env, capture_output=True, timeout=5)
            self.assertEqual(server.paths, ["/test-query?name=google.com&type=A"])
            return result.returncode
        finally:
            server.shutdown()
            t.join()
            server.server_close()

    def test_resolved_dns(self):
        self.assertEqual(self.probe(200, b'{"Status":0,"Answer":[{"type":1,"data":"192.0.2.7"}]}'), 0)

    def test_http_error(self):
        self.assertNotEqual(self.probe(503, b'{"Status":0,"Answer":[{}]}'), 0)

    def test_dns_error(self):
        self.assertNotEqual(self.probe(200, b'{"Status":2,"Answer":[]}'), 0)

    def test_missing_dns_payload(self):
        self.assertNotEqual(self.probe(200, b'hello'), 0)

    def test_connection_failure(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            env = dict(os.environ, DOH_SERVER_LISTEN=f"0.0.0.0:{sock.getsockname()[1]}", DOH_HTTP_PREFIX="/test-query")
            result = subprocess.run(["sh", "-c", self.command], env=env, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)

    def test_empty_answer(self):
        self.assertNotEqual(self.probe(200, b'{"Status":0,"Answer":[]}'), 0)


if __name__ == "__main__":
    unittest.main()
