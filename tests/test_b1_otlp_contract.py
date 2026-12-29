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

from go_ramjet_fixture import add_go_ramjet_synthetic_env
from accounting_fixture import add_accounting_synthetic_env

ROOT = Path(__file__).resolve().parents[1]
ENV_PATHS = {
    'proxy_bbt': ('/opt/configs/tinyproxy/auth.env', './tinyproxy/required.env', './configs/b1/tinyproxy/required.env'),
    'channel_boardcast': ('/opt/configs/env/b1/broadcastchannel.env', './broadcastchannel/b1.env', './configs/b1/broadcastchannel/runtime.env'),
    'postgre': ('/opt/configs/env/b1/postgre.env', './postgre/required.env', './configs/common/postgre/required.env'),
}
GLIDER_ENV_PATHS = {name: (f"./configs/b1/glider/{name}.env",)
                    for name in ("glider", "glider-isp", "glider-sg", "glider-warp")}
ENV_FIXTURES = {
    'proxy_bbt': 'AUTH_USER=synthetic-user\nAUTH_PASSWORD=synthetic-password\n',
    'postgre': 'POSTGRES_USER=synthetic-postgres\nPOSTGRES_PASSWORD=synthetic-password\n',
}
OTLP_ENV = {
    'APP_LOG_OTLP_ENDPOINT': 'http://observability-edge:4319',
    'APP_LOG_OTLP_TOKEN_FILE': '/run/observability/edge-token',
    'APP_LOG_OTLP_ALLOW_PRIVATE_HTTP': 'true',
    'APP_LOG_OTLP_HOST': 'b1', 'APP_LOG_OTLP_ENV': 'production',
}
MOUNTS = {
    '/run/observability/edge-token': '/var/lib/vps/credentials/observability/edge-token',
}


class B1ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (ROOT / 'compose/b1.yml').read_text()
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
    def render(cls, source, name, override=None):
        # Reject unknown env files or includes before Compose can read the host.
        model = yaml.safe_load(source)
        # The HAProxy vault input is unrelated to the OTLP contract. Validate
        # its exact known reference and remove only that synthetic dependency
        # before Compose can resolve any host environment.
        if model['services']['haproxy'].get('env_file') in (['./haproxy/required.env'], ['./configs/b1/haproxy/required.env']):
            source, count = re.subn(
                r'(?m)^([ ]*)env_file:\n\1  - \./(?:configs/b1/)?haproxy/required\.env\n',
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
        if 'graphql' in paths:
            allowed_paths['graphql'] = ('./graphql/b1-required.env', './configs/b1/graphql/runtime.env',)
        if 'pccs' in paths:
            allowed_paths['pccs'] = ('./pccs/b1-required.env', './configs/b1/pccs/required.env',)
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
               'SQL_DSN': 'synthetic-dsn', 'LOG_PUSH_TOKEN': 'synthetic-token', 'EDGE_TOKEN': 'synthetic-edge-token'}
        add_go_ramjet_synthetic_env(model, env)
        add_accounting_synthetic_env(model, env)
        args = ['docker', 'compose', '-p', 'b1-contract', '-f', str(compose)]
        if override is not None:
            override_file = cls.path / f'{name}-override.yml'
            override_file.write_text(override)
            args += ['-f', str(override_file)]
        result = subprocess.run(args + ['config', '--format', 'json'],
                                env=env, text=True, capture_output=True, timeout=60, check=True)
        return json.loads(result.stdout)

    def test_both_services_keep_required_mounts_and_grace(self):
        for name in ('graphql', 'go-ramjet'):
            with self.subTest(service=name):
                raw = self.spec['services'][name]
                rendered = self.current['services'][name]
                self.assertEqual(rendered['stop_grace_period'], '30s')
                self.assertEqual({k: rendered['environment'][k] for k in OTLP_ENV}, OTLP_ENV)
                self.assertNotIn('APP_LOG_OTLP_CA_FILE', rendered['environment'])
                self.assertFalse(any(m.get('target') == '/run/observability/ca.crt' for m in rendered['volumes']))
                self.assertFalse(any(h.startswith('observability-edge=') for h in rendered.get('extra_hosts', [])))
                for target, source in MOUNTS.items():
                    mount = next(m for m in raw['volumes'] if isinstance(m, dict) and m.get('target') == target)
                    self.assertEqual(mount['source'], source)
                    self.assertIs(mount['read_only'], True)
                    self.assertIs(mount['bind']['create_host_path'], False)
                    parsed = next(m for m in rendered['volumes'] if m.get('target') == target)
                    self.assertEqual(parsed['source'], source)
                    self.assertIs(parsed['read_only'], True)

    def test_only_transport_and_token_path_changes_relative_to_base(self):
        if self.base is None:
            self.skipTest('B1_BASE_REF is required for comparison')
        current = copy.deepcopy(self.current)
        base = copy.deepcopy(self.base)
        for name in ('graphql', 'go-ramjet'):
            service = current['services'][name]
            previous = base['services'][name]
            for k in ('APP_LOG_OTLP_ENDPOINT', 'APP_LOG_OTLP_ALLOW_PRIVATE_HTTP', 'APP_LOG_OTLP_CA_FILE'):
                service['environment'].pop(k, None)
                previous['environment'].pop(k, None)
            service.pop('extra_hosts', None)
            previous.pop('extra_hosts', None)
            if name == 'graphql':
                for candidate in (service, previous):
                    for key in tuple(candidate['environment']):
                        if key.startswith('LAISKY_BLOG_GRAPHQL_') or key == 'GOOGLE_APPLICATION_CREDENTIALS':
                            candidate['environment'].pop(key)
                    candidate['command'] = ['--config=' if arg.startswith('--config=') else arg for arg in candidate['command']]
                    candidate['volumes'] = [m for m in candidate['volumes'] if m.get('target') not in ('/etc/laisky-blog-graphql', '/opt/configs/arweave')]
            for candidate in (service, previous):
                candidate['volumes'] = [m for m in candidate['volumes'] if m.get('target') not in ('/run/observability/edge-token', '/run/observability/ca.crt')]
            if name == 'go-ramjet':
                # Normalize only the independently frozen settings migration,
                # whether the historical comparison is before or after it.
                for candidate in (service, previous):
                    candidate['environment'] = {key: value for key, value in candidate['environment'].items()
                                                if not key.startswith('RAMJET__')}
                    candidate['volumes'] = [m for m in candidate['volumes']
                                            if m.get('target') != '/etc/go-ramjet/settings.yml']
                    command = candidate.get('command', [])
                    if '-c' in command:
                        ix = command.index('-c')
                        if command[ix+1] == '/etc/go-ramjet/settings.yml':
                            command[ix:ix+2] = ['--config=']
        if "accounting" not in base["services"]:
            current["services"].pop("accounting", None)
        self.assertEqual(current, base)

    def test_oneapi_private_transport_and_token_canonical(self):
        override = yaml.safe_load((ROOT / 'compose/overlays/b1/one-api.yml').read_text())['services']['oneapi']
        env = override['environment']
        self.assertEqual(env['OTEL_EXPORTER_OTLP_ENDPOINT'], 'http://observability-edge:4319')
        self.assertEqual(env['OTEL_EXPORTER_OTLP_INSECURE'], 'true')
        self.assertNotIn('OTEL_EXPORTER_OTLP_CERTIFICATE', env)
        self.assertEqual(env['OTEL_EXPORTER_OTLP_HEADERS'], 'Authorization=Bearer%20$'+'{EDGE_TOKEN:?Set EDGE_TOKEN}')
        self.assertNotIn('extra_hosts', override)
        self.assertNotIn('volumes', override)
        rows = dict(row.split('=', 1) for row in (ROOT / 'configs/b1/observability/edge-server.env').read_text().splitlines())
        ref = rows['VPS_OP_GO_FLUENTD_OTLP_TOKEN']
        self.assertRegex(ref, r'^op://configs/\S+$')
        manifest = json.loads((ROOT / 'configs/b1/files.json').read_text())['files']
        self.assertEqual([m for m in manifest if m['path'] == 'observability/edge-token'], [{'path':'observability/edge-token', 'reference':ref, 'mode':'0600'}])
        self.assertEqual((ROOT / 'configs/b1/one-api/edge.env').read_text(), f'EDGE_TOKEN={ref}\n')
        self.assertEqual((ROOT / 'configs/b1/env-files.txt').read_text().splitlines().count('configs/b1/one-api/edge.env'), 1)
        rendered = self.render(self.raw, 'oneapi-current', (ROOT / 'compose/overlays/b1/one-api.yml').read_text())
        service = rendered['services']['oneapi']
        actual = service['environment']
        self.assertEqual(actual['OTEL_EXPORTER_OTLP_ENDPOINT'], 'http://observability-edge:4319')
        self.assertEqual(actual['OTEL_EXPORTER_OTLP_INSECURE'], 'true')
        self.assertEqual(actual['OTEL_EXPORTER_OTLP_HEADERS'], 'Authorization=Bearer%20synthetic-edge-token')
        self.assertNotIn('OTEL_EXPORTER_OTLP_CERTIFICATE', actual)
        self.assertFalse(any(h.startswith('observability-edge=') for h in service.get('extra_hosts', [])))
        self.assertFalse(any(m.get('target') == '/run/observability/ca.crt' for m in service['volumes']))
        base = os.environ.get('B1_BASE_REF')
        if base:
            def historical(path):
                return subprocess.check_output(['git','show',f'{base}:{path}'],cwd=ROOT,text=True)
            old = self.render(historical('b1-docker-compose.yml'), 'oneapi-old', historical('observability/one-api.override.yml'))
            previous = old['services']['oneapi']
            # Only the three transport fields and exact retired TLS-specific
            # host entry/CA bind may differ, and no sibling service may change.
            for candidate in (service, previous):
                for key in ('OTEL_EXPORTER_OTLP_ENDPOINT', 'OTEL_EXPORTER_OTLP_INSECURE', 'OTEL_EXPORTER_OTLP_CERTIFICATE'):
                    candidate['environment'].pop(key, None)
                hosts = candidate.get('extra_hosts', [])
                candidate['extra_hosts'] = [h for h in hosts if h != 'b1.snake-carp.ts.net=100.122.41.16']
                if not candidate['extra_hosts']:
                    candidate.pop('extra_hosts')
                candidate['volumes'] = [m for m in candidate['volumes'] if m.get('target') != '/run/observability/ca.crt']
            if "accounting" not in old["services"]:
                rendered["services"].pop("accounting", None)
            self.assertEqual(rendered, old)



if __name__ == '__main__':
    unittest.main()
