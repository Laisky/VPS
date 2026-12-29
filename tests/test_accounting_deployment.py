"""Accounting release qualification: scope, vault tuple, and safe launch commands."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlparse, unquote
import yaml

ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / "scripts/vault-compose-env.py"
OVERLAY = ROOT / "compose/overlays/b1/accounting.yml"
NGINX = ROOT / "configs/b1/nginx/accounting.conf"


class AccountingReleaseTests(unittest.TestCase):
    def fixture_env(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
        env.update(VPS_OP_ACCOUNTING_DB_NAME="accounting",
                   VPS_OP_ACCOUNTING_DB_USER="accounting",
                   VPS_OP_ACCOUNTING_DB_PASSWORD="synthetic: $/&?#@+尾",
                   VPS_OP_ACCOUNTING_SECRET_KEY="fixture-only-32-character-key",
                   VPS_RESOLVED_ACCOUNTING_DATABASE_URL="stale")
        return env

    def test_encoding_and_scope(self):
        result = subprocess.run([sys.executable, str(RESOLVER), sys.executable, "-c",
                                 "import json,os;print(json.dumps({k:v for k,v in os.environ.items() if k.startswith('VPS_RESOLVED_ACCOUNTING')}))"],
                                env=self.fixture_env(), capture_output=True, text=True, check=True)
        resolved = json.loads(result.stdout)
        self.assertEqual(set(resolved), {"VPS_RESOLVED_ACCOUNTING_DATABASE_URL", "VPS_RESOLVED_ACCOUNTING_SECRET_KEY"})
        url = urlparse(resolved["VPS_RESOLVED_ACCOUNTING_DATABASE_URL"])
        self.assertEqual((url.scheme, url.hostname, url.port, url.username, url.path),
                         ("postgres", "postgre", 5432, "accounting", "/accounting"))
        self.assertEqual(unquote(url.password), self.fixture_env()["VPS_OP_ACCOUNTING_DB_PASSWORD"])
        self.assertEqual(url.query, "sslmode=disable")

    def test_sso_addition_exact_and_idempotent(self):
        env = self.fixture_env()
        registry = {
            "fixture-a": {"redirect_uris": ["https://a.example.test/callback"]},
            "fixture-b": {"redirect_uris": ["https://b.example.test/callback"], "legacy_token_redirect": "allow"},
            "fixture-c": {"redirect_uris": ["https://c.example.test/callback"], "legacy_token_redirect": "deny"},
        }
        source = "VPS_OP_GRAPHQL__SETTINGS__WEB__SSO__CLIENTS"
        resolved = "VPS_RESOLVED_GRAPHQL__SETTINGS__WEB__SSO__CLIENTS"
        command = [sys.executable, str(RESOLVER), sys.executable, "-c",
                   f"import os;print(os.environ[{resolved!r}])"]
        env[source] = json.dumps(registry)
        result = subprocess.run(command, env=env, capture_output=True, text=True, check=True)
        patched = json.loads(result.stdout)
        self.assertEqual({k:v for k,v in patched.items() if k != "accounting"}, registry)
        self.assertEqual(patched["accounting"], {
            "redirect_uris": ["https://accounting.laisky.com/api/v1/auth/sso/callback"],
            "legacy_token_redirect": "deny",
        })
        env[source] = result.stdout
        again = subprocess.run(command, env=env, capture_output=True, text=True, check=True)
        self.assertEqual(again.stdout, result.stdout)
        patched["accounting"]["redirect_uris"].append("https://unexpected.example.test/callback")
        env[source] = json.dumps(patched)
        conflict = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertEqual(conflict.stdout, "")
        self.assertNotIn("unexpected.example.test", conflict.stderr)

    def test_wrong_db_or_partial_tuple_never_runs(self):
        for change in ({"VPS_OP_ACCOUNTING_DB_NAME": "production-other"},
                       {"VPS_OP_ACCOUNTING_DB_USER": "postgres"},
                       {"VPS_OP_ACCOUNTING_DB_PASSWORD": "op://configs/unresolved"}):
            env = self.fixture_env()
            env.update(change)
            result = subprocess.run([sys.executable, str(RESOLVER), sys.executable, "-c", "print('EXECUTED')"],
                                    env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("EXECUTED", result.stdout)
            self.assertNotIn(self.fixture_env()["VPS_OP_ACCOUNTING_DB_PASSWORD"], result.stderr)
        env = self.fixture_env()
        del env["VPS_OP_ACCOUNTING_DB_USER"]
        result = subprocess.run([sys.executable, str(RESOLVER), sys.executable, "-c", "print('EXECUTED')"],
                                env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_isolated_service_and_private_ingress(self):
        model = yaml.safe_load(OVERLAY.read_text())
        self.assertEqual(set(model["services"]), {"accounting"})
        service = model["services"]["accounting"]
        self.assertEqual(service["ports"], ["127.0.0.1:18084:8080"])
        self.assertTrue(service["read_only"])
        self.assertEqual(service["cap_drop"], ["ALL"])
        self.assertEqual(model["networks"]["b1"], {"external": True, "name": "vps_default"})
        env = service["environment"]
        self.assertEqual(env["ACCOUNTING_PERSISTENCE_DRIVER"], "postgres")
        self.assertEqual(env["ACCOUNTING_AUTH_EXTERNAL_SSO_CLIENT_ID"], "accounting")
        self.assertEqual(env["ACCOUNTING_AUTH_EXTERNAL_SSO_CALLBACK_URL"],
                         "https://accounting.laisky.com/api/v1/auth/sso/callback")
        self.assertEqual(env["ACCOUNTING_AUTH_SESSION_COOKIE_SECURE"], "true")
        self.assertEqual(env["ACCOUNTING_AUTH_EMAIL_REGISTER_ENABLED"], "false")
        self.assertEqual(env["ACCOUNTING_AUTH_EMAIL_LOGIN_ENABLED"], "false")
        self.assertNotIn("accounting", yaml.safe_load((ROOT / "compose/b1.yml").read_text())["services"])
        self.assertNotIn("accounting", (ROOT / "configs/b1/env-files.txt").read_text())
        refs = (ROOT / "configs/b1/accounting/credentials.env").read_text()
        self.assertEqual(len(re.findall(r"(?m)^VPS_OP_.*=op://configs/", refs)), 4)
        text = NGINX.read_text()
        self.assertEqual(re.findall(r"(?m)^\s*server_name ([^;]+);", text), ["accounting.laisky.com"] * 2)
        self.assertEqual(re.findall(r"(?m)^\s*proxy_pass ([^;]+);", text), ["http://127.0.0.1:18084"] * 2)
        self.assertEqual(text.count("private-diagnostics.inc"), 2)
        self.assertEqual(text.count("access_log /var/log/nginx/accounting.log ingress_observability;"), 2)
        self.assertIn('add_header Cache-Control "no-store" always;', text)
        self.assertIn("location = /api/v1/auth/sso/callback {\n        access_log off;", text)
        self.assertIn("error_log /dev/null crit;", text)
        self.assertNotIn("Access-Control-Allow-Origin", text)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose unavailable")
    def test_native_compose_only_one_service(self):
        env = self.fixture_env()
        env.update(ACCOUNTING_IMAGE="ghcr.io/laisky/accounting@sha256:" + "a" * 64,
                   ACCOUNTING_SSO_PUBLIC_KEY_PEM="synthetic-public-key")
        result = subprocess.run([sys.executable, str(RESOLVER), "docker", "compose", "-p",
                                 "vps-accounting", "--project-directory", str(ROOT), "-f", str(OVERLAY),
                                 "config", "--format", "json"],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        model = json.loads(result.stdout)
        self.assertEqual(set(model["services"]), {"accounting"})
        self.assertEqual(model["services"]["accounting"]["ports"][0]["host_ip"], "127.0.0.1")
        actual = model["services"]["accounting"]["environment"]["ACCOUNTING_DATABASE_URL"]
        self.assertEqual(unquote(urlparse(actual).password), env["VPS_OP_ACCOUNTING_DB_PASSWORD"])
        self.assertNotIn("VPS_OP_ACCOUNTING_DB_PASSWORD", result.stdout)

    @unittest.skipUnless(shutil.which("nginx") and shutil.which("openssl"), "Native Nginx unavailable")
    def test_native_ingress_routing_and_confidential_callback(self):
        records = []
        class Fixture(BaseHTTPRequestHandler):
            def do_GET(self):
                records.append((self.path, self.headers.get("Host"), self.headers.get("Cookie"),
                                self.headers.get("X-Forwarded-For")))
                self.send_response(200)
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(b"private accounting fixture")
            def log_message(self, *_):
                pass
        backend = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        threading.Thread(target=backend.serve_forever, daemon=True).start()
        def free_port():
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]
        try:
            with tempfile.TemporaryDirectory(prefix="accounting-ingress-fixture-") as td:
                root = Path(td)
                cert, key = root / "fixture.crt", root / "fixture.key"
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                                "-subj", "/CN=127.0.0.1", "-days", "1",
                                "-addext", "subjectAltName=IP:127.0.0.1",
                                "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
                plain, tls = free_port(), free_port()
                diagnostics = root / "private-diagnostics.inc"
                diagnostics.write_text((NGINX.parent / "private-diagnostics.inc").read_text())
                access = root / "accounting.log"
                extra = root / "ingress.conf"
                extra.write_text("# fixture only")
                candidate = NGINX.read_text()
                candidate = re.sub(r"(?m)^\s*listen \[::\][^;]*;\n", "", candidate)
                candidate = candidate.replace("listen 80;", f"listen 127.0.0.1:{plain};")
                candidate = candidate.replace("listen 443 ssl;", f"listen 127.0.0.1:{tls} ssl;")
                candidate = re.sub(r"ssl_certificate [^;]+;", f"ssl_certificate {cert};", candidate)
                candidate = re.sub(r"ssl_certificate_key [^;]+;", f"ssl_certificate_key {key};", candidate)
                candidate = candidate.replace("/etc/nginx/conf.d/private-diagnostics.inc", str(diagnostics))
                candidate = candidate.replace("/etc/nginx/ingress-observability/*.conf", str(extra))
                candidate = candidate.replace("/var/log/nginx/accounting.log", str(access))
                candidate = candidate.replace("/var/log/nginx/accounting.err", str(root / "accounting.err"))
                candidate = candidate.replace("http://127.0.0.1:18084", f"http://127.0.0.1:{backend.server_port}")
                config = root / "nginx.conf"
                fmt = (NGINX.parent / "00-ingress-observability-format.conf").read_text()
                prefix = (f"pid {root}/nginx.pid;\nerror_log {root}/err.log;\nevents {{ worker_connections 64; }}\n"
                          f"http {{ access_log {root}/global.log; client_body_temp_path {root}/body;"
                          f"proxy_temp_path {root}/proxy; fastcgi_temp_path {root}/fastcgi;"
                          f"uwsgi_temp_path {root}/uwsgi; scgi_temp_path {root}/scgi;\n" + fmt)
                # This exact wildcard behavior is independently protected by
                # the frozen B1 route digests. Only Accounting may supersede it.
                wildcard = (f"server {{ listen 127.0.0.1:{plain}; server_name *.laisky.com;"
                            "return 302 https://blog.laisky.com$request_uri; }"
                            f"server {{ listen 127.0.0.1:{tls} ssl; server_name *.laisky.com;"
                            f"ssl_certificate {cert}; ssl_certificate_key {key};"
                            "return 302 https://blog.laisky.com$request_uri; }")
                config.write_text(prefix + wildcard + candidate + "\n}\n")
                result = subprocess.run(["nginx", "-p", str(root), "-c", str(config), "-t"], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                proc = subprocess.Popen(["nginx", "-p", str(root), "-c", str(config), "-g", "daemon off;"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                def request(host, path, secure=True):
                    connection = (http.client.HTTPSConnection("127.0.0.1", tls, timeout=3,
                                  context=ssl.create_default_context(cafile=str(cert))) if secure else
                                  http.client.HTTPConnection("127.0.0.1", plain, timeout=3))
                    connection.request("GET", path, headers={"Host": host, "Cookie": "synthetic=fixture",
                                                             "X-Forwarded-For": "203.0.113.10"})
                    response = connection.getresponse()
                    result = response.status, response.getheader("Location"), response.getheader("Cache-Control"), response.read()
                    connection.close()
                    return result
                try:
                    for _ in range(50):
                        try:
                            request("other.laisky.com", "/")
                            break
                        except OSError:
                            time.sleep(.05)
                    self.assertEqual(request("other.laisky.com", "/legacy")[:2],
                                     (302, "https://blog.laisky.com/legacy"))
                    self.assertEqual(request("accounting.laisky.com", "/", False)[:2],
                                     (308, "https://accounting.laisky.com/"))
                    self.assertEqual(request("accounting.laisky.com", "/home")[:3], (200, None, "no-store"))
                    for route in ("/metrics", "/metrics/foo", "/pprof", "/debug/pprof/"):
                        self.assertEqual(request("accounting.laisky.com", route)[0], 404)
                    callback = "/api/v1/auth/sso/callback?code=synthetic-callback-marker"
                    self.assertEqual(request("accounting.laisky.com", callback, False)[0], 400)
                    self.assertEqual(request("accounting.laisky.com", callback)[0], 200)
                    self.assertEqual(len(records), 2)
                    self.assertTrue(all(r[1:] == ("accounting.laisky.com", "synthetic=fixture", "127.0.0.1") for r in records))
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
                self.assertNotIn("synthetic-callback-marker", access.read_text())
                self.assertNotIn("synthetic=fixture", access.read_text())
        finally:
            backend.shutdown()
            backend.server_close()

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL unavailable")
    def test_canonical_issuer_public_key(self):
        pin = ROOT / "configs/b1/sso/issuer-public-key.pem"
        self.assertTrue(pin.read_text().startswith("-----BEGIN PUBLIC KEY-----"))
        self.assertNotIn("PRIVATE KEY", pin.read_text())
        result = subprocess.run(["openssl", "pkey", "-pubin", "-in", str(pin), "-text", "-noout"],
                                capture_output=True, check=True)
        self.assertIn(b"ED25519 Public-Key", result.stdout)
        self.assertIn("configs/b1/sso/issuer-public-key.pem", (ROOT / "scripts/vps-accounting").read_text())

    def test_launcher_rejects_floating_image_and_unsafe_commands(self):
        env = dict(os.environ, ACCOUNTING_IMAGE="ghcr.io/laisky/accounting:latest")
        result = subprocess.run([str(ROOT / "scripts/vps-accounting"), "config", "--quiet"],
                                env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("immutable", result.stderr)
        env["ACCOUNTING_IMAGE"] = "ghcr.io/laisky/accounting@sha256:" + "a" * 64
        result = subprocess.run([str(ROOT / "scripts/vps-accounting"), "config"],
                                env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsupported", result.stderr)


if __name__ == "__main__":
    unittest.main()
