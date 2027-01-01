"""Host launcher resolves every declared reference and preserves Compose args."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LauncherTests(unittest.TestCase):
    def test_file_preparation_explicit_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            scripts = root / "scripts"
            scripts.mkdir()
            shutil.copyfile(ROOT / "scripts/vps-compose", scripts / "vps-compose")
            (scripts / "vps-compose").chmod(0o755)
            stub = scripts / "vps-materialize.py"
            stub.write_text("#!/usr/bin/env python3\nimport sys\nprint(sys.argv[1:])\n")
            stub.chmod(0o755)
            result = subprocess.run([str(scripts / "vps-compose"), "fs", "prepare-files"],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), "['fs']")
            bad = subprocess.run([str(scripts / "vps-compose"), "fs", "prepare-files", "extra"],
                                 capture_output=True, text=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(bad.stdout, "")

    def test_manifest_every_reference_and_exact_args(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            shutil.copytree(ROOT / "scripts", root / "scripts")
            for host in ("dev", "b1", "home", "fs"):
                manifest = root / f"configs/{host}/env-files.txt"
                manifest.parent.mkdir(parents=True)
                shutil.copyfile(ROOT / f"configs/{host}/env-files.txt", manifest)
            switch = root / "configs/home/ramjet-python/telemetry-enabled.conf"
            switch.parent.mkdir(parents=True, exist_ok=True)
            switch.write_text("false\n")
            home = root / "fake-home"
            bin_dir = home / ".local/bin"
            bin_dir.mkdir(parents=True)
            op = bin_dir / "op"
            op.write_text("""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
print(json.dumps({"op": args, "cwd": os.getcwd()}), flush=True)
os.environ["VPS_OP_FIXTURE"] = "synthetic"
split = args.index("--")
os.execvp(args[split+1], args[split+1:])
""")
            docker = bin_dir / "docker"
            docker.write_text("""#!/usr/bin/env python3
import json, os, sys
print(json.dumps({"docker": sys.argv[1:], "resolved": os.getenv("VPS_RESOLVED_FIXTURE"),
                  "raw": os.getenv("VPS_OP_FIXTURE")}))
""")
            op.chmod(0o755)
            docker.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=str(bin_dir) + os.pathsep + os.environ["PATH"])
            for host in ("dev", "b1", "home", "fs"):
                paths = [x for x in (root / f"configs/{host}/env-files.txt").read_text().splitlines() if x and not x.startswith("#")]
                for path in paths:
                    target = root / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("# synthetic reference fixture\n")
                result = subprocess.run([str(root / "scripts/vps-compose"), host,
                                         "up", "-d", "--no-deps", "fixture"],
                                        cwd=home, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0)
                first, last = [json.loads(line) for line in result.stdout.splitlines()]
                self.assertEqual(first["op"], ["run", *["--env-file=./" + x for x in paths], "--",
                                               "./scripts/vault-compose-env.py", "docker", "compose",
                                               "-p", "vps", "--project-directory", str(root), "-f", f"compose/{host}.yml",
                                               "up", "-d", "--no-deps", "fixture"])
                self.assertEqual(first["cwd"], str(root))
                self.assertEqual(last["resolved"], "synthetic")
                self.assertIsNone(last["raw"])
            # The compound mode preserves arbitrary literal arguments and
            # resolves the same manifest exactly once before running argv.
            result = subprocess.run([str(root / "scripts/vps-compose"), "b1",
                                     "exec-with-env", "docker", "fixture", "$literal", "space here"],
                                    cwd=home, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0)
            first, last = [json.loads(line) for line in result.stdout.splitlines()]
            paths = [x for x in (root / "configs/b1/env-files.txt").read_text().splitlines() if x and not x.startswith("#")]
            self.assertEqual(first["op"], ["run", *["--env-file=./" + x for x in paths], "--",
                                           "./scripts/vault-compose-env.py", "docker", "fixture", "$literal", "space here"])
            self.assertEqual(last["docker"], ["fixture", "$literal", "space here"])
            self.assertEqual(last["resolved"], "synthetic")
            self.assertIsNone(last["raw"])
            bad = subprocess.run([str(root / "scripts/vps-compose"), "b1", "exec-with-env"],
                                 env=env, capture_output=True, text=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(bad.stdout, "")
            # Missing reference fails before calling op or Docker.
            (root / "configs/home/minio/credentials.env").unlink()
            fail = subprocess.run([str(root / "scripts/vps-compose"), "home", "config"],
                                  env=env, capture_output=True, text=True)
            self.assertNotEqual(fail.returncode, 0)
            self.assertEqual(fail.stdout, "")
            fail = subprocess.run([str(root / "scripts/vps-compose"), "invalid", "config"],
                                  env=env, capture_output=True, text=True)
            self.assertNotEqual(fail.returncode, 0)


if __name__ == "__main__":
    unittest.main()
