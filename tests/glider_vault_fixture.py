"""Synthetic frozen service and distinct vault env regression, shared by hosts."""
import json
import os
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
    refs = dict(line.split("=", 1) for line in (ROOT / f"glider/{host}.env").read_text().splitlines())
    test.assertEqual(len(set(refs.values())), len(migrated))
    for name in held:
        test.assertEqual(after[name], before[name], "unqualified proxy must remain unchanged")
    for name in migrated:
        with test.subTest(name=name):
            old, new = dict(before[name]), dict(after[name])
            test.assertEqual(old.pop("image"), "ppcelery/glider:latest")
            test.assertEqual(new.pop("image"), "ppcelery/glider:0.16.3-vault.1")
            test.assertEqual(old.pop("volumes"), [f"/opt/configs/glider/{host}/{name}.conf:/app/glider.conf:ro"])
            test.assertEqual(new.pop("tmpfs"), ["/run/glider:rw,noexec,nosuid,mode=0700"])
            test.assertEqual(new.pop("env_file"), [f"./glider/{host}-{name}-required.env"])
            test.assertEqual(old, new)
            field = "GLIDER_" + host.upper() + "_" + name.upper().replace("-", "_") + "_CONFIG"
            test.assertTrue(refs["VPS_OP_" + field].startswith("op://configs/"))
            test.assertIn("${VPS_RESOLVED_" + field + ":?", (ROOT / f"glider/{host}-{name}-required.env").read_text())


def assert_vault_routing(test, host, migrated):
    all_services = yaml.safe_load((ROOT / f"{host}-docker-compose.yml").read_text())["services"]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "glider").mkdir()
        for name in migrated:
            path = f"glider/{host}-{name}-required.env"
            shutil.copyfile(ROOT / path, root / path)
        shutil.copyfile(ROOT / f"glider/{host}.env", root / f"glider/{host}.env")
        (root / "compose.json").write_text(json.dumps({"services": {
            **{name: all_services[name] for name in migrated}, "unrelated": {"image": "busybox:1.37.0"},
        }}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        cmd = ["docker", "compose", "--project-directory", td, "-f", str(root / "compose.json")]
        direct = subprocess.run(cmd + ["--env-file", str(root / f"glider/{host}.env"),
                                       "--dry-run", "create", migrated[0]], env=env,
                                capture_output=True, text=True, timeout=60)
        test.assertNotEqual(direct.returncode, 0)
        test.assertEqual(subprocess.run(cmd + ["--dry-run", "create", "unrelated"], env=env,
                                       capture_output=True, text=True, timeout=60).returncode, 0)
        expected = {}
        for name in migrated:
            value = f"# fixture {name} literal $value\nlisten=http://:1234\n"
            expected[name] = value
            env["VPS_OP_GLIDER_" + host.upper() + "_" + name.upper().replace("-", "_") + "_CONFIG"] = value
        q = subprocess.run([sys.executable, str(ROOT / "scripts/vault-compose-env.py"), *cmd,
                            "config", "--format", "json"], env=env, capture_output=True, text=True, timeout=60)
        test.assertEqual(q.returncode, 0)
        services = json.loads(q.stdout)["services"]
        for name in migrated:
            test.assertEqual(services[name]["environment"], {
                "GLIDER_CONFIG": expected[name].replace("$", "$$"),
            })
