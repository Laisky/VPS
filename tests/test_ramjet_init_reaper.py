"""Chromium descendants need an init reaper in every Docker Go Ramjet instance."""
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


class RamjetReaperTests(unittest.TestCase):
    def test_all_go_ramjet_services_have_init(self):
        services = []
        for path in ROOT.glob("*docker-compose.yml"):
            data = yaml.safe_load(path.read_text()) or {}
            for name, service in data.get("services", {}).items():
                image = str(service.get("image", ""))
                if not image.startswith("ppcelery/go-ramjet"):
                    continue
                services.append((path.name, name))
                with self.subTest(host=path.name, service=name):
                    self.assertIs(service.get("init"), True)
        self.assertIn(("home-docker-compose.yml", "go-ramjet"), services)


if __name__ == "__main__":
    unittest.main()
