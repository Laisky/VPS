"""Preserve B1 Redis's exact persistence contract and required public bind."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    "appendonly": "yes",
    "appendfsync": "everysec",
    "save": "",
    "dir": "/data",
    "dbfilename": "dump.rdb",
}


class RedisConfigContractTests(unittest.TestCase):
    def test_public_config_and_required_mount(self):
        service = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["redis"]
        before = json.loads((ROOT / "tests/fixtures/b1-redis-before.json").read_text())
        self.assertEqual({k: v for k, v in service.items() if k != "volumes"},
                         {k: v for k, v in before.items() if k != "volumes"})
        self.assertEqual(len(before["volumes"]), 2)
        self.assertEqual(service["volumes"], [
            before["volumes"][0],
            {
                "type": "bind",
                "source": "./configs/b1/redis/redis.conf",
                "target": "/usr/local/etc/redis/redis.conf",
                "read_only": True,
                "bind": {"create_host_path": False},
            },
        ])
        mount = next(x for x in service["volumes"] if isinstance(x, dict) and
                     x.get("target") == "/usr/local/etc/redis/redis.conf")
        self.assertEqual(mount["source"], "./configs/b1/redis/redis.conf")
        self.assertTrue(mount["read_only"])
        self.assertFalse(mount["bind"]["create_host_path"])
        source = ROOT / "configs/b1/redis/redis.conf"
        directives = [shlex.split(line) for line in source.read_text().splitlines()
                      if line and not line.lstrip().startswith("#")]
        self.assertEqual(len(directives), len(EXPECTED))
        self.assertEqual(dict(directives), EXPECTED)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "configs/b1/redis").mkdir(parents=True)
            (root / "configs/b1/redis/redis.conf").write_bytes(source.read_bytes())
            (root / "compose.json").write_text(json.dumps({"services": {"redis": service}}))
            result = subprocess.run(
                ["docker", "compose", "-p", "redis-config-contract",
                 "-f", str(root / "compose.json"), "config", "--format", "json", "redis"],
                env={"PATH": os.environ["PATH"], "HOME": str(root), "COMPOSE_DISABLE_ENV_FILE": "1"},
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0)
            config = next(x for x in json.loads(result.stdout)["services"]["redis"]["volumes"]
                          if x["target"] == mount["target"])
            self.assertEqual(config["source"], str(root / "configs/b1/redis/redis.conf"))
            self.assertTrue(config["read_only"])
            if "create_host_path" in config.get("bind", {}):
                self.assertFalse(config["bind"]["create_host_path"])

    @unittest.skipUnless(os.environ.get("REDIS_ENGINE_TEST") == "1",
                         "optional isolated exact-image persistence test")
    def test_aof_persists_key_after_restart(self):
        image = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["redis"]["image"]
        name = "redis-config-contract-" + uuid.uuid4().hex[:12]
        volume = name + "-data"

        def docker(*args, check=True):
            result = subprocess.run(["docker", *args], capture_output=True, timeout=60)
            if check:
                self.assertEqual(result.returncode, 0, f"isolated docker {args[0]} failed")
            return result

        def cli(*args, check=True):
            return docker("exec", name, "redis-cli", "-s", "/tmp/redis.sock", "--raw",
                          *args, check=check)

        def start():
            docker("run", "-d", "--name", name, "--network", "none", "--pull", "never",
                   "--mount", f"type=volume,source={volume},target=/data",
                   "--mount", f"type=bind,source={ROOT / 'configs/b1/redis/redis.conf'},target=/usr/local/etc/redis/redis.conf,readonly",
                   image, "redis-server", "/usr/local/etc/redis/redis.conf",
                   "--port", "0", "--unixsocket", "/tmp/redis.sock", "--unixsocketperm", "660")
            for _ in range(30):
                if cli("PING", check=False).stdout.strip() == b"PONG":
                    return
                time.sleep(0.25)
            self.fail("isolated Redis did not start")

        try:
            docker("volume", "create", volume)
            start()
            for key, expected in EXPECTED.items():
                lines = cli("CONFIG", "GET", key).stdout.decode().splitlines()
                self.assertEqual(lines, [key, expected])
            self.assertEqual(cli("SET", "fixture", "persistent").stdout.strip(), b"OK")
            docker("stop", "-t", "10", name)
            docker("rm", name)
            start()
            self.assertEqual(cli("GET", "fixture").stdout.strip(), b"persistent")
        finally:
            docker("rm", "-f", name, check=False)
            docker("volume", "rm", volume, check=False)


if __name__ == "__main__":
    unittest.main()
