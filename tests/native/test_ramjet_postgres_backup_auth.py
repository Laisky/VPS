#!/usr/bin/env python3
"""Real authenticated pg_dump of only a disposable synthetic PostgreSQL fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[2]
REFS = ROOT / "configs/common/go-ramjet/credentials.env"
WRAPPER = ROOT / "scripts/vault-compose-env.py"
IMAGE = "postgres:17@sha256:2c8b5bd9fc09bfde001dd6a6f7cd19294a20be098d555b64c945a1de8a233a49"
PREFIX = "VPS_OP_RAMJET_GO_"
USER = "ramjet_fixture"
PASSWORD = "synthetic-db-login-not-archive-key"
ARCHIVE_PASSWORD = "synthetic-independent-archive-key"
DATABASE = "ramjet_source"


def run(args, **kwargs):
    return subprocess.run(args, capture_output=True, timeout=60, **kwargs)


def rendered_backup():
    declared = [line.split("=", 1)[0] for line in REFS.read_text().splitlines()
                if line and not line.startswith("#")]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
    env.update({key: "synthetic-fixture" for key in declared})
    values = {
        "META_TASKS_POSTGRES_DBS_0_HOST": "127.0.0.1",
        "SECRET_TASKS_POSTGRES_DBS_0_USER": USER,
        "SECRET_TASKS_POSTGRES_DBS_0_PASSWORD": PASSWORD,
        # The legacy fixture user alias deliberately matches: this isolates
        # the missing login secret, rather than accidentally failing on user.
        "SECRET_TASKS_POSTGRES_ENCRYPTED_DBS_0_USER": USER,
        "META_TASKS_POSTGRES_ENCRYPTED_DBS_0_DATABASE": DATABASE,
        "SECRET_TASKS_POSTGRES_ENCRYPTED_DBS_0_BACKUP_ENCRYPTION_PASSWORD": ARCHIVE_PASSWORD,
    }
    for key, value in values.items():
        if PREFIX + key in env:
            env[PREFIX + key] = value
    result = run([sys.executable, str(WRAPPER), sys.executable, "-c",
                  'import os; print(os.environ["VPS_RESOLVED_RAMJET_GO_VALUE_RAMJET__TASKS"])'],
                 env=env, text=True, check=True)
    return json.loads(result.stdout)["postgres"]


class NativeRamjetPostgresBackupAuth(unittest.TestCase):
    def test_rendered_encrypted_database_authenticates_real_pg_dump(self):
        config = rendered_backup()
        backup = config["encrypted_dbs"][0]
        self.assertEqual(backup["backup_encryption_password"], ARCHIVE_PASSWORD)
        self.assertNotEqual(backup["backup_encryption_password"], PASSWORD)
        self.assertNotIn(ARCHIVE_PASSWORD, backup["password"])
        name = "vps-ramjet-pgdump-test-" + uuid.uuid4().hex[:12]
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "postgres.env"
            f.write_text(f"POSTGRES_USER={USER}\nPOSTGRES_PASSWORD={PASSWORD}\nPOSTGRES_DB={DATABASE}\n")
            f.chmod(0o600)
            try:
                run(["docker", "run", "-d", "--name", name, "--network", "none",
                     "--env-file", str(f), IMAGE], check=True)
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline:
                    ready = run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", USER, "-d", DATABASE])
                    if ready.returncode == 0:
                        break
                    time.sleep(1)
                else:
                    self.fail("isolated PostgreSQL did not start")
                # Create only synthetic fixture data in the disposable container.
                run(["docker", "exec", "-i", name, "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1",
                     "-U", USER, "-d", DATABASE],
                    input=b"CREATE TABLE backup_probe (id int PRIMARY KEY); INSERT INTO backup_probe VALUES (1),(2);",
                    check=True)
                # initdb may trust loopback, so explicitly require SCRAM for
                # the test's TCP connection instead of relying on defaults.
                run(["docker", "exec", name, "sh", "-c",
                     'printf "local all all trust\nhost all all 127.0.0.1/32 scram-sha-256\n" > "$PGDATA/pg_hba.conf"'], check=True)
                run(["docker", "exec", name, "psql", "-X", "-qAt", "-U", USER, "-d", DATABASE,
                     "-c", "SELECT pg_reload_conf()"], check=True)
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    unauthenticated = run(["docker", "exec", name, "sh", "-c",
                                          'unset PGPASSWORD PGPASSFILE; exec psql -w -h 127.0.0.1 -U "$1" -d "$2" -c "SELECT 1"',
                                          "sh", USER, DATABASE])
                    if unauthenticated.returncode != 0 and b"no password supplied" in unauthenticated.stderr:
                        break
                    time.sleep(0.25)
                else:
                    self.fail("fixture did not establish required password authentication")
                # Pass only the rendered login secret, not the fixture's
                # POSTGRES_PASSWORD env or the separate archive passphrase.
                # Target host and database come from the real render.
                dump = run(["docker", "exec", "-i", name, "sh", "-c",
                            'IFS= read -r PGPASSWORD; export PGPASSWORD; unset PGPASSFILE; exec pg_dump -w -h "$1" -p "$2" -U "$3" -d "$4" --no-owner --no-acl',
                            "sh", backup["host"], str(backup["port"]), backup["user"], backup["database"]],
                           input=(backup["password"] + "\n").encode())
                self.assertEqual(dump.returncode, 0, "rendered backup login failed actual pg_dump authentication: " + ("no password supplied" if b"no password supplied" in dump.stderr else "other error"))
                self.assertEqual(backup["password"], PASSWORD)
                self.assertEqual(backup["user"], USER)
                self.assertIn(b"backup_probe", dump.stdout)
                # Verify real SQL restore in a second database of the same
                # disposable fixture; production network is unavailable.
                run(["docker", "exec", name, "createdb", "-U", USER, "ramjet_restore"], check=True)
                run(["docker", "exec", "-i", name, "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1",
                     "-U", USER, "-d", "ramjet_restore"], input=dump.stdout, check=True)
                count = run(["docker", "exec", name, "psql", "-X", "-qAt", "-U", USER, "-d", "ramjet_restore",
                             "-c", "SELECT count(*) FROM backup_probe"], text=True, check=True)
                self.assertEqual(count.stdout.strip(), "2")
            finally:
                # Exact owned ephemeral test container only; no shared volumes.
                run(["docker", "rm", "-f", name])


if __name__ == "__main__":
    unittest.main()
