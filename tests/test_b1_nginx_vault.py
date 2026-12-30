"""B1 Nginx migration: frozen live routes and exact selected service model."""
import hashlib
import json
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class B1NginxVaultTests(unittest.TestCase):
    def test_frozen_actual_live_routes(self):
        expected = json.loads((ROOT / "tests/fixtures/b1-nginx-live-route-digests.json").read_text())
        format_name = "00-ingress-observability-format.conf"
        self.assertEqual({x.name for x in (ROOT / "configs/b1/nginx").glob("*.conf")}, set(expected) | {format_name, "landing.conf", "accounting.conf"})
        fmt = (ROOT / "configs/b1/nginx" / format_name).read_text()
        self.assertNotRegex(fmt, r"(?m)^\s*(server|location|proxy_pass|listen|auth_basic)\b")
        include = "include /etc/nginx/ingress-observability/*.conf;"
        diagnostic_include = "include /etc/nginx/conf.d/private-diagnostics.inc;"
        diagnostic_servers = {"graphql.conf": 2, "mcp.conf": 4, "sso.conf": 2, "chat.conf": 4, "cv.conf": 2}
        self.assertEqual((ROOT / "configs/b1/nginx/private-diagnostics.inc").read_text().splitlines()[2:], [
            "location = /metrics { return 404; }", "location ^~ /metrics/ { return 404; }",
            "location = /pprof { return 404; }", "location ^~ /pprof/ { return 404; }",
            "location = /debug/pprof { return 404; }", "location ^~ /debug/pprof/ { return 404; }",
        ])
        for name, digest in expected.items():
            text = (ROOT / "configs/b1/nginx" / name).read_text()
            lines = [line.rstrip() for line in text.splitlines()
                     if line.strip() and not line.lstrip().startswith("#")]
            # The only allowed additions are the optional telemetry include after
            # active access_log and the explicit diagnostic boundary in selected
            # application vhosts. The yt.conf fixture deliberately records the staged authenticated
            # ingress policy, covered by test_metube_ingress. All other
            # historical route lines stay frozen.
            self.assertEqual(sum(line.strip() == diagnostic_include for line in lines), diagnostic_servers.get(name, 0), name)
            for index, line in enumerate(lines):
                if line.strip() == diagnostic_include:
                    self.assertIn(name, diagnostic_servers)
                    self.assertGreater(index, 0, name)
                    self.assertTrue(lines[index - 1].strip().startswith("server_name "), name)
                elif line.strip() == include:
                    self.assertGreater(index, 0, name)
                    self.assertTrue(lines[index - 1].strip().startswith("access_log "), name)
                    self.assertNotEqual(lines[index - 1].strip(), "access_log off;", name)
                elif line.strip().startswith("access_log ") and line.strip() != "access_log off;":
                    self.assertLess(index + 1, len(lines), name)
                    self.assertEqual(lines[index + 1].strip(), include, name)
            if name == "blog.conf":
                # The two wildcard listeners intentionally relinquish the
                # exact apex. Restore precisely those lines for old-route
                # parity; all other historical behavior remains frozen.
                self.assertEqual(sum(line.strip() == "server_name *.laisky.com;" for line in lines), 2)
                self.assertFalse(any(line.strip() == "server_name *.laisky.com laisky.com;" for line in lines))
                lines = [line.replace("server_name *.laisky.com;", "server_name *.laisky.com laisky.com;")
                         if line.strip() == "server_name *.laisky.com;" else line for line in lines]
            meaningful = "\n".join(line for line in lines if line.strip() not in {include, diagnostic_include}) + "\n"
            self.assertEqual(hashlib.sha256(meaningful.encode()).hexdigest(), digest, name)

    def test_exact_service_and_selected_mounts(self):
        previous = json.loads((ROOT / "tests/fixtures/b1-nginx-before.json").read_text())
        current = yaml.safe_load((ROOT / "compose/b1.yml").read_text())["services"]["nginx"]
        old, new = previous.pop("volumes"), current.pop("volumes")
        self.assertEqual(new[-2:], [
            {"type": "bind", "source": "./configs/b1/observability/b1-ingress-access.conf",
             "target": "/etc/nginx/ingress-observability/access.conf", "read_only": True,
             "bind": {"create_host_path": False}},
            {"type": "bind", "source": "/var/lib/vps/observability/ingress/logs",
             "target": "/var/log/nginx-ingress", "bind": {"create_host_path": False}},
        ])
        new = new[:-2]
        self.assertEqual(previous, current)
        self.assertEqual(old[:3], new[:3])
        # Coordinated state migration preserves the same in-container lineage;
        # directory mounts follow atomic certbot symlink changes.
        self.assertEqual(old[-2:], [
            "/opt/configs/swag/b1/etc/letsencrypt/live/laisky.com/fullchain.pem:/opt/configs/swag/b1/etc/letsencrypt/live/laisky.com/fullchain.pem:ro",
            "/opt/configs/swag/b1/etc/letsencrypt/live/laisky.com/privkey.pem:/opt/configs/swag/b1/etc/letsencrypt/live/laisky.com/privkey.pem:ro",
        ])
        self.assertEqual([m["target"] for m in new[-2:]], [
            "/opt/configs/swag/b1/etc/letsencrypt/live/laisky.com",
            "/opt/configs/swag/b1/etc/letsencrypt/archive/laisky.com",
        ])
        mount_pairs = [('./configs/b1/nginx', '/etc/nginx/conf.d'), ('/var/lib/nginx/www', '/opt/configs/nginx/www'), ('/var/lib/vps/credentials/tls/cloudflare/laisky.com.crt', '/opt/configs/nginx/ssl/cloudflare/laisky.com.crt'), ('/var/lib/vps/credentials/tls/cloudflare/laisky.com.key', '/opt/configs/nginx/ssl/cloudflare/laisky.com.key'), ('/var/lib/vps/credentials/tls/cloudflare/nut.beauty.crt', '/opt/configs/nginx/ssl/cloudflare/nut.beauty.crt'), ('/var/lib/vps/credentials/tls/cloudflare/nut.beauty.key', '/opt/configs/nginx/ssl/cloudflare/nut.beauty.key'), ('/var/lib/vps/credentials/nginx/auth/draw', '/opt/configs/nginx/passwd/draw'), ('/var/lib/vps/credentials/nginx/auth/stablediffusion', '/opt/configs/nginx/passwd/stablediffusion'), ('/var/lib/vps/credentials/nginx/auth/logs.htpasswd', '/opt/configs/nginx/secrets/logs.htpasswd')]
        self.assertEqual(new[3:-2], [
            {"type": "bind", "source": source, "target": target, "read_only": True,
             "bind": {"create_host_path": False}}
            for source, target in mount_pairs
        ])
        self.assertEqual(old[3:-2], [
            "/opt/configs/nginx/conf.d/b1:/etc/nginx/conf.d:ro",
            "/opt/configs/nginx:/opt/configs/nginx:ro",
        ])
        manifest = json.loads((ROOT / "configs/b1/files.json").read_text())
        self.assertEqual([(x["path"], x["mode"]) for x in manifest["files"] if x["path"].startswith(("tls/cloudflare/", "nginx/auth/"))],
                         [('tls/cloudflare/laisky.com.crt', '0644'), ('tls/cloudflare/laisky.com.key', '0600'), ('tls/cloudflare/nut.beauty.crt', '0644'), ('tls/cloudflare/nut.beauty.key', '0600'), ('nginx/auth/draw', '0644'), ('nginx/auth/stablediffusion', '0644'), ('nginx/auth/logs.htpasswd', '0644')])
        self.assertTrue(all(x["reference"].startswith("op://configs/") for x in manifest["files"] if x["path"].startswith(("tls/", "nginx/"))))


if __name__ == "__main__":
    unittest.main()
