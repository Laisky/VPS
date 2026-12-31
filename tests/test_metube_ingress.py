"""Native local proxy acceptance with synthetic responses and no live traffic."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
NGINX = ROOT / "configs/b1/nginx"


@unittest.skipUnless(shutil.which("nginx") and shutil.which("openssl"), "native tools required")
class TenantIngressTests(unittest.TestCase):
    def test_cache_and_log_contract(self):
        seen = []

        class Backend(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Cookie"), self.headers.get("Authorization")))
                code = 401 if self.path == "/chunk-ERROR123.js" else 304 if self.path == "/styles-CACHED12.css" else 200
                self.send_response(code)
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                if code != 304:
                    self.wfile.write(b"synthetic response")

            def log_message(self, *_):
                pass

        backend = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
        thread = threading.Thread(target=backend.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(backend.server_close)
        self.addCleanup(backend.shutdown)
        with tempfile.TemporaryDirectory(prefix="metube-ingress-contract-") as tmp:
            d = Path(tmp)
            cert, key = d / "cert.pem", d / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-days", "1", "-subj", "/CN=127.0.0.1",
                            "-addext", "subjectAltName=IP:127.0.0.1", "-out", str(cert),
                            "-keyout", str(key)], check=True, capture_output=True, timeout=15)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            conf = (NGINX / "yt.conf").read_text()
            conf = re.sub(r"(?m)^\s*listen \[::\][^;]*;\n", "", conf)
            conf = conf.replace("listen 443 ssl;", f"listen 127.0.0.1:{port} ssl;")
            conf = re.sub(r"ssl_certificate [^;]+;", f"ssl_certificate {cert};", conf)
            conf = re.sub(r"ssl_certificate_key [^;]+;", f"ssl_certificate_key {key};", conf)
            conf = conf.replace("/var/log/nginx/yt.log", str(d / "yt.log"))
            conf = conf.replace("/etc/nginx/ingress-observability/*.conf", str(d / "empty.conf"))
            (d / "empty.conf").write_text("# no external telemetry in fixture\n")
            conf = re.sub(r"proxy_pass http://[^;]+;", f"proxy_pass http://127.0.0.1:{backend.server_port};", conf)
            config = d / "nginx.conf"
            temp_paths = "\n".join(f"{kind}_temp_path {d}/{kind};" for kind in
                                   ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
            config.write_text(f"pid {d}/nginx.pid; error_log {d}/error.log; events {{}} http {{\n"
                              f"access_log {d}/access.log;\n{temp_paths}\n"
                              + (NGINX / "00-ingress-observability-format.conf").read_text()
                              + conf + f"\nserver {{ listen 127.0.0.1:{port} ssl; server_name sibling.fixture; "
                              f"ssl_certificate {cert}; ssl_certificate_key {key}; "
                              "return 200 'sibling'; }\n}")
            subprocess.run(["nginx", "-p", str(d), "-c", str(config), "-t"],
                           check=True, timeout=15)
            proc = subprocess.Popen(["nginx", "-p", str(d), "-c", str(config), "-g", "daemon off;"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                def request(path, host="yt.laisky.com"):
                    with closing(http.client.HTTPSConnection("127.0.0.1", port, timeout=3,
                                                     context=ssl.create_default_context(cafile=str(cert)))) as conn:
                        conn.request("GET", path, headers={"Host": host, "Cookie": "session=synthetic",
                                                          "Authorization": "Bearer synthetic"})
                        res = conn.getresponse()
                        return res.status, res.getheader("Cache-Control"), res.read()

                for _ in range(40):
                    try:
                        request("/")
                        break
                    except OSError:
                        time.sleep(.05)
                else:
                    self.fail("fixture was not ready")

                for path in ("/", "/auth/sign-in", "/auth/sso/callback?code=fixture-sensitive-code",
                             "/api/history", "/download/fixture-opaque-id", "/custom-service-worker.js"):
                    self.assertEqual(request(path)[:2], (200, "private, no-store"))
                digest = "abcd" + "0" * 60
                self.assertEqual(request("/download/ab/cd/" + digest)[:2], (200, "public, max-age=3600, immutable"))
                self.assertEqual(request("/main-ASDF1234.js")[:2], (200, "public, max-age=31536000, immutable"))
                self.assertEqual(request("/styles-CACHED12.css")[:2], (304, "public, max-age=31536000, immutable"))
                self.assertEqual(request("/chunk-ERROR123.js")[:2], (401, "private, no-store"))
                self.assertEqual(request("/", "sibling.fixture"), (200, None, b"sibling"))
                self.assertTrue(all(cookie == "session=synthetic" and auth is None for _, cookie, auth in seen))
            finally:
                proc.terminate()
                proc.wait(timeout=10)

            logs = (d / "yt.log").read_text()
            self.assertNotIn("fixture-sensitive-code", logs)
            self.assertNotIn("fixture-opaque-id", logs)
            self.assertNotIn("session=synthetic", logs)
            self.assertIn('"site":"yt.laisky.com"', logs)


if __name__ == "__main__":
    unittest.main()
