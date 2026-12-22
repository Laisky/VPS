"""B1 Redis config is self-contained and its required bind remains read-only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class RedisConfigContractTests(unittest.TestCase):
    def test_public_config_and_required_mount(self):
        service = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["redis"]
        mounts = [x for x in service["volumes"] if isinstance(x, dict) and
                  x.get("target") == "/usr/local/etc/redis/redis.conf"]
        self.assertEqual(len(mounts), 1)
        mount = mounts[0]
        self.assertEqual(mount["source"], "./redis/b1.conf")
        self.assertTrue(mount["read_only"])
        self.assertFalse(mount["bind"]["create_host_path"])
        source = ROOT / "redis/b1.conf"
        directives = {line.split(maxsplit=1)[0] for line in source.read_text().splitlines() if line}
        self.assertEqual(directives, {"appendonly", "appendfsync", "save", "dir", "dbfilename"})
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "redis").mkdir()
            (root / "redis/b1.conf").write_bytes(source.read_bytes())
            (root / "compose.json").write_text(json.dumps({"services": {"redis": service}}))
            result = subprocess.run(
                ["docker", "compose", "-p", "redis-config-contract",
                 "-f", str(root / "compose.json"), "config", "--format", "json", "redis"],
                env={"PATH": os.environ["PATH"], "HOME": str(root), "COMPOSE_DISABLE_ENV_FILE": "1"},
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0)
            rendered = json.loads(result.stdout)["services"]["redis"]
            config = next(x for x in rendered["volumes"] if x["target"] == mount["target"])
            self.assertEqual(config["source"], str(root / "redis/b1.conf"))
            self.assertTrue(config["read_only"])
            self.assertEqual(rendered["command"], ["redis-server", "/usr/local/etc/redis/redis.conf"])


if __name__ == "__main__":
    unittest.main()
