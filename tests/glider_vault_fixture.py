"""Synthetic frozen service and distinct vault env regression, shared by hosts."""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import yaml

ROOT = Path(__file__).resolve().parents[1]


def assert_frozen_services(test, host, migrated, held=()):
    before = json.loads((ROOT / f"tests/fixtures/{host}-glider-before.json").read_text())
    after = yaml.safe_load((ROOT / f"{host}-docker-compose.yml").read_text())["services"]
    folder = ROOT / "configs" / host / "glider"
    refs = dict(line.split("=", 1) for line in (folder / "credentials.env").read_text().splitlines()
                if line and not line.startswith("#"))
    test.assertTrue(all(v.startswith("op://configs/") for v in refs.values()))
    test.assertTrue(all(not k.endswith("_CONFIG") for k in refs))
    for name in held:
        test.assertEqual(after[name], before[name], "unqualified proxy must remain unchanged")
    for name in migrated:
        with test.subTest(name=name):
            old, new = dict(before[name]), dict(after[name])
            test.assertEqual(old.pop("image"), "ppcelery/glider:latest")
            test.assertEqual(new.pop("image"), "ppcelery/glider:0.16.3-vault.1")
            test.assertEqual(old.pop("volumes"), [f"/opt/configs/glider/{host}/{name}.conf:/app/glider.conf:ro"])
            test.assertEqual(new.pop("tmpfs"), ["/run/glider:rw,noexec,nosuid,mode=0700"])
            test.assertEqual(new.pop("env_file"), [f"./configs/{host}/glider/{name}.env"])
            test.assertEqual(old, new)
            prefix = "VPS_OP_GLIDER_" + host.upper() + "_" + name.upper().replace("-", "_") + "_"
            template = folder / (name + ".conf")
            if template.exists():
                markers = set(re.findall(r"[{][{]([A-Z][A-Z0-9_]*)[}][}]", template.read_text()))
                test.assertTrue(markers)
                test.assertEqual({k for k in refs if k.startswith(prefix)}, {prefix+k for k in markers})
            else:
                test.assertTrue((folder / (name + ".env")).read_text().startswith("GLIDER_CONFIG='"))


def assert_vault_routing(test, host, migrated):
    all_services = yaml.safe_load((ROOT / f"{host}-docker-compose.yml").read_text())["services"]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        rel = Path("configs") / host / "glider"
        (root / rel).mkdir(parents=True)
        for name in migrated:
            path = rel / (name + ".env")
            shutil.copyfile(ROOT / path, root / path)
        shutil.copyfile(ROOT / rel / "credentials.env", root / rel / "credentials.env")
        (root / "compose.json").write_text(json.dumps({"services": {
            **{name: all_services[name] for name in migrated}, "unrelated": {"image": "busybox:1.37.0"},
        }}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        cmd = ["docker", "compose", "--project-directory", td, "-f", str(root / "compose.json")]
        private = [n for n in migrated if (ROOT / rel / (n+".conf")).exists()]
        direct = subprocess.run(cmd + ["--env-file", str(root/rel/"credentials.env"),
                                       "--dry-run", "create", private[0]], env=env,
                                capture_output=True, text=True, timeout=60)
        test.assertNotEqual(direct.returncode, 0)
        test.assertEqual(subprocess.run(cmd + ["--dry-run","create","unrelated"],env=env,
                                       capture_output=True,text=True,timeout=60).returncode,0)
        expected = {}
        for name in migrated:
            path=ROOT/rel/(name+".conf")
            if path.exists():
                prefix = "VPS_OP_GLIDER_" + host.upper() + "_" + name.upper().replace("-","_")+"_"
                def replacement(match):
                    key=prefix+match.group(1)
                    value="fixture-"+key+'-$"quote" #hash 尾\\\\'
                    env[key]=value
                    return value
                expected[name]=re.sub(r"[{][{]([A-Z][A-Z0-9_]*)[}][}]",replacement,path.read_text())
            else:
                expected[name]=(ROOT/rel/(name+".env")).read_text().removeprefix("GLIDER_CONFIG='").removesuffix("'"+chr(10))
        missing=dict(env)
        key=next(k for k in missing if k.startswith("VPS_OP_GLIDER_"))
        del missing[key]
        # Explicit command won't execute if one required selected directive is absent.
        denied=subprocess.run([sys.executable,str(ROOT/"scripts/vault-compose-env.py"),*cmd,
                               "config","--format","json"],env=missing,capture_output=True,text=True,timeout=60)
        test.assertNotEqual(denied.returncode,0)
        unsafe={**env,key:"fixture"+chr(10)+"listen=http://:666"}
        denied=subprocess.run([sys.executable,str(ROOT/"scripts/vault-compose-env.py"),
                               sys.executable,"-c","print('EXECUTED')"],env=unsafe,
                              capture_output=True,text=True,timeout=60)
        test.assertNotEqual(denied.returncode,0)
        test.assertNotIn("EXECUTED",denied.stdout)
        test.assertNotIn("listen=http",denied.stderr)
        q = subprocess.run([sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *cmd,
                            "config", "--format", "json"], env=env, capture_output=True, text=True, timeout=60)
        test.assertEqual(q.returncode, 0)
        services = json.loads(q.stdout)["services"]
        for name in migrated:
            test.assertEqual(services[name]["environment"], {
                "GLIDER_CONFIG": expected[name].replace("$", "$$"),
            })
