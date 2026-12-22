"""Render b1 with synthetic env files and verify the application OTLP contract."""
import copy
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ENV_PATHS = {
    'proxy_bbt': ('/opt/configs/tinyproxy/auth.env', './tinyproxy/required.env'),
    'channel_boardcast': ('/opt/configs/env/b1/broadcastchannel.env', './broadcastchannel/b1.env'),
    'postgre': ('/opt/configs/env/b1/postgre.env', './postgre/required.env'),
}
GLIDER_ENV_PATHS = {name: (f"./glider/b1-{name}-required.env",)
                    for name in ("glider", "glider-isp", "glider-sg", "glider-warp")}
ENV_FIXTURES = {
    'proxy_bbt': 'AUTH_USER=synthetic-user\nAUTH_PASSWORD=synthetic-password\n',
    'postgre': 'POSTGRES_USER=synthetic-postgres\nPOSTGRES_PASSWORD=synthetic-password\n',
}
OTLP_ENV = {
    'APP_LOG_OTLP_ENDPOINT': 'https://b1.snake-carp.ts.net:14319',
    'APP_LOG_OTLP_TOKEN_FILE': '/run/observability/edge-token',
    'APP_LOG_OTLP_CA_FILE': '/run/observability/ca.crt',
    'APP_LOG_OTLP_HOST': 'b1', 'APP_LOG_OTLP_ENV': 'production',
}
MOUNTS = {
    '/run/observability/edge-token': '/opt/configs/observability/secrets/app-otlp-token',
    '/run/observability/ca.crt': '/opt/configs/observability/secrets/ca.crt',
}


class B1ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (ROOT / 'b1-docker-compose.yml').read_text()
        cls.spec = yaml.safe_load(cls.raw)
        cls.temp = tempfile.TemporaryDirectory(prefix='b1-synthetic-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.path = Path(cls.temp.name)
        cls.current = cls.render(cls.raw, 'current')
        base = os.environ.get('B1_BASE_REF')
        cls.base = None
        if base:
            source = subprocess.check_output(
                ['git', 'show', f'{base}:b1-docker-compose.yml'], cwd=ROOT, text=True)
            cls.base = cls.render(source, 'base')

    @classmethod
    def render(cls, source, name):
        # Reject unknown env files or includes before Compose can read the host.
        model = yaml.safe_load(source)
        # The HAProxy vault input is unrelated to the OTLP contract. Validate
        # its exact known reference and remove only that synthetic dependency
        # before Compose can resolve any host environment.
        if model['services']['haproxy'].get('env_file') == ['./haproxy/required.env']:
            source, count = re.subn(
                r'(?m)^([ ]*)env_file:\n\1  - \./haproxy/required\.env\n',
                '', source)
            if count != 1:
                raise AssertionError('unexpected HAProxy envfile reference')
            model = yaml.safe_load(source)
        if model.get('include'):
            raise AssertionError('unexpected Compose include')
        paths = {key: service.get('env_file', []) for key, service in model['services'].items()
                 if service.get('env_file')}
        # Glider migration is unrelated to the OTLP contract. Permit only the
        # exact known references for independently migrated instances;
        # historical baseline commits have none.
        glider_present = set(paths) & set(GLIDER_ENV_PATHS)
        allowed_paths = {**ENV_PATHS, **{key: GLIDER_ENV_PATHS[key] for key in glider_present}}
        if 'pccs' in paths:
            allowed_paths['pccs'] = ('./pccs/b1-required.env',)
        if set(paths) != set(allowed_paths):
            raise AssertionError('unexpected env_file services')
        # Both legacy and new reference-backed envfiles use identical synthetic
        # credentials here, so Compose never opens real host files.
        for i, (service, allowed) in enumerate(allowed_paths.items()):
            actual = paths[service]
            if len(actual) != 1 or actual[0] not in allowed or source.count(actual[0]) != 1:
                raise AssertionError(f'unexpected env_file reference for {service}')
            target = cls.path / f'{i}.env'
            target.write_text(ENV_FIXTURES.get(service, 'GLIDER_CONFIG=synthetic-config\n' if service in GLIDER_ENV_PATHS else '# synthetic fixture; no production values\n'))
            source = source.replace(actual[0], str(target))
        compose = cls.path / f'{name}.yml'
        compose.write_text(source)
        env = {'PATH': os.environ['PATH'], 'HOME': str(cls.path),
               'COMPOSE_DISABLE_ENV_FILE': '1', 'SESSION_SECRET': 'synthetic-session',
               'SQL_DSN': 'synthetic-dsn', 'LOG_PUSH_TOKEN': 'synthetic-token'}
        result = subprocess.run(['docker', 'compose', '-p', 'b1-contract', '-f',
                                 str(compose), 'config', '--format', 'json'],
                                env=env, text=True, capture_output=True, timeout=60, check=True)
        return json.loads(result.stdout)

    def test_both_services_keep_required_mounts_and_grace(self):
        for name in ('graphql', 'go-ramjet'):
            with self.subTest(service=name):
                raw = self.spec['services'][name]
                rendered = self.current['services'][name]
                self.assertEqual(rendered['stop_grace_period'], '30s')
                self.assertEqual({k: rendered['environment'][k] for k in OTLP_ENV}, OTLP_ENV)
                for target, source in MOUNTS.items():
                    mount = next(m for m in raw['volumes'] if isinstance(m, dict) and m.get('target') == target)
                    self.assertEqual(mount['source'], source)
                    self.assertIs(mount['read_only'], True)
                    self.assertIs(mount['bind']['create_host_path'], False)
                    parsed = next(m for m in rendered['volumes'] if m.get('target') == target)
                    self.assertEqual(parsed['source'], source)
                    self.assertIs(parsed['read_only'], True)

    def test_only_intended_ramjet_change_relative_to_base(self):
        if self.base is None:
            self.skipTest('B1_BASE_REF is required for comparison')
        current = copy.deepcopy(self.current)
        base = copy.deepcopy(self.base)
        service = current['services']['go-ramjet']
        self.assertEqual(service.pop('stop_grace_period'), '30s')
        for key, value in OTLP_ENV.items():
            self.assertEqual(service['environment'].pop(key), value)
        self.assertEqual(service.pop('extra_hosts'), ['b1.snake-carp.ts.net=100.122.41.16'])
        service['volumes'] = [m for m in service['volumes'] if m.get('target') not in MOUNTS]
        self.assertEqual(current, base)


if __name__ == '__main__':
    unittest.main()
