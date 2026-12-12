"""Local contract for b1 PostgreSQL consumers and their TCP readiness probe."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class B1PostgresReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.services = yaml.safe_load((ROOT / "b1-docker-compose.yml").read_text())["services"]

    def test_startup_consumers_wait_for_healthy_postgres(self):
        for service in ("graphql", "oneapi"):
            with self.subTest(service=service):
                dependency = self.services[service].get("depends_on", {}).get("postgre")
                self.assertEqual(dependency, {"condition": "service_healthy"})
        # Ramjet only schedules optional independent PostgreSQL backups.
        self.assertNotIn("postgre", self.services["go-ramjet"].get("depends_on", {}))

    def test_probe_waits_for_tcp_and_preserves_nonready_exit(self):
        shell, command = self.services["postgre"].get("healthcheck", {}).get("test", [None, None])
        self.assertEqual(shell, "CMD-SHELL")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shim = root / "pg_isready"
            shim.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$PROBE_ARGS"\nexit "$PROBE_STATUS"\n')
            shim.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
            for status, settings, user, database in (
                ("2", {}, "postgres", "postgres"),
                ("1", {"POSTGRES_USER": "synthetic-user"}, "synthetic-user", "synthetic-user"),
                ("0", {"POSTGRES_USER": "synthetic-user", "POSTGRES_DB": "synthetic-db"},
                 "synthetic-user", "synthetic-db"),
            ):
                with self.subTest(status=status):
                    args = root / "args"
                    args.unlink(missing_ok=True)
                    env = {"PATH": directory + os.pathsep + os.defpath,
                           "PROBE_ARGS": str(args), "PROBE_STATUS": status, **settings}
                    # Compose converts escaped dollars to literal dollars in the container.
                    result = subprocess.run(["sh", "-c", command.replace("$$", "$")], env=env,
                                            timeout=5, check=False)
                    self.assertEqual(result.returncode, int(status))
                    self.assertEqual(args.read_text().splitlines(), [
                        "--host=127.0.0.1", "--timeout=2", "--username", user, "--dbname", database,
                    ])


if __name__ == "__main__":
    unittest.main()
