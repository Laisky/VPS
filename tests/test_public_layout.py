"""Canonical-only repository layout and genuine native build context contracts."""
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import uuid
import unittest

ROOT=Path(__file__).resolve().parents[1]
HOSTS=('b1','dev','fs','home')
APPS=('arweave','ci','ego','gargantua','puppeteer','ramjet','shadowsocks-rss','shadowsocks','tengine','trojan-go','pccs','postgre','tinyproxy','derper','glider')
ALLOWED_ROOT={'.github','.gitignore','LICENSE','README.md','cmd','compose','configs','docker','docs','scripts','tests'}

class PublicLayoutTests(unittest.TestCase):
    def test_no_legacy_root_or_nested_aliases(self):
        if (ROOT/'.git').exists():
            tracked=subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode().split('\0')
            tracked=[ROOT/x for x in tracked if x]
        else:
            tracked=[p for p in ROOT.rglob('*') if p.is_file() or p.is_symlink()]
        self.assertEqual({p.relative_to(ROOT).parts[0] for p in tracked}, ALLOWED_ROOT)
        self.assertFalse(any(p.is_symlink() for p in tracked))
        cmd_paths=[p.relative_to(ROOT) for p in tracked if p.relative_to(ROOT).parts[0]=='cmd']
        self.assertTrue(cmd_paths)
        self.assertTrue(all(len(p.parts)>2 and p.parts[1]=='vpsctl' and (p.suffix=='.go' or p in {Path('cmd/vpsctl/go.mod'),Path('cmd/vpsctl/go.sum')}) for p in cmd_paths))

    def test_only_current_hosts_in_operational_compose_tree(self):
        expected = {f"{host}.yml" for host in ("b1", "dev", "fs", "home")}
        self.assertEqual({p.name for p in (ROOT/"compose").glob("*.yml")}, expected)

    def test_active_host_models_do_not_use_private_repo_host_sources(self):
        for host in ("b1", "dev", "fs", "home"):
            with self.subTest(host=host):
                result = subprocess.run(
                    ["docker", "compose", "--project-directory", str(ROOT),
                     "-f", str(ROOT/"compose"/f"{host}.yml"),
                     "config", "--no-interpolate", "--no-env-resolution", "--format", "json"],
                    cwd=ROOT, capture_output=True, timeout=30,
                    env=dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1"))
                self.assertEqual(result.returncode, 0, f"Compose parsing failed: {host}")
                for service in json.loads(result.stdout)["services"].values():
                    for mount in service.get("volumes", []):
                        if mount.get("type") == "bind":
                            self.assertNotIn("/opt/configs", mount["source"])
                    for entry in service.get("env_file", []):
                        path = entry["path"] if isinstance(entry, dict) else entry
                        self.assertNotIn("/opt/configs", path)

    def test_all_canonical_compose_models_parse(self):
        for host in HOSTS:
            with self.subTest(host=host):
                p=ROOT/'compose'/f'{host}.yml'
                self.assertTrue(p.is_file() and not p.is_symlink())
                r=subprocess.run(['docker','compose','-p','vps','--project-directory',str(ROOT),'-f',str(p),'config','--no-interpolate','--no-env-resolution','--format','json'],cwd=ROOT,env=dict(os.environ,COMPOSE_DISABLE_ENV_FILE='1'),capture_output=True,timeout=30)
                self.assertEqual(r.returncode,0,f'Compose parsing failed: {host}')
                self.assertTrue(json.loads(r.stdout)['services'])
        for host in ('b1','dev','fs','home'):
            for path in (ROOT/'configs'/host/'env-files.txt').read_text().splitlines():
                if path and not path.startswith('#'):
                    self.assertTrue(path.startswith('configs/'))
                    self.assertTrue((ROOT/path).is_file() and not (ROOT/path).is_symlink())

    def test_all_canonical_docker_contexts(self):
        for app in APPS:
            self.assertTrue(any('Dockerfile' in p.name for p in (ROOT/'docker'/app).rglob('*') if p.is_file()),app)

    @unittest.skipUnless(os.environ.get('VPS_DOCKER_LAYOUT_TEST')=='1','opt-in native root context proof')
    def test_root_context_actual_copy_inputs(self):
        # Scratch fixture exercises the real source paths from each scoped
        # Dockerfile without fetching any external base or handling credentials.
        for app in ('postgre','derper','glider'):
            with self.subTest(app=app),tempfile.TemporaryDirectory() as td:
                root=Path(td); source=ROOT/'docker'/app/'Dockerfile'
                paths=[]
                for line in source.read_text().splitlines():
                    words=line.split()
                    if words and words[0]=='COPY' and words[1].startswith('docker/'+app+'/'):
                        paths.append(words[1])
                self.assertTrue(paths,app)
                if app=='postgre':
                    self.assertEqual(set(paths),{'docker/postgre/observability-entrypoint.sh','docker/postgre/enable-pg-stat-statements.sh'})
                for p in paths:
                    dest=root/p;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes((ROOT/p).read_bytes())
                d=root/'docker'/app/'Dockerfile'
                ignore=source.with_name('Dockerfile.dockerignore')
                d.write_text('FROM scratch\n'+''.join(f'COPY {p} /fixture/{Path(p).name}\n' for p in paths)+('COPY . /context/\n' if ignore.exists() else ''))
                if ignore.exists():d.with_name('Dockerfile.dockerignore').write_bytes(ignore.read_bytes())
                (root/'sensitive-fixture.txt').write_text('synthetic excluded')
                tag='vps-canonical-context-'+uuid.uuid4().hex[:12]+':fixture'
                c=None
                try:
                    r=subprocess.run(['docker','build','--network','none','-f',str(d.relative_to(root)),'-t',tag,'.'],cwd=root,capture_output=True,timeout=90)
                    self.assertEqual(r.returncode,0,f'{app} native root build failed')
                    c=subprocess.check_output(['docker','create',tag,'/unused'],text=True).strip()
                    with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(['docker','export',c]))) as a:
                        for p in paths:
                            self.assertEqual(a.extractfile('fixture/'+Path(p).name).read(),(ROOT/p).read_bytes())
                        self.assertNotIn('context/sensitive-fixture.txt',a.getnames())
                finally:
                    if c:subprocess.run(['docker','rm',c],capture_output=True)
                    subprocess.run(['docker','image','rm',tag],capture_output=True)

    def test_postgre_build_script_canonical_context(self):
        with tempfile.TemporaryDirectory() as td:
            bin_dir=Path(td);docker=bin_dir/'docker'
            docker.write_text('#!/usr/bin/env python3\nimport json,sys\nif sys.argv[1] == "build": print(json.dumps(sys.argv[1:])); sys.exit(42)\n')
            docker.chmod(0o700)
            result=subprocess.run(['bash',str(ROOT/'docker/postgre/test-image.sh')],cwd=bin_dir,env=dict(os.environ,PATH=str(bin_dir)+os.pathsep+os.environ['PATH']),capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,42)
            args=json.loads(result.stdout.strip())
            self.assertEqual(args[0],'build')
            self.assertEqual(args[2],str(ROOT/'docker/postgre/Dockerfile'))
            self.assertEqual(args[-1],str(ROOT))

class RoleLaunchTests(unittest.TestCase):
    def test_edge_role_launcher_exact_canonical_args_and_image_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            launcher=root/"scripts/observability/edge-compose"
            launcher.parent.mkdir(parents=True)
            launcher.write_bytes((ROOT/"scripts/observability/edge-compose").read_bytes())
            launcher.chmod(0o755)
            refs=root/"configs/b1/observability/edge-server.env"
            refs.parent.mkdir(parents=True)
            refs.write_text("# synthetic references only\n")
            home=root/"fake-home"
            op=home/".local/bin/op"
            op.parent.mkdir(parents=True)
            op.write_text("#!/usr/bin/env python3\nimport sys,json,os\nprint(json.dumps([os.getcwd(),*sys.argv[1:]]))\n")
            op.chmod(0o755)
            env=dict(os.environ,HOME=str(home),VPS_EDGE_IMAGE="sha256:"+"a"*64)
            result=subprocess.run([str(launcher),"config","--quiet"],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0)
            self.assertEqual(json.loads(result.stdout),[str(root),"run","--env-file=./configs/b1/observability/edge-server.env","--","./scripts/vault-compose-env.py","docker","compose","--project-directory",str(root),"-p","observability-qualification","--profile","edge","-f","compose/observability/b1-edge.json","config","--quiet"])
            env["VPS_EDGE_IMAGE"]="some:latest"
            bad=subprocess.run([str(launcher),"config"],env=env,capture_output=True)
            self.assertNotEqual(bad.returncode,0)
            self.assertEqual(bad.stdout,b"")
