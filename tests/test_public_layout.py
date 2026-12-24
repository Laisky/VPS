"""Canonical layout preserves the original Compose entrypoints and native models."""
import json
import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOSTS = ('b1', 'dev', 'fs', 'hk', 'home', 'racknerd', 'sh', 'vultr')


class PublicLayoutTests(unittest.TestCase):
    def test_canonical_host_compose_and_legacy_entrypoint(self):
        for host in HOSTS:
            with self.subTest(host=host):
                legacy = ROOT / f'{host}-docker-compose.yml'
                canonical = ROOT / 'compose' / f'{host}.yml'
                self.assertTrue(legacy.is_symlink(), 'legacy path must be a relative alias')
                self.assertEqual(os.readlink(legacy), f'compose/{host}.yml')
                self.assertTrue(canonical.is_file() and not canonical.is_symlink())
                self.assertEqual(legacy.read_bytes(), canonical.read_bytes())
                # Explicit project directory for canonical invocation; the legacy path
                # must remain usable without the flag by existing callers.
                options = ['config', '--no-interpolate', '--no-env-resolution', '--format', 'json']
                environment = dict(os.environ, COMPOSE_DISABLE_ENV_FILE='1')
                def render(argv):
                    result = subprocess.run(['docker', 'compose', '-p', 'vps', *argv, *options],
                                            cwd=ROOT, env=environment, capture_output=True,
                                            text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, f'Compose parsing failed: {host}')
                    return json.loads(result.stdout)
                old = render(['-f', str(legacy)])
                new = render(['--project-directory', str(ROOT), '-f', str(canonical)])
                # Avoid emitting complete Compose models in a failed assertion.
                self.assertTrue(old == new, f'Compose path/model mismatch: {host}')

    def test_canonical_manifests_retain_legacy_aliases(self):
        specs = [('compose-env', '.txt', 'env-files.txt', ('b1', 'dev', 'fs', 'home')),
                 ('compose-files', '.json', 'files.json', ('b1', 'fs'))]
        for directory, suffix, filename, hosts in specs:
            for host in hosts:
                with self.subTest(host=host, directory=directory):
                    old = ROOT / directory / (host + suffix)
                    new = ROOT / 'configs' / host / filename
                    self.assertTrue(old.is_symlink())
                    self.assertEqual(os.readlink(old), f'../configs/{host}/{filename}')
                    self.assertTrue(new.is_file() and not new.is_symlink())
                    self.assertTrue(old.read_bytes() == new.read_bytes())


if __name__ == '__main__':
    unittest.main()
