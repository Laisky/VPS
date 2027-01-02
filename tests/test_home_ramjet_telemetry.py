"""Default-disabled canonical Home producer and dedicated credential guard."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "VPS_RESOLVED_HOME_RAMJET_TELEMETRY_"
OLD = "synthetic-existing-gateway-value"
NEW = "synthetic-dedicated-ramjet-value"
FLAG = "configs/home/ramjet-python/telemetry-enabled.conf"
REF = "configs/home/ramjet-python/telemetry-credentials.env"
BASE = "configs/home/observability/gateway.yaml"
RECEIVER = "configs/home/observability/ramjet-python-receiver.yml"
DISABLED = "configs/home/observability/ramjet-python-disabled.yml"
KEYS = {"APP_TELEMETRY_OTLP_ENABLED", "APP_LOG_OTLP_ENDPOINT", "APP_LOG_OTLP_ALLOW_PRIVATE_HTTP",
        "APP_LOG_OTLP_TOKEN", "APP_LOG_OTLP_HOST", "APP_LOG_OTLP_ENV"}


def clean_env():
    return {k: v for k, v in os.environ.items()
            if not k.startswith(("VPS_OP_", "VPS_RESOLVED_", "VPS_HOME_RAMJET_TELEMETRY_", "COMPOSE_"))}


def model():
    return yaml.safe_load((ROOT / "compose/home.yml").read_text())


def resolved_output():
    # Print only synthetic fixture state/selector, never any credential values.
    return [sys.executable, "-c", """import json,os
p='VPS_RESOLVED_HOME_RAMJET_TELEMETRY_'
print(json.dumps({'enable':os.getenv(p+'ENABLED'),
'config':os.getenv(p+'CONFIG'), 'has_token':bool(os.getenv(p+'TOKEN')),
'old_preserved':bool(os.getenv('VPS_RESOLVED_HOME_TOKEN'))}))
"""]


class HomeRamjetTelemetryTests(unittest.TestCase):
    def test_default_and_canonical_model_exact_delta(self):
        self.assertEqual((ROOT / FLAG).read_text(), "false\n")
        self.assertFalse(any(line and not line.startswith("#") for line in (ROOT / REF).read_text().splitlines()))
        self.assertNotIn(REF, (ROOT / "configs/home/env-files.txt").read_text().splitlines())
        m = model()
        original = json.loads((ROOT / "tests/fixtures/home-ramjet-telemetry-before.json").read_text())
        new = copy.deepcopy({ "services": {k: m["services"][k] for k in original["services"]}, "networks": m["networks"]})
        app, gateway = (new["services"][k] for k in ("ramjet", "observability-gateway"))
        env = app.pop("environment")
        self.assertEqual(set(env), KEYS)
        self.assertEqual(env["APP_TELEMETRY_OTLP_ENABLED"], "${VPS_RESOLVED_HOME_RAMJET_TELEMETRY_ENABLED:-false}")
        self.assertEqual(env["APP_LOG_OTLP_ENDPOINT"], "http://observability-ramjet:4320")
        self.assertEqual(env["APP_LOG_OTLP_TOKEN"], "${VPS_RESOLVED_HOME_RAMJET_TELEMETRY_TOKEN}")
        self.assertEqual(env["APP_LOG_OTLP_ALLOW_PRIVATE_HTTP"], "true")
        self.assertEqual(app.pop("networks"), {"default": {}, "ramjet-telemetry": {}})
        self.assertEqual(gateway["environment"].pop("RAMJET_PYTHON_OTLP_TOKEN"), env["APP_LOG_OTLP_TOKEN"])
        self.assertEqual(gateway["command"].pop(), "--config=${VPS_RESOLVED_HOME_RAMJET_TELEMETRY_CONFIG:-/etc/otelcol/ramjet-python-disabled.yml}")
        self.assertEqual(gateway["networks"].pop("ramjet-telemetry"), {"aliases": ["observability-ramjet"]})
        for path in (DISABLED, RECEIVER):
            target = "/etc/otelcol/" + Path(path).name
            mount = next(v for v in gateway["volumes"] if v["target"] == target)
            self.assertEqual(mount, {"type": "bind", "source": "./" + path, "target": target,
                                    "read_only": True, "bind": {"create_host_path": False}})
            gateway["volumes"].remove(mount)
        self.assertEqual(new["networks"].pop("ramjet-telemetry"), {"driver": "bridge", "internal": True})
        self.assertEqual(new, original, "All prior service ports, mounts, limits, commands, policies and networks remain")
        self.assertEqual({k for k, s in m["services"].items()
                          if "ramjet-telemetry" in (s.get("networks") or {})},
                         {"ramjet", "observability-gateway"})

    def test_receiver_only_additions(self):
        base = yaml.safe_load((ROOT / BASE).read_text())
        supplement = yaml.safe_load((ROOT / RECEIVER).read_text())
        self.assertEqual(yaml.safe_load((ROOT / DISABLED).read_text()), {})
        self.assertEqual(supplement["extensions"], {"bearertokenauth/ramjet_python": {
            "token": "${env:RAMJET_PYTHON_OTLP_TOKEN}"}})
        self.assertEqual(supplement["receivers"], {"otlp/ramjet_python": {"protocols": {"http": {
            "endpoint": "0.0.0.0:4320", "max_request_body_size": 1048576,
            "auth": {"authenticator": "bearertokenauth/ramjet_python"}}}}})
        self.assertEqual(supplement["service"]["extensions"], base["service"]["extensions"] + ["bearertokenauth/ramjet_python"])
        for signal in ("logs", "metrics", "traces"):
            self.assertEqual(supplement["service"]["pipelines"][signal], {
                "receivers": base["service"]["pipelines"][signal]["receivers"] + ["otlp/ramjet_python"]})
        self.assertEqual(set(supplement), {"extensions", "receivers", "service"})

    def test_resolver_fails_closed_and_disabled_ignores_stale_reference(self):
        def run(flag, token=None):
            child = {**clean_env(), "VPS_HOME_RAMJET_TELEMETRY_ENABLED": flag, "VPS_OP_HOME_TOKEN": OLD,
                     PREFIX+"TOKEN": NEW, PREFIX+"CONFIG": "/arbitrary/stale/path"}
            if token is not None:
                child["VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN"] = token
            return subprocess.run([sys.executable, str(ROOT/"scripts/vault-compose-env.py"), *resolved_output()],
                                  env=child, text=True, capture_output=True)
        result=run("false", "op://synthetic/stale")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {"enable":"false","config":"/etc/otelcol/ramjet-python-disabled.yml",
                                                    "has_token":False,"old_preserved":True})
        for flag, token in (("true",None), ("true",OLD), ("true","short"), ("true","invalid value with spaces"),
                            ("true","op://synthetic/unresolved"), ("invalid",NEW)):
            with self.subTest(flag=flag, token_kind=token is not None):
                result=run(flag,token)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(result.stdout,"")
                for marker in (OLD,NEW):
                    self.assertNotIn(marker,result.stderr)
        result=run("true",NEW)
        self.assertEqual(result.returncode,0)
        self.assertEqual(json.loads(result.stdout), {"enable":"true","config":"/etc/otelcol/ramjet-python-receiver.yml",
                                                    "has_token":True,"old_preserved":True})

    def test_guarded_launcher_only_loads_dedicated_ref_on_tracked_opt_in(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for relative in ("scripts/vps-compose","scripts/vault-compose-env.py"):
                target=root/relative; target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(ROOT/relative,target)
            switch, reference=root/FLAG, root/REF
            switch.parent.mkdir(parents=True)
            for host in ("home","b1"):
                manifest=root/f"configs/{host}/env-files.txt"
                manifest.parent.mkdir(parents=True,exist_ok=True)
                manifest.write_text(f"configs/{host}/base.env\n")
                (manifest.parent/"base.env").write_text("# synthetic\n")
            fake=root/"fake-home"; bindir=fake/".local/bin"; bindir.mkdir(parents=True)
            op=bindir/"op"
            op.write_text("""#!/usr/bin/env python3
import os,sys,json
args=sys.argv[1:]; cut=args.index('--')
optional=any('telemetry-credentials.env' in a for a in args[:cut])
print(json.dumps({'optional_reference':optional}),flush=True)
os.environ['VPS_OP_HOME_TOKEN']='synthetic-existing-gateway-value'
if optional:os.environ['VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN']='synthetic-dedicated-ramjet-value'
os.execvp(args[cut+1],args[cut+1:])
""");op.chmod(0o755)
            env={**clean_env(),"HOME":str(fake),"VPS_HOME_RAMJET_TELEMETRY_ENABLED":"true",
                 "VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN":"synthetic-stale-ambient-token"}
            def run(host="home"):
                return subprocess.run([str(root/"scripts/vps-compose"),host,"exec-with-env",*resolved_output()],
                                      env=env,text=True,capture_output=True)
            switch.write_text("false\n")
            result=run()
            self.assertEqual(result.returncode,0)
            meta,actual=map(json.loads,result.stdout.splitlines())
            self.assertFalse(meta["optional_reference"]); self.assertEqual(actual["enable"],"false"); self.assertFalse(actual["has_token"])
            switch.write_text("true\n")
            for content in (None,"# pending\n","VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN=literal\n",
                            "VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN=op://other/fixture/token\n",
                            "VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN=op://configs/fixture/token\nVPS_OP_OTHER=op://configs/fixture/other\n"):
                if content is not None: reference.write_text(content)
                failed=run(); self.assertNotEqual(failed.returncode,0);self.assertEqual(failed.stdout,"")
            reference.write_text("VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN=op://configs/fixture/dedicated-token\n")
            result=run(); self.assertEqual(result.returncode,0,result.stderr)
            meta,actual=map(json.loads,result.stdout.splitlines())
            self.assertTrue(meta["optional_reference"]);self.assertEqual(actual["enable"],"true");self.assertTrue(actual["has_token"])
            result=run("b1");self.assertEqual(result.returncode,0)
            meta,actual=map(json.loads,result.stdout.splitlines())
            self.assertFalse(meta["optional_reference"]);self.assertIsNone(actual["enable"]);self.assertFalse(actual["has_token"])
            # Even accidental placement in the default base manifest cannot resolve it.
            switch.write_text("false\n")
            manifest=root/"configs/home/env-files.txt"
            manifest.write_text(manifest.read_text()+REF+"\n")
            result=run()
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(result.stdout,"")

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
    def test_native_compose_config_with_only_synthetic_values(self):
        # Canonical selected models, synthetic env files, no create/up/real mounts.
        m=model(); m={"services":{k:m["services"][k] for k in ("ramjet","observability-gateway")},"networks":m["networks"]}
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for service in m["services"].values():
                for relative in service["env_file"]:
                    target=root/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_text("# synthetic only\n")
            config=root/"compose.json";config.write_text(json.dumps(m))
            command=["docker","compose","-p","synthetic-ramjet-"+uuid.uuid4().hex[:12],"--project-directory",str(root),"-f",str(config),"config","--format","json"]
            for enabled in ("false","true"):
                env={**clean_env(),"VPS_HOME_RAMJET_TELEMETRY_ENABLED":enabled,"VPS_OP_HOME_TOKEN":OLD,"COMPOSE_DISABLE_ENV_FILE":"1"}
                if enabled=="true":env["VPS_OP_HOME_RAMJET_TELEMETRY_TOKEN"]=NEW
                rendered=subprocess.run([sys.executable,str(ROOT/"scripts/vault-compose-env.py"),*command],env=env,text=True,capture_output=True)
                self.assertEqual(rendered.returncode,0,"Synthetic Compose render failed")
                services=json.loads(rendered.stdout)["services"]
                app,gateway=(services[k] for k in ("ramjet","observability-gateway"))
                self.assertEqual(app["environment"]["APP_TELEMETRY_OTLP_ENABLED"],enabled)
                self.assertEqual(app["environment"]["APP_LOG_OTLP_TOKEN"],NEW if enabled=="true" else "")
                self.assertEqual(gateway["environment"]["RAMJET_PYTHON_OTLP_TOKEN"],NEW if enabled=="true" else "")
                self.assertEqual(gateway["command"][-1],"--config=/etc/otelcol/ramjet-python-"+("receiver" if enabled=="true" else "disabled")+".yml")
                self.assertEqual({p["target"] for p in gateway["ports"]},{4319,8888})
                self.assertEqual(set(app["networks"]),{"default","ramjet-telemetry"})
                self.assertEqual(set(gateway["networks"]),{"observability-home","ramjet-telemetry"})


if __name__ == "__main__":
    unittest.main()
