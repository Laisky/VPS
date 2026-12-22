"""Protect the complete Stirling PDF state when relocating its Git-backed bind."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
OLD = "/opt/configs/stirling-pdf:/configs"
NEW = {
    "type": "bind",
    "source": "/var/lib/stirling-pdf/configs",
    "target": "/configs",
    "bind": {"create_host_path": False},
}


class StirlingPDFStateTests(unittest.TestCase):
    def test_only_private_state_bind_changes(self):
        service = yaml.safe_load((ROOT / "home-docker-compose.yml").read_text())["services"]["pdf"]
        old = json.loads((ROOT / "tests/fixtures/home-stirling-pdf-before.json").read_text())
        old["volumes"][old["volumes"].index(OLD)] = NEW
        self.assertEqual(service, old)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose required")
    def test_missing_state_directory_cannot_create_empty_database(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "configs"
            project = "stirling-state-" + uuid.uuid4().hex[:10]
            image = "redis:8.6.10"
            # No image pull, no service start, no real state. The normalized
            # Compose model must refuse implicit creation of its source path.
            cfg = {"services": {"pdf": {"image": image, "volumes": [{**NEW, "source": str(target)}]}}}
            path = root / "compose.json"
            path.write_text(json.dumps(cfg))
            command = ["docker", "compose", "-p", project, "-f", str(path)]
            rendered = subprocess.run([*command, "config", "--format", "json"], capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(rendered.stdout)["services"]["pdf"]["volumes"][0]["bind"]["create_host_path"], False)
            available = subprocess.run(["docker", "image", "inspect", image], capture_output=True)
            if available.returncode == 0:
                try:
                    failed = subprocess.run([*command, "create", "--pull", "never", "pdf"], capture_output=True, text=True)
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertFalse(target.exists())
                    target.mkdir()
                    accepted = subprocess.run([*command, "create", "--pull", "never", "pdf"], capture_output=True, text=True)
                    self.assertEqual(accepted.returncode, 0)
                finally:
                    subprocess.run([*command, "down"], capture_output=True)


if __name__ == "__main__":
    unittest.main()
