"""B1's encrypted Accounting backup augments, rather than replaces, Ramjet."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "VPS_OP_RAMJET_GO_ACCOUNTING_BACKUP_"
SECRET = "synthetic-archive-password-unique-32bytes"
PASSWORD = "synthetic-accounting-password"


def render(extra=None, common=None):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("VPS_OP_", "VPS_RESOLVED_"))}
    for line in (ROOT / "configs/common/go-ramjet/credentials.env").read_text().splitlines():
        if line.startswith("VPS_OP_"):
            env[line.split("=", 1)[0]] = "synthetic-fixture"
    env.update(common or {})
    env.update(extra or {})
    return subprocess.run([sys.executable, str(ROOT / "scripts/vault-compose-env.py"),
                           sys.executable, "-c",
                           'import os,json; print(json.dumps({k:json.loads(v) for k,v in os.environ.items() if k.startswith("VPS_RESOLVED_RAMJET_GO_VALUE_")}))'],
                          env=env, text=True, capture_output=True, timeout=30)


class AccountingBackupTests(unittest.TestCase):
    def setUp(self):
        self.extra = {PREFIX + "SECRET_USER": "accounting_backup",
                      PREFIX + "SECRET_PASSWORD": PASSWORD,
                      PREFIX + "SECRET_ARCHIVE_PASSPHRASE": SECRET}

    def test_b1_only_additive_encrypted_destination(self):
        home = render()
        b1 = render(self.extra)
        self.assertEqual(home.returncode, 0)
        self.assertEqual(b1.returncode, 0)
        baseline, result = json.loads(home.stdout), json.loads(b1.stdout)
        backup = result["VPS_RESOLVED_RAMJET_GO_VALUE_RAMJET__TASKS"]["postgres"]["encrypted_dbs"].pop()
        self.assertEqual(result, baseline)
        self.assertEqual(backup, {"host": "postgre", "port": 5432, "user": "accounting_backup",
                                  "password": PASSWORD, "database": "accounting",
                                  "backup_file_prefix": "backup/postgre/prod/accounting/",
                                  "backup_encryption_password": SECRET})
        entry = "configs/b1/accounting/backup.env"
        self.assertIn(entry, (ROOT / "configs/b1/env-files.txt").read_text().splitlines())
        self.assertNotIn(entry, (ROOT / "configs/home/env-files.txt").read_text().splitlines())

    def test_partial_invalid_or_conflicting_configuration_fails_closed(self):
        cases = [
            ({PREFIX + "SECRET_USER": "accounting_backup"}, {}),
            (self.extra | {PREFIX + "SECRET_USER": "other"}, {}),
            (self.extra | {PREFIX + "SECRET_ARCHIVE_PASSPHRASE": "short"}, {}),
            (self.extra | {PREFIX + "SECRET_PASSWORD": SECRET}, {}),
            (self.extra, {"VPS_OP_RAMJET_GO_META_TASKS_POSTGRES_DBS_0_DATABASE": "accounting"}),
            (self.extra, {"VPS_OP_RAMJET_GO_META_TASKS_POSTGRES_ENCRYPTED_DBS_0_BACKUP_FILE_PREFIX":
                          "/backup/postgre/prod/accounting/"}),
        ]
        for extra, common in cases:
            result = render(extra, common)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(SECRET, result.stdout + result.stderr)
            self.assertNotIn(PASSWORD, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
