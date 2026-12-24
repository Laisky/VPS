"""The active B1 One API container must reap orphaned subprocess descendants."""
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


class OneAPIReaperTests(unittest.TestCase):
    def test_oneapi_uses_docker_init(self):
        model = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())
        self.assertIs(model["services"]["oneapi"].get("init"), True)


if __name__ == "__main__":
    unittest.main()
