"""BroadcastChannel's explicitly public presentation settings need no private repo."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class BroadcastChannelConfigTests(unittest.TestCase):
    def test_public_dotenv_rendering_without_private_source(self):
        service = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]["channel_boardcast"]
        self.assertEqual(service["env_file"], ["./configs/b1/broadcastchannel/runtime.env"])
        before = json.loads((ROOT / 'tests/fixtures/b1-broadcastchannel-before.json').read_text())
        self.assertEqual({k: v for k, v in service.items() if k != "env_file"},
                         {k: v for k, v in before.items() if k != "env_file"})
        source = ROOT / "configs/b1/broadcastchannel/runtime.env"
        self.assertNotIn("op://", source.read_text())
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "configs/b1/broadcastchannel").mkdir(parents=True)
            shutil.copyfile(source, root / "configs/b1/broadcastchannel/runtime.env")
            (root / "compose.json").write_text(json.dumps({"services": {"channel_boardcast": service}}))
            env = {"PATH": os.environ["PATH"], "HOME": str(root), "COMPOSE_DISABLE_ENV_FILE": "1"}
            result = subprocess.run(
                ["docker", "compose", "-p", "broadcast-config-contract",
                 "-f", str(root / "compose.json"), "config", "--format", "json", "channel_boardcast"],
                env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0)
            values = json.loads(result.stdout)["services"]["channel_boardcast"]["environment"]
            self.assertTrue(values["CHANNEL"])
            self.assertTrue(values["HEADER_INJECT"])
            self.assertTrue(values["FOOTER_INJECT"])
            self.assertEqual({key: values[key] for key in ['COMMENTS', 'NO_FOLLOW', 'NO_INDEX', 'LOCALE', 'TIMEZONE', 'RSS_BEAUTIFY']}, {'COMMENTS': 'true', 'NO_FOLLOW': 'false', 'NO_INDEX': 'false', 'LOCALE': 'zh', 'TIMEZONE': 'Asia/Shanghai', 'RSS_BEAUTIFY': 'true'})
            canonical = json.dumps(values, sort_keys=True, ensure_ascii=False,
                                   separators=(",", ":")).encode()
            self.assertEqual(hashlib.sha256(canonical).hexdigest(), 'a3c8d23d42e62aea944fdd36fe181175c93f05c01d32546c79369c385bf4b472')
            self.assertEqual(set(values), {
                "CHANNEL", "LOCALE", "TIMEZONE", "TELEGRAM", "TWITTER", "GITHUB",
                "PODCAST", "DISCORD", "FOOTER_INJECT", "HEADER_INJECT", "NO_FOLLOW",
                "NO_INDEX", "GOOGLE_SEARCH_SITE", "TAGS", "COMMENTS", "RSS_BEAUTIFY",
            })


if __name__ == "__main__":
    unittest.main()
