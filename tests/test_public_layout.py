"""Canonical layout preserves the original Compose entrypoints and native models."""
import hashlib
import io
import json
import os
import stat
from pathlib import Path
import subprocess
import tarfile
import tempfile
import uuid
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

    def test_canonical_docker_build_context_aliases(self):
        apps = ('arweave', 'ci', 'ego', 'gargantua', 'puppeteer', 'ramjet',
                'shadowsocks-rss', 'shadowsocks', 'tengine', 'trojan-go', 'pccs', 'postgre', 'tinyproxy', 'derper', 'glider')
        for app in apps:
            with self.subTest(app=app):
                old = ROOT / app
                new = ROOT / 'docker' / app
                self.assertTrue(old.is_symlink(), 'legacy context must remain a relative directory alias')
                self.assertEqual(os.readlink(old), f'docker/{app}')
                self.assertTrue(new.is_dir() and not new.is_symlink())
                self.assertTrue(any('Dockerfile' in f.name for f in new.rglob('*') if f.is_file()))

    def test_stable_app_configs_have_one_canonical_source(self):
        paths = {
            'postgre/b1.env': 'configs/b1/postgre/credentials.env',
            'postgre/dev.env': 'configs/dev/postgre/credentials.env',
            'postgre/required.env': 'configs/common/postgre/required.env',
            'tinyproxy/b1.env': 'configs/b1/tinyproxy/credentials.env',
            'tinyproxy/required.env': 'configs/b1/tinyproxy/required.env',
            'haproxy/b1.env': 'configs/b1/haproxy/credentials.env',
            'haproxy/required.env': 'configs/b1/haproxy/required.env',
            'pccs/b1.env': 'configs/b1/pccs/credentials.env',
            'pccs/b1-required.env': 'configs/b1/pccs/required.env',
            'minio/fs.env': 'configs/fs/minio/credentials.env',
            'minio/home.env': 'configs/home/minio/credentials.env',
            'minio/required.env': 'configs/common/minio/required.env',
            'broadcastchannel/b1.env': 'configs/b1/broadcastchannel/runtime.env',
            'graphql/b1.env': 'configs/b1/graphql/credentials.env',
            'graphql/b1-required.env': 'configs/b1/graphql/runtime.env',
            'redis/b1.conf': 'configs/b1/redis/redis.conf',
            'haproxy/b1.cfg': 'configs/b1/haproxy/haproxy.cfg',
        }
        paths.update({
            'trojan-go/b1-server.json': 'configs/b1/trojan-go/server.json',
            'hysteria/b1-server.json': 'configs/b1/hysteria/server.json',
            'one-api/b1.env': 'configs/b1/one-api/credentials.env',
            'observability/b1-edge.env': 'configs/b1/one-api/edge.env',
            'observability/b1-edge-server.env': 'configs/b1/observability/edge-server.env',
            'observability/one-api.override.yml': 'compose/overlays/b1/one-api.yml',
            'observability/one-api.image.yml': 'compose/overlays/b1/one-api-image.yml',
        })
        for legacy, canonical in paths.items():
            with self.subTest(path=legacy):
                old, new = ROOT / legacy, ROOT / canonical
                self.assertTrue(old.is_symlink())
                self.assertEqual(old.resolve(), new.resolve())
                self.assertTrue(new.is_file() and not new.is_symlink())
                self.assertTrue(old.read_bytes() == new.read_bytes())
        for host in ('b1', 'dev', 'fs', 'home'):
            entries = (ROOT / 'configs' / host / 'env-files.txt').read_text().splitlines()
            for legacy, canonical in paths.items():
                if canonical.startswith(f'configs/{host}/') and canonical.endswith('/credentials.env'):
                    self.assertIn(canonical, entries)
                    self.assertNotIn(legacy, entries)

    @unittest.skipUnless(os.environ.get('VPS_DOCKER_LAYOUT_TEST') == '1',
                         'opt-in isolated native Docker build-context proof')
    def test_directory_alias_preserves_native_build_and_ignore(self):
        # Do not use a real app image or external base: scratch isolates this
        # compatibility test from registries and application dependencies.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            original = root / 'app'
            original.mkdir()
            (original / 'payload.txt').write_text('fixture\n')
            (original / 'excluded.txt').write_text('private fixture\n')
            (original / 'Dockerfile').write_text('FROM scratch\nCOPY . /fixture/\n')
            (original / 'Dockerfile.dockerignore').write_text('excluded.txt\n')
            prefix = 'vps-layout-contract-' + uuid.uuid4().hex[:12]
            tags = [f'{prefix}:{name}' for name in ('baseline', 'alias', 'canonical')]

            def docker(*args, check=True):
                result = subprocess.run(['docker', *args], cwd=root,
                                        capture_output=True, timeout=90)
                if check:
                    self.assertEqual(result.returncode, 0, f'isolated docker {args[0]} failed')
                return result.stdout

            def render(tag, context):
                docker('build', '--network', 'none', '-t', tag, context)
                image = json.loads(docker('image', 'inspect', tag))[0]
                container = docker('create', tag, '/not-executed').decode().strip()
                try:
                    with tarfile.open(fileobj=io.BytesIO(docker('export', container))) as archive:
                        paths = set(archive.getnames())
                    self.assertIn('fixture/payload.txt', paths)
                    self.assertNotIn('fixture/excluded.txt', paths)
                finally:
                    docker('rm', container, check=False)
                return image['RootFS']['Layers']

            try:
                old = render(tags[0], 'app')
                (root / 'docker').mkdir()
                original.rename(root / 'docker/app')
                original.symlink_to('docker/app', target_is_directory=True)
                self.assertEqual(old, render(tags[1], 'app'))
                self.assertEqual(old, render(tags[2], 'docker/app'))
            finally:
                for tag in tags:
                    docker('image', 'rm', tag, check=False)

    @unittest.skipUnless(os.environ.get('VPS_DOCKER_LAYOUT_TEST') == '1',
                         'opt-in isolated native root-context build proof')
    def test_specialized_root_context_alias_preserves_real_copy_inputs(self):
        # Exercise the actual COPY source paths and restrictive DERPer
        # Dockerfile-specific ignore with scratch and public source bytes only.
        # The original app-root names and canonical -f path must both work.
        for app in ('derper', 'glider'):
            with self.subTest(app=app), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                source = ROOT / 'docker' / app
                paths = []
                for line in (source / 'Dockerfile').read_text().splitlines():
                    words = line.split()
                    if words and words[0] == 'COPY' and words[1].startswith(f'docker/{app}/'):
                        paths.append(words[1])
                self.assertTrue(paths)
                prefix = 'vps-layout-root-' + uuid.uuid4().hex[:12]
                tag = prefix + ':baseline'
                tags = [tag, prefix+':alias', prefix+':canonical']

                def build(path, name, inputs, ignore):
                    d = root / path
                    d.parent.mkdir(parents=True, exist_ok=True)
                    d.write_text('FROM scratch\n' + ''.join(
                        f'COPY {p} /fixture/{Path(p).name}\n' for p in inputs)
                        + ('COPY . /context/\n' if ignore else ''))
                    if ignore:
                        d.with_name(d.name+'.dockerignore').write_text(ignore)
                    r = subprocess.run(['docker','build','--network','none','-f',path,'-t',name,'.'],
                                       cwd=root,capture_output=True,timeout=90)
                    self.assertEqual(r.returncode,0,f'isolated {app} build failed')
                    c = subprocess.check_output(['docker','create',name,'/unused'],text=True).strip()
                    try:
                        data=subprocess.check_output(['docker','export',c])
                        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                            for p in inputs:
                                self.assertEqual(archive.extractfile('fixture/'+Path(p).name).read(),
                                                 (root/p).read_bytes())
                            self.assertNotIn('context/sensitive-fixture.txt',archive.getnames())
                    finally:
                        subprocess.run(['docker','rm',c],capture_output=True,check=False)
                    # COPY inputs must preserve content; only root-context
                    # layer paths differ in the explicit exclusion proof.
                    return [ (root/p).read_bytes() for p in inputs ]

                try:
                    original = [p.removeprefix('docker/') for p in paths]
                    for old,new in zip(original,paths):
                        dest=root/old;dest.parent.mkdir(parents=True,exist_ok=True)
                        dest.write_bytes((ROOT/new).read_bytes())
                    (root/'sensitive-fixture.txt').write_text('synthetic excluded')
                    ignore_path=source/'Dockerfile.dockerignore'
                    ignore=ignore_path.read_text() if ignore_path.exists() else ''
                    old_ignore=ignore.replace('!docker/\n','').replace('!docker/derper/','!derper/')
                    old=build(f'{app}/Dockerfile',tags[0],original,old_ignore)
                    (root/'docker').mkdir()
                    (root/app).rename(root/'docker'/app)
                    (root/app).symlink_to('docker/'+app,target_is_directory=True)
                    self.assertEqual(old,build(f'{app}/Dockerfile',tags[1],paths,ignore))
                    self.assertEqual(old,build(f'docker/{app}/Dockerfile',tags[2],paths,ignore))
                finally:
                    for tag in tags:
                        subprocess.run(['docker','image','rm',tag],capture_output=True,check=False)

    def test_postgre_build_script_uses_repository_root_for_one_context(self):
        # Stub Docker before its first side-effect: prove both script aliases
        # select the exact same absolute repository build context.
        with tempfile.TemporaryDirectory() as td:
            bin_dir = Path(td)
            docker = bin_dir / 'docker'
            docker.write_text('#!/usr/bin/env python3\nimport json,sys\nif sys.argv[1] == "build": print(json.dumps(sys.argv[1:])); sys.exit(42)\n')
            docker.chmod(0o700)
            env = dict(os.environ, PATH=str(bin_dir)+os.pathsep+os.environ['PATH'])
            for entry in ('postgre/test-image.sh', 'docker/postgre/test-image.sh'):
                with self.subTest(entry=entry):
                    result = subprocess.run(['bash', str(ROOT / entry)], cwd=bin_dir,
                                            env=env, capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 42)
                    args = json.loads(result.stdout.strip())
                    self.assertEqual(args[0], 'build')
                    self.assertEqual(args[2], str(ROOT / 'postgre/Dockerfile'))
                    self.assertEqual(args[-1], str(ROOT))

    def test_live_whole_directory_binds_remain_real_directories(self):
        # During the staged cutover the original mounted inode remains intact.
        # Exact bytes/modes and complete contents must match canonical source.
        for host in ('b1', 'fs'):
            with self.subTest(host=host):
                old = ROOT / 'nginx' / host
                new = ROOT / 'configs' / host / 'nginx'
                def inventory(d):
                    self.assertTrue(d.is_dir() and not d.is_symlink())
                    rows = {}
                    for p in d.rglob('*'):
                        if '__pycache__' in p.parts:
                            continue
                        self.assertTrue(p.is_file() and not p.is_symlink())
                        rows[str(p.relative_to(d))] = (hashlib.sha256(p.read_bytes()).hexdigest(), stat.S_IMODE(p.stat().st_mode))
                    return rows
                self.assertTrue(any(old.glob('*.conf')))
                self.assertEqual(inventory(old), inventory(new))
                if (ROOT / '.git').exists():
                    # Check the index, not only a working tree: an ignore
                    # rule must never silently omit a staged public route.
                    def tracked(directory):
                        paths = subprocess.check_output(
                            ['git', 'ls-files', '-z', '--', str(directory.relative_to(ROOT))],
                            cwd=ROOT).decode().split('\0')
                        return {str((ROOT / path).relative_to(directory)) for path in paths if path}
                    self.assertEqual(tracked(old), tracked(new))
                    self.assertEqual(set(inventory(new)), tracked(new))
                import yaml
                mounts = yaml.safe_load((ROOT / 'compose' / f'{host}.yml').read_text())['services']['nginx']['volumes']
                selected = [v for v in mounts if isinstance(v, dict) and v.get('target') == '/etc/nginx/conf.d']
                self.assertEqual(selected, [{'type': 'bind', 'source': f'./configs/{host}/nginx',
                                             'target': '/etc/nginx/conf.d', 'read_only': True,
                                             'bind': {'create_host_path': False}}])

    def test_offline_sh_glider_public_source(self):
        import urllib.parse
        import yaml
        p = ROOT / 'configs/sh/glider/glider.conf'
        values = dict(tuple(v.strip() for v in line.split('=', 1)) for line in p.read_text().splitlines() if line.strip())
        self.assertEqual(set(values), {'verbose', 'listen'})
        self.assertIn(values['verbose'].lower(), ('true', 'false'))
        url = urllib.parse.urlsplit(values['listen'])
        self.assertEqual((url.scheme, url.port), ('http', 17777))
        self.assertIn(url.hostname, (None, '0.0.0.0', '::'))
        self.assertFalse(any((url.username, url.password, url.path, url.query, url.fragment)))
        service = yaml.safe_load((ROOT / 'compose/sh.yml').read_text())['services']['glider']
        self.assertEqual(service['volumes'], ['./configs/sh/glider/glider.conf:/app/glider.conf:ro'])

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
