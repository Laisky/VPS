"""B1 tunnel native config and durable identity contracts, synthetic protocol E2E."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("materializer", ROOT / "scripts/vps-materialize.py")
materializer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(materializer)
IMAGES = {
    "trojan": "sha256:77a6ba4afbb5ae379763cb3858583b70927adfba2668ba889b79a07347a60123",
    "hysteria": "sha256:062cc09fbf64ae9241771a9b6daffb43f7af6c6a3db18f49aedf10f182f8f359",
    "derper": "sha256:7cf2f9bea69d6336e612b7e4dec53b7a69ebadea9a0c4c95f3f027aa76659580",
}


class TunnelConfigTests(unittest.TestCase):
    def test_only_independent_config_mounts_change(self):
        before = json.loads((ROOT / "tests/fixtures/b1-tunnel-config-before.json").read_text())
        after = yaml.safe_load((ROOT / "compose/b1.yml").read_text())["services"]
        expected = {
            "derper": ("/var/lib/derper/derper.conf", "/home/laisky/derper.conf"),
            "trojan-go": ("/var/lib/vps/credentials/trojan-go/server.json",
                          "/etc/torjan-go/config/server.json"),
            "hysteria": ("/var/lib/vps/credentials/hysteria/server.yaml",
                         "/etc/hysteria/server.yaml"),
        }
        for service, (src, dst) in expected.items():
            old, new = before[service], after[service]
            old_mounts, new_mounts = old.pop("volumes"), new.pop("volumes")
            self.assertEqual(old, new)
            def cert_mounts(mounts):
                # Cert moves may be independently scheduled; compare the full
                # currently selected lineage mounts, not credential files.
                return [m for m in mounts if "/etc/letsencrypt" in str(m)]
            self.assertEqual(cert_mounts(new_mounts), [
                {"type": "bind", "source": f"/var/lib/swag/b1/etc/letsencrypt/{directory}/laisky.com",
                 "target": f"/etc/letsencrypt/{directory}/laisky.com", "read_only": True,
                 "bind": {"create_host_path": False}}
                for directory in ("live", "archive")
            ])
            self.assertEqual([m for m in new_mounts if m not in cert_mounts(new_mounts)], [
                {"type": "bind", "source": src, "target": dst, "read_only": True,
                 "bind": {"create_host_path": False}}
            ])
        files = json.loads((ROOT / "configs/b1/files.json").read_text())["files"]
        self.assertEqual([x for x in files if "json_source" in x], [
            {"path": "trojan-go/server.json", "json_source": "configs/b1/trojan-go/server.json", "mode": "0600"},
            {"path": "hysteria/server.yaml", "json_source": "configs/b1/hysteria/server.json", "mode": "0600"},
        ])
        self.assertFalse(any("derper" in x["path"] for x in files), "DERP key is generated state, not a vault duplicate")

    def test_native_password_refs_and_config_semantics(self):
        trojan = json.loads((ROOT / "configs/b1/trojan-go/server.json").read_text())
        hysteria = json.loads((ROOT / "configs/b1/hysteria/server.json").read_text())
        self.assertEqual(len(trojan["password"]), 2)
        self.assertTrue(all(s.startswith("op://configs/") for s in trojan["password"]))
        self.assertTrue(hysteria["auth"]["password"].startswith("op://configs/"))
        self.assertEqual(hysteria["auth"]["type"], "password")
        for src, refs in [("configs/b1/trojan-go/server.json", trojan["password"]),
                          ("configs/b1/hysteria/server.json", [hysteria["auth"]["password"]])]:
            secrets = {r: ('quote" $ ' + chr(92) + chr(10) + "尾").encode() for r in refs}
            # Explicitly exercise forbidden link traversal on synthetic source,
            # rather than requiring a legacy repository symlink to exist.
            with tempfile.TemporaryDirectory() as td:
                temp=Path(td); native=temp/"native"; native.mkdir()
                (native/"file.json").write_bytes((ROOT/src).read_bytes())
                (temp/"alias").symlink_to("native",target_is_directory=True)
                with self.assertRaisesRegex(materializer.MaterializeError, "must not be a symlink"):
                    materializer.render_json_source(temp,"alias/file.json",secrets.__getitem__)
            rendered = materializer.render_json_source(ROOT, src, secrets.__getitem__)
            actual = json.loads(rendered)
            if "/trojan-go/" in src:
                trojan["password"] = [secrets[r].decode() for r in refs]
                self.assertEqual(trojan, actual)
            else:
                hysteria["auth"]["password"] = secrets[refs[0]].decode()
                self.assertEqual(hysteria, actual)

    @unittest.skipUnless(os.environ.get("TUNNEL_ENGINE_TEST") == "1", "explicit exact-image test")
    def test_exact_native_protocol_and_derived_identity(self):
        if not shutil.which("docker") or any(subprocess.run(
                ["docker", "image", "inspect", image], capture_output=True).returncode
                for image in (*IMAGES.values(), "nginx:1.30.8")):
            self.skipTest("exact local images unavailable")
        with tempfile.TemporaryDirectory(prefix="tunnel-fixture-") as td:
            root = Path(td)
            def run(*args, check=True, timeout=30):
                r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
                if check:
                    self.assertEqual(r.returncode, 0, f"{args[0]} {args[1]} failed; output suppressed")
                return r

            run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,DNS:b1.laisky.com",
                "-days", "1", "-keyout", str(root / "key.pem"), "-out", str(root / "cert.pem"))
            for p in root.iterdir():
                p.chmod(0o644)
            password = 'fixture_"quote"$backslash\\tail'
            second = "second-synthetic"
            wrong = "wrong-synthetic"
            for kind in ("trojan", "hysteria"):
                image = IMAGES[kind]
                prefix = "b1-tunnel-fixture-" + uuid.uuid4().hex[:8]
                server, backend, client = [prefix + "-" + x for x in ("server", "backend", "client")]
                placeholder = chr(36) + "{" + ("TROJAN_PASSWORD" if kind == "trojan" else "HYSTERIA_AUTH_PASSWORD") + "}"

                def config_server(secret, second_secret=None):
                    if kind == "trojan":
                        return {"run_type": "server", "local_addr": "127.0.0.1", "local_port": 12443,
                                "remote_addr": "127.0.0.1", "remote_port": 80,
                                "password": [secret] + ([second_secret] if second_secret else []),
                                "ssl": {"cert": "/fixture/cert.pem", "key": "/fixture/key.pem", "sni": "localhost"}}
                    return {"listen": "127.0.0.1:12443",
                            "tls": {"cert": "/fixture/cert.pem", "key": "/fixture/key.pem"},
                            "auth": {"type": "password", "password": secret}}

                def config_client(secret):
                    if kind == "trojan":
                        return {"run_type": "client", "local_addr": "127.0.0.1", "local_port": 1080,
                                "remote_addr": "127.0.0.1", "remote_port": 12443, "password": [secret],
                                "ssl": {"verify": True, "verify_hostname": True,
                                        "cert": "/fixture/cert.pem", "sni": "localhost"}}
                    return {"server": "127.0.0.1:12443", "auth": secret,
                            "tls": {"sni": "localhost", "ca": "/fixture/cert.pem"},
                            "socks5": {"listen": "127.0.0.1:1080"}}

                def start_server(rendered):
                    name = "server.json" if kind == "trojan" else "server.yaml"
                    path = root / name
                    path.write_bytes(rendered)
                    path.chmod(0o644)
                    args = ["docker", "run", "-d", "--name", server, "--network", "container:" + backend,
                            "--memory", "128m", "--cpus", "0.5", "-v", str(root) + ":/fixture:ro",
                            "-e", "TROJAN_PASSWORD=" + password, "-e", "HYSTERIA_AUTH_PASSWORD=" + password,
                            "-e", "HYSTERIA_PASSWORD=" + password, image]
                    args += ["/fixture/" + name] if kind == "trojan" else ["server", "-c", "/fixture/" + name]
                    run(*args)
                    time.sleep(1)
                    self.assertTrue(json.loads(run("docker", "inspect", server).stdout)[0]["State"]["Running"])

                def attempt(secret):
                    name = "client.json" if kind == "trojan" else "client.yaml"
                    (root / name).write_text(json.dumps(config_client(secret)))
                    args = ["docker", "run", "-d", "--name", client, "--network", "container:" + backend,
                            "--memory", "128m", "-v", str(root) + ":/fixture:ro", image]
                    args += ["/fixture/" + name] if kind == "trojan" else ["client", "-c", "/fixture/" + name]
                    try:
                        run(*args)
                        pid = json.loads(run("docker", "inspect", backend).stdout)[0]["State"]["Pid"]
                        for _ in range(5):
                            response = run("sudo", "-n", "nsenter", "-t", str(pid), "-n", "curl",
                                           "--noproxy", "", "--proxy", "socks5h://127.0.0.1:1080",
                                           "--max-time", "2", "-fs", "http://127.0.0.1:80/", check=False)
                            if response.returncode == 0 and "Welcome to nginx!" in response.stdout:
                                return True
                            time.sleep(0.5)
                        return False
                    finally:
                        run("docker", "rm", "-f", client, check=False)

                try:
                    run("docker", "run", "-d", "--name", backend, "--network", "none",
                        "--memory", "64m", "nginx:1.30.8")
                    time.sleep(1)
                    start_server(json.dumps(config_server(placeholder)).encode())
                    self.assertFalse(attempt(password), "native env must not be silently assumed")
                    self.assertTrue(attempt(placeholder), "native config treats placeholder as literal")
                    run("docker", "rm", "-f", server)
                    refs = {"op://configs/fixture/password": password.encode(),
                            "op://configs/fixture/second": second.encode()}
                    (root / "native-source.json").write_text(json.dumps(config_server(
                        "op://configs/fixture/password", "op://configs/fixture/second")))
                    start_server(materializer.render_json_source(root, "native-source.json", refs.__getitem__))
                    self.assertTrue(attempt(password))
                    if kind == "trojan":
                        self.assertTrue(attempt(second))
                    self.assertFalse(attempt(wrong))
                finally:
                    for n in (client, server, backend):
                        run("docker", "rm", "-f", n, check=False)

            # Derper's generated identity is runtime state, not a new password.
            # Exercise the actual image/entrypoint first with a writable isolated
            # fixture, then re-open precisely the same generated identity RO.
            name = "derper-fixture-" + uuid.uuid4().hex[:8]
            live, archive, identity = [root / x for x in ("live", "archive", "identity")]
            for directory in (live, archive, identity):
                directory.mkdir()
            shutil.copyfile(root / "cert.pem", live / "fullchain.pem")
            shutil.copyfile(root / "key.pem", live / "privkey.pem")
            entry = json.loads((ROOT / "tests/fixtures/b1-tunnel-config-before.json").read_text())["derper"]["entrypoint"]

            def launch_derper(readonly):
                mount = (str(identity / "derper.conf") + ":/home/laisky/derper.conf:ro"
                         if readonly else str(identity) + ":/home/laisky")
                run("docker", "run", "-d", "--name", name, "--network", "none",
                    "--memory", "128m", "-v", mount,
                    "-v", str(live) + ":/etc/letsencrypt/live/laisky.com:ro",
                    "-v", str(archive) + ":/etc/letsencrypt/archive/laisky.com:ro",
                    "--entrypoint", entry[0], IMAGES["derper"], *entry[1:])
                for _ in range(15):
                    c = json.loads(run("docker", "inspect", name).stdout)[0]
                    if c["State"]["Running"]:
                        r = run("sudo", "-n", "nsenter", "-t", str(c["State"]["Pid"]), "-n",
                                "curl", "--noproxy", "*", "--resolve", "b1.laisky.com:12444:127.0.0.1",
                                "--cacert", str(live / "fullchain.pem"), "--max-time", "2",
                                "-s", "-o", "/dev/null", "-w", "%{http_code}",
                                "https://b1.laisky.com:12444/derp/probe", check=False)
                        if r.returncode == 0 and r.stdout.isdigit():
                            return r.stdout
                    time.sleep(1)
                self.fail("DERP HTTPS probe failed")

            try:
                before_status = launch_derper(False)
                original = run("docker", "exec", name, "cat", "/home/laisky/derper.conf").stdout
                self.assertTrue(json.loads(original)["PrivateKey"])
                run("docker", "rm", "-f", name)
                self.assertEqual(launch_derper(True), before_status)
                after = run("docker", "exec", name, "cat", "/home/laisky/derper.conf").stdout
                self.assertEqual(original, after, "generated DERP identity changed")
            finally:
                run("docker", "rm", "-f", name, check=False)


if __name__ == "__main__":
    unittest.main()
