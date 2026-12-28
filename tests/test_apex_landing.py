"""Public apex activation: source contracts and isolated native reverse proxy."""
import http.client
import json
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
NGINX = ROOT / "configs/b1/nginx"


def read_config():
    return (NGINX / "landing.conf").read_text()


class ApexLandingTests(unittest.TestCase):
    def test_public_host_and_landing_metadata_only(self):
        text = read_config()
        cv = (NGINX / "cv.conf").read_text()
        self.assertEqual(re.findall(r"^\s*server_name ([^;]+);", text, re.M), ["laisky.com"] * 2)
        self.assertEqual(re.findall(r"^\s*proxy_pass ([^;]+);", text, re.M),
                         re.findall(r"^\s*proxy_pass ([^;]+);", cv, re.M))
        self.assertEqual(text.count("proxy_pass "), 1)
        self.assertIn("limit_except GET", text)
        self.assertIn('proxy_set_header Cookie "";', text)
        self.assertIn('proxy_set_header Authorization "";', text)
        self.assertEqual(text.count("return 302 https://blog.laisky.com$request_uri;"), 3)
        sites = json.loads((ROOT / "configs/common/go-ramjet/settings.json").read_text())["web"]["sites"]
        landing = [site for site in sites if site.get("id") == "landing"]
        self.assertEqual(len(landing), 1)
        self.assertEqual(landing[0]["hosts"], ["laisky.com"])
        self.assertEqual(landing[0]["theme"], "landing")
        self.assertEqual(landing[0]["favicon"], "/landing-icon.png")
        self.assertNotIn("path_prefixes", landing[0])
        self.assertEqual([site["theme"] for site in sites if site not in landing], ["chat", "cv"])

    @unittest.skipUnless(shutil.which("nginx") and shutil.which("openssl"),
                         "native local nginx and openssl required")
    def test_actual_isolated_https_routes(self):
        """Only a disposable local listener and mock app; no runtime config or credentials."""
        records = []

        class Mock(BaseHTTPRequestHandler):
            def do_GET(self):
                records.append((self.command, self.path, self.headers.get("Host"),
                                self.headers.get("Cookie"), self.headers.get("Authorization"), self.headers.get("Accept")))
                self.send_response(404 if "missing-" in self.path else 200)
                self.end_headers()
                self.wfile.write(b"fixture landing")

            do_HEAD = do_GET
            do_POST = do_GET

            def log_message(self, *_):
                pass

        backend = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        threading.Thread(target=backend.serve_forever, daemon=True).start()

        def free_port():
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                return s.getsockname()[1]

        with tempfile.TemporaryDirectory(prefix="apex-landing-fixture-") as directory:
            root = Path(directory)
            cert, key = root / "fixture.crt", root / "fixture.key"
            result = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
                                     "-nodes", "-subj", "/CN=127.0.0.1", "-days", "1",
                                     "-addext", "subjectAltName=IP:127.0.0.1",
                                     "-keyout", str(key), "-out", str(cert)],
                                    capture_output=True)
            self.assertEqual(result.returncode, 0)
            plain, tls = free_port(), free_port()
            diagnostics = root / "private-diagnostics.inc"
            diagnostics.write_text((NGINX / "private-diagnostics.inc").read_text())
            (root / "ingress.conf").write_text("# synthetic telemetry only\n")

            def fixture_config(text):
                # Substitute only listeners, synthetic TLS/log paths and the
                # actual upstream target; leave routing decision logic intact.
                text = re.sub(r"(?m)^\s*listen \[::\][^;]*;\n", "", text)
                text = re.sub(r"(?m)^(\s*)listen 80;", rf"\1listen 127.0.0.1:{plain};", text)
                text = re.sub(r"(?m)^(\s*)listen 443 ssl;", rf"\1listen 127.0.0.1:{tls} ssl;", text)
                text = re.sub(r"ssl_certificate [^;]+;", f"ssl_certificate {cert};", text)
                text = re.sub(r"ssl_certificate_key [^;]+;", f"ssl_certificate_key {key};", text)
                text = text.replace("/etc/nginx/conf.d/private-diagnostics.inc", str(diagnostics))
                text = text.replace("/etc/nginx/ingress-observability/*.conf", str(root / "ingress.conf"))
                text = re.sub(r"(access_log|error_log) /var/log/nginx/[^;]+;",
                              rf"\1 {root}/fixture.log;", text)
                text = re.sub(r"proxy_pass http://[^;]+;",
                              f"proxy_pass http://127.0.0.1:{backend.server_port};", text)
                return text

            # The first two wildcard Blog vhosts remain exactly as source;
            # the existing Blog host itself is guaranteed by the frozen route
            # digest test. Compare its historical redirect via wildcard.
            blog = (NGINX / "blog.conf").read_text()
            wildcard = blog[:blog.index("server {", blog.index("server {", blog.index("server {") + 1) + 1)]
            config = root / "nginx.conf"
            prefix = (f"pid {root}/nginx.pid;\nerror_log {root}/err.log;\n"
                      f"events {{ worker_connections 64; }}\n"
                      f"http {{ access_log {root}/access.log; client_body_temp_path {root}/body;\n"
                      f"proxy_temp_path {root}/proxy;\n"
                      f"fastcgi_temp_path {root}/fastcgi;\n"
                      f"uwsgi_temp_path {root}/uwsgi;\n"
                      f"scgi_temp_path {root}/scgi;\n")

            def launch(body):
                config.write_text(prefix + fixture_config(body) + "\n}\n")
                result = subprocess.run(["nginx", "-p", str(root), "-c", str(config), "-t"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return subprocess.Popen(["nginx", "-p", str(root), "-c", str(config),
                                         "-g", "daemon off;"], stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)

            def stop(proc):
                proc.terminate()
                proc.wait(timeout=5)

            def request(host, path, method="GET", secure=True):
                conn = (http.client.HTTPSConnection("127.0.0.1", tls, timeout=2,
                                                    context=ssl.create_default_context(cafile=str(cert)))
                        if secure else http.client.HTTPConnection("127.0.0.1", plain, timeout=2))
                conn.request(method, path, headers={"Host": host, "Cookie": "fixture=1",
                                                   "Authorization": "Bearer fixture"})
                response = conn.getresponse()
                result = (response.status, response.getheader("Location"), response.read())
                conn.close()
                return result

            def ready():
                for _ in range(50):
                    try:
                        request("laisky.com", "/", secure=False)
                        return
                    except OSError:
                        time.sleep(.05)
                self.fail("isolated Nginx fixture did not start")

            # Reconstruct the exact old apex match (validated against frozen
            # route digest) and reproduce the legacy redirect before repair.
            baseline = launch(wildcard.replace(
                "server_name *.laisky.com;", "server_name *.laisky.com laisky.com;"))
            try:
                ready()
                self.assertEqual(request("laisky.com", "/")[:2],
                                 (302, "https://blog.laisky.com/"))
                self.assertEqual(records, [])
            finally:
                stop(baseline)

            proc = launch(wildcard + read_config())
            try:
                ready()
                # The current apex root and bundled assets alone reach the mock.
                self.assertEqual(request("laisky.com", "/")[0], 200)
                self.assertEqual(request("laisky.com", "/landing-icon.png")[0], 200)
                self.assertEqual(request("laisky.com", "/assets/fixture-AbCd1234.js", "HEAD")[0], 200)
                self.assertEqual(request("laisky.com", "/", secure=False)[:2],
                                 (302, "https://laisky.com/"))
                self.assertEqual(request("laisky.com", "/old-page?q=fixture")[:2],
                                 (302, "https://blog.laisky.com/old-page?q=fixture"))
                self.assertEqual(request("laisky.com", "/pages/0/")[:2],
                                 (302, "https://blog.laisky.com/pages/0/"))
                self.assertEqual(request("laisky.com", "/assets/old-blog.js")[:2],
                                 (302, "https://blog.laisky.com/assets/old-blog.js"))
                self.assertEqual(request("laisky.com", "/assets/missing-AbCd1234.js")[:2],
                                 (302, "https://blog.laisky.com/assets/missing-AbCd1234.js"))
                self.assertEqual(request("laisky.com", "/favicon.ico")[:2],
                                 (302, "https://blog.laisky.com/favicon.ico"))
                self.assertEqual(request("other.laisky.com", "/old-page")[:2],
                                 (302, "https://blog.laisky.com/old-page"))
                self.assertEqual(request("laisky.com", "/", "POST")[0], 403)
                self.assertEqual(request("laisky.com", "/metrics")[0], 404)
                self.assertEqual(request("laisky.com", "/api/fixture")[:2],
                                 (302, "https://blog.laisky.com/api/fixture"))
                self.assertEqual([r[:3] for r in records],
                    [("GET", "/", "laisky.com"), ("GET", "/landing-icon.png", "laisky.com"),
                     ("HEAD", "/assets/fixture-AbCd1234.js", "laisky.com"),
                     ("GET", "/assets/missing-AbCd1234.js", "laisky.com")])
                self.assertTrue(all(r[3:] == (None, None, "*/*") for r in records))
            finally:
                stop(proc)
                backend.shutdown()
                backend.server_close()


if __name__ == "__main__":
    unittest.main()
