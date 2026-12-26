"""PCCS native configuration, reference resolution and SQLite persistence."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import sys
import time
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
ENV = {
    "API_KEY", "USER_TOKEN_HASH", "ADMIN_TOKEN_HASH", "MYSQL_USERNAME",
    "MYSQL_PASSWORD", "SQLITE_USERNAME", "SQLITE_PASSWORD",
}
FIELDS = {
    "ApiKey": "API_KEY", "UserTokenHash": "USER_TOKEN_HASH",
    "AdminTokenHash": "ADMIN_TOKEN_HASH", "mysql.username": "MYSQL_USERNAME",
    "mysql.password": "MYSQL_PASSWORD", "sqlite.username": "SQLITE_USERNAME",
    "sqlite.password": "SQLITE_PASSWORD",
}
DATA = "/opt/intel/pccs/data/pckcache.db"
OLD_DATA = "/opt/intel/pccs/pckcache.db"
IMAGE = "sha256:042a0c74337a20a1ffd45314157ca1f16f6058cbe307a3653f93d4d534f8e9fe"


def read_env(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines()
                if line and not line.startswith("#"))


def value_at(obj, path):
    for key in path.split("."):
        obj = obj[key]
    return obj


def db_digest(path):
    """Logical contents, including committed WAL records, without raw output."""
    with sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite integrity check failed")
        digest = hashlib.sha256()
        for line in db.iterdump():
            digest.update(line.encode() + b"\n")
        return digest.hexdigest()


class PCCSVaultTests(unittest.TestCase):
    def test_exact_service_and_durable_data(self):
        old = json.loads((ROOT / "tests/fixtures/b1-pccs-before.json").read_text())
        new = yaml.safe_load((ROOT / "compose/b1.yml").read_text())["services"]["pccs"]
        self.assertEqual(new.pop("env_file"), ["./configs/b1/pccs/required.env"])
        self.assertEqual(old.pop("volumes"), [
            "/opt/configs/intel/pccs/default.json:/opt/intel/pccs/config/default.json:ro",
            "/opt/configs/intel/pccs/ssl_key:/opt/intel/pccs/ssl_key",
        ])
        expected = [
            ("./configs/b1/pccs/default.json", "/opt/intel/pccs/config/default.json", True),
            ("./configs/b1/pccs/custom-environment-variables.json",
             "/opt/intel/pccs/config/custom-environment-variables.json", True),
            ("/var/lib/vps/credentials/pccs/ssl_key/file.crt",
             "/opt/intel/pccs/ssl_key/file.crt", True),
            ("/var/lib/vps/credentials/pccs/ssl_key/private.pem",
             "/opt/intel/pccs/ssl_key/private.pem", True),
            ("/var/lib/pccs/data", "/opt/intel/pccs/data", False),
        ]
        self.assertEqual(new.pop("volumes"), [
            {"type": "bind", "source": src, "target": dst,
             **({"read_only": True} if ro else {}), "bind": {"create_host_path": False}}
            for src, dst, ro in expected
        ])
        self.assertEqual(old, new)
        self.assertEqual((ROOT / "configs/b1/env-files.txt").read_text().splitlines().count("configs/b1/pccs/credentials.env"), 1)

    def test_native_mapping_and_reference_contract(self):
        config = json.loads((ROOT / "configs/b1/pccs/default.json").read_text())
        mapping = json.loads((ROOT / "configs/b1/pccs/custom-environment-variables.json").read_text())
        self.assertEqual(config["sqlite"]["options"]["storage"], DATA)
        for path, suffix in FIELDS.items():
            self.assertEqual(value_at(config, path), "")
            self.assertEqual(value_at(mapping, path), "PCCS_" + suffix)
        refs = read_env(ROOT / "configs/b1/pccs/credentials.env")
        self.assertEqual(set(refs), {"VPS_OP_PCCS_" + key for key in ENV})
        self.assertTrue(all(value.startswith("op://configs/") for value in refs.values()))
        required = read_env(ROOT / "configs/b1/pccs/required.env")
        self.assertEqual(set(required), {"PCCS_" + key for key in ENV})
        for key in ENV:
            self.assertTrue(required["PCCS_" + key].startswith(
                chr(36) + "{VPS_RESOLVED_PCCS_" + key + ":?"))
        files = json.loads((ROOT / "configs/b1/files.json").read_text())["files"]
        self.assertEqual([(v["path"], v["mode"]) for v in files if v["path"].startswith("pccs/")], [
            ("pccs/ssl_key/file.crt", "0644"), ("pccs/ssl_key/private.pem", "0644"),
        ])
        self.assertTrue(all(v["reference"].startswith("op://configs/") for v in files if v["path"].startswith("pccs/")))

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
    def test_resolved_environment_and_unresolved_refusal(self):
        values = {key: 'fixture-$"quote" # unicode 尾\\n' for key in ENV}
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in ("configs/b1/pccs/credentials.env", "configs/b1/pccs/required.env"):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
            (root / "compose.json").write_text(json.dumps({"services": {"pccs": {
                "image": "ppcelery/pccs:v2.2", "env_file": ["./configs/b1/pccs/required.env"],
                "network_mode": "none"}, "unrelated": {"image": "ppcelery/pccs:v2.2"}}}))
            base = ["docker", "compose", "-p", "pccs-vault-fixture",
                    "-f", str(root / "compose.json")]
            def run(args, injected=False, direct=False):
                command = base + (["--env-file", str(root / "configs/b1/pccs/credentials.env")] if direct else []) + args
                child = env.copy()
                if injected:
                    child.update({"VPS_OP_PCCS_" + key: value for key, value in values.items()})
                    command = [sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *command]
                return subprocess.run(command, env=child, capture_output=True, text=True, timeout=60)
            self.assertNotEqual(run(["config", "pccs"], direct=True).returncode, 0)
            self.assertNotEqual(run(["config", "pccs"]).returncode, 0)
            self.assertEqual(run(["--dry-run", "create", "unrelated"]).returncode, 0)
            rendered = run(["config", "--format", "json", "pccs"], injected=True)
            self.assertEqual(rendered.returncode, 0)
            actual = json.loads(rendered.stdout)["services"]["pccs"]["environment"]
            self.assertEqual({k: v.replace("$$", "$") for k, v in actual.items()},
                             {"PCCS_" + k: v for k, v in values.items()})

    @unittest.skipUnless(os.environ.get("PCCS_ENGINE_TEST") == "1", "explicit exact-image test")
    def test_exact_image_native_config_and_sqlite_migration(self):
        if not shutil.which("docker") or subprocess.run(
                ["docker", "image", "inspect", IMAGE], capture_output=True).returncode:
            self.skipTest("exact image unavailable locally")
        config = json.loads((ROOT / "configs/b1/pccs/default.json").read_text())
        mapping = json.loads((ROOT / "configs/b1/pccs/custom-environment-variables.json").read_text())
        name = "pccs-vault-fixture-" + uuid.uuid4().hex[:10]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def run(*args, env=None, check=True, stdin=None):
                r = subprocess.run(args, input=stdin, capture_output=True, env=env, timeout=90)
                if check:
                    self.assertEqual(r.returncode, 0, f"{args[0]} failed; output suppressed")
                return r

            def write(path, obj):
                path.write_text(json.dumps(obj))
                path.chmod(0o644)

            write(root / "new.json", config)
            write(root / "map.json", mapping)
            env = {**os.environ, **{"PCCS_" + k: 'fixture-$"quote" # unicode 尾\n' for k in ENV}}
            vars_args = [arg for k in ENV for arg in ("-e", "PCCS_" + k)]
            config_args = ["-v", str(root / "new.json") + ":/opt/intel/pccs/config/default.json:ro",
                           "-v", str(root / "map.json") + ":/opt/intel/pccs/config/custom-environment-variables.json:ro"]
            check = """const c=require('config'),m=require('./config/custom-environment-variables.json');
function walk(x,p=''){for(const [k,v] of Object.entries(x)){const q=p?p+'.'+k:k;
if(typeof v==='object')walk(v,q);else if(c.get(q)!==process.env[v])process.exit(2)}}walk(m);
if(c.get('sqlite.options.storage')!=='/opt/intel/pccs/data/pckcache.db')process.exit(3);"""
            run("docker", "run", "--rm", "--network", "none", "--memory", "512m",
                "--entrypoint", "node", *config_args, *vars_args, IMAGE, "-e", check, env=env)
            # Real server startup uses correctly formed synthetic token hashes.
            env.update({"PCCS_" + k: "fixture-" + k for k in ENV})
            env["PCCS_USER_TOKEN_HASH"] = hashlib.sha512(b"user").hexdigest()
            env["PCCS_ADMIN_TOKEN_HASH"] = hashlib.sha512(b"admin").hexdigest()
            old = json.loads(json.dumps(config))
            old["sqlite"]["options"]["storage"] = "pckcache.db"
            for path, suffix in FIELDS.items():
                parts = path.split(".")
                place = old
                for part in parts[:-1]:
                    place = place[part]
                place[parts[-1]] = env["PCCS_" + suffix]
            write(root / "old.json", old)
            keys = root / "keys"
            keys.mkdir()
            run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj",
                "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-days", "1",
                "-keyout", str(keys / "private.pem"), "-out", str(keys / "file.crt"))
            for f in keys.iterdir():
                f.chmod(0o644)  # isolated synthetic credentials only
            data = root / "data"
            data.mkdir(mode=0o777)
            data.chmod(0o777)  # dedicated synthetic test, production uses UID65333/0750

            def create(new, rescue=False):
                args = ["docker", "create", "--name", name, "--network", "none",
                        "--restart", "unless-stopped", "--memory", "768m",
                        "-v", str(keys) + ":/opt/intel/pccs/ssl_key:ro"]
                if new:
                    args += config_args + vars_args + ["-v", str(data) + ":/opt/intel/pccs/data"]
                else:
                    args += ["-v", str(root / "old.json") + ":/opt/intel/pccs/config/default.json:ro"]
                    if rescue:
                        args += ["-v", str(data) + ":/opt/intel/pccs/data",
                                 "-e", 'NODE_CONFIG={"sqlite":{"options":{"storage":"/opt/intel/pccs/data/pckcache.db"}}}']
                run(*args, IMAGE, env=env)

            def start():
                run("docker", "start", name)
                for _ in range(60):
                    probe = """const h=require('https'),f=require('fs');let q=h.get({
hostname:'localhost',port:8081,path:'/',ca:f.readFileSync('ssl_key/file.crt')},
r=>{console.log(r.statusCode);r.resume()});q.on('error',()=>process.exit(1));
q.setTimeout(1000,()=>q.destroy());"""
                    r = run("docker", "exec", name, "node", "-e", probe, check=False)
                    if r.returncode == 0 and r.stdout.strip().isdigit():
                        return int(r.stdout.strip())
                    time.sleep(1)
                self.fail("Synthetic PCCS HTTPS readiness failed")

            def freeze_stop(already_paused=False):
                if not already_paused:
                    run("docker", "pause", name)
                run("docker", "kill", "--signal=KILL", name)
                state = json.loads(run("docker", "inspect", name).stdout)[0]["State"]
                self.assertFalse(state["Running"] or state["Paused"])
                self.assertEqual(state["ExitCode"], 137)

            def exec_js(js):
                return run("docker", "exec", name, "node", "-e", js)

            def copy(src, dst):
                return run("docker", "cp", name + ":" + src, str(dst), check=False)

            try:
                create(False)
                status = start()
                # Keep an uncommitted WAL write open while the backup is made.
                # The committed row must persist and the pending row must not.
                writer = """const s=require('sqlite3'),f=require('fs'),db=new s.Database('pckcache.db');
db.exec("PRAGMA journal_mode=WAL; CREATE TABLE migration_sentinel(x TEXT); INSERT INTO migration_sentinel VALUES ('committed'); BEGIN IMMEDIATE; INSERT INTO migration_sentinel VALUES ('pending');",e=>{if(e)process.exit(2);f.writeFileSync('/tmp/fixture-ready','yes');setInterval(()=>{},1000)});"""
                run("docker", "exec", "-d", name, "node", "-e", writer)
                for _ in range(30):
                    if run("docker", "exec", name, "test", "-f", "/tmp/fixture-ready", check=False).returncode == 0:
                        break
                    time.sleep(1)
                else:
                    self.fail("WAL fixture failed to initialize")
                backup = """const s=require('sqlite3'),db=new s.Database('pckcache.db',s.OPEN_READONLY);
const b=db.backup('/tmp/fixture-backup.db',e=>{if(e)process.exit(2);b.step(-1,e=>{
if(e)process.exit(3);b.finish(e=>{if(e)process.exit(4);db.close()})})});"""
                exec_js(backup)
                self.assertEqual(copy("/tmp/fixture-backup.db", root / "online.db").returncode, 0)
                online = db_digest(root / "online.db")
                # Copy while paused before committing to stopping the old process.
                run("docker", "pause", name)
                self.assertEqual(copy(OLD_DATA, root / "paused.db").returncode, 0)
                self.assertEqual(copy(OLD_DATA + "-wal", root / "paused.db-wal").returncode, 0)
                copy(OLD_DATA + "-shm", root / "paused.db-shm")
                self.assertEqual(db_digest(root / "paused.db"), online)
                freeze_stop(already_paused=True)
                time.sleep(3)
                self.assertFalse(json.loads(run("docker", "inspect", name).stdout)[0]["State"]["Running"])
                self.assertEqual(copy(OLD_DATA, root / "stopped.db").returncode, 0)
                # WAL may contain committed changes not present in the main DB.
                self.assertEqual(copy(OLD_DATA + "-wal", root / "stopped.db-wal").returncode, 0)
                copy(OLD_DATA + "-shm", root / "stopped.db-shm")
                self.assertEqual(db_digest(root / "stopped.db"), online)
                with sqlite3.connect(str(root / "stopped.db")) as src, sqlite3.connect(str(data / "pckcache.db")) as dst:
                    src.backup(dst)
                    self.assertEqual(dst.execute("SELECT x FROM migration_sentinel").fetchall(), [("committed",)])
                (data / "pckcache.db").chmod(0o666)
                self.assertEqual(db_digest(data / "pckcache.db"), online)
                run("docker", "rm", name)
                create(True)
                self.assertEqual(start(), status)
                freeze_stop()
                self.assertEqual(db_digest(data / "pckcache.db"), online)
                run("docker", "rm", name)
                create(True)
                self.assertEqual(start(), status)
                freeze_stop()
                self.assertEqual(db_digest(data / "pckcache.db"), online)
                run("docker", "rm", name)
                # Rescue legacy config/key source using the same proven durable
                # SQLite location, preserving every committed record without
                # restoring data to a disposable container layer.
                create(False, rescue=True)
                self.assertEqual(start(), status)
                freeze_stop()
                self.assertEqual(db_digest(data / "pckcache.db"), online)
            finally:
                run("docker", "rm", "-f", name, check=False)


if __name__ == "__main__":
    unittest.main()
