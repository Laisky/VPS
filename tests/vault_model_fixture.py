"""Shared synthetic, frozen-baseline Compose acceptance for vault migrations."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import yaml


def assert_vault_contract(test, repo, compose_file, service_name, legacy_fixture,
                          required_file, ref_file, expected_refs, credentials,
                          legacy_additions=None, top_level=None, normalize_current=None):
    """Compare actual pre-migration fixture with new service using synthetic values."""
    service = yaml.safe_load((repo / compose_file).read_text())["services"][service_name]
    test.assertEqual(service["env_file"], ["./" + required_file])
    refs = dict(line.split("=", 1) for line in (repo / ref_file).read_text().splitlines()
                if line and not line.startswith("#"))
    test.assertEqual(refs, {"VPS_OP_" + key: value for key, value in expected_refs.items()})
    old = json.loads((repo / legacy_fixture).read_text())
    old["env_file"] = ["legacy.env"]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for relative in (required_file, ref_file):
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / relative, target)
        legacy = dict(credentials, **(legacy_additions or {}))
        (root / "legacy.env").write_text(
            "\n".join(f"{key}='{value}'" for key, value in legacy.items()) + "\n")
        for name, cfg in (("legacy", old), ("current", service)):
            (root / f"{name}.json").write_text(json.dumps(
                {**(top_level or {}), "services": {service_name: cfg, "unrelated": {"image": "busybox:1.37.0"}}}))
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("VPS_OP_", "VPS_RESOLVED_"))
               and key not in (*credentials, "COMPOSE_FILE", "COMPOSE_PROFILES")}
        env["COMPOSE_DISABLE_ENV_FILE"] = "1"

        def compose(name, *args, injected=False, direct_ref=False, stale=False):
            cmd = ["docker", "compose", "--project-name", "vault-service-contract",
                   "--project-directory", str(root), "--file", str(root / f"{name}.json")]
            if direct_ref:
                cmd += ["--env-file", str(root / ref_file)]
            cmd += list(args)
            child = dict(env)
            if stale:
                child.update(credentials)
            if injected:
                child.update({"VPS_OP_" + key: value for key, value in credentials.items()})
                cmd = [sys.executable, str(repo / "scripts/vault-compose-env.py"), *cmd]
            return subprocess.run(cmd, env=child, capture_output=True, text=True, timeout=60)

        before = compose("legacy", "config", "--format", "json", service_name)
        after = compose("current", "config", "--format", "json", service_name, injected=True)
        test.assertEqual(before.returncode, 0, "Legacy fixture must render")
        test.assertEqual(after.returncode, 0, "Resolved credential fixture must render")
        expected = json.loads(before.stdout)["services"][service_name]
        current = json.loads(after.stdout)["services"][service_name]
        # A separately tested additive service feature may normalize only its
        # explicit differences while this fixture still proves credential parity.
        if normalize_current is not None:
            normalize_current(current, expected)
        test.assertEqual(expected, current)
        # Passing the public op reference file directly to Docker cannot supply
        # the separately mapped resolved namespace; even stale legacy variables
        # do not bypass this guard.
        for stale in (False, True):
            direct = compose("current", "--dry-run", "create", service_name,
                             direct_ref=True, stale=stale)
            test.assertNotEqual(direct.returncode, 0)
        test.assertNotEqual(compose("current", "--dry-run", "create", service_name).returncode, 0)
        test.assertEqual(compose("current", "--dry-run", "create", "unrelated").returncode, 0)
