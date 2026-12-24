"""Synthetic two-hop native behavior; usage: python3 this_script.py CANDIDATE_IMAGE."""
import os,sys,tempfile,pathlib,subprocess,shutil,time,uuid
root=pathlib.Path(__file__).resolve().parents[2]
image=sys.argv[1]
helper='postgres:15-alpine'
tag='glider-template-'+uuid.uuid4().hex[:10];net=tag+'-net';backend=tag+'-backend';upstream=tag+'-upstream';proxy=tag+'-proxy'
def run(*args,env=None,check=True):
 r=subprocess.run(['docker',*args],env=env,capture_output=True,timeout=45)
 if check and r.returncode:raise RuntimeError('synthetic Docker operation failed')
 return r
def remove(name):run('rm','-f',name,check=False)
try:
 run('network','create','--internal',net)
 server="while true; do printf 'HTTP/1.0 200 OK\\r\\nContent-Length: 14\\r\\n\\r\\nglider-fixture' | nc -l -p 18081 >/dev/null; done"
 run('run','-d','--pull','never','--name',backend,'--network',net,'--entrypoint','/bin/sh',helper,'-c',server)
 direct=dict(os.environ,GLIDER_CONFIG='listen=http://:18082\n')
 run('run','-d','--pull','never','--name',upstream,'--network',net,'--tmpfs','/run/glider:rw,noexec,nosuid,mode=0700','-e','GLIDER_CONFIG',image,env=direct)
 config='listen=http://:18080\nforward=http://'+upstream+':18082\ncheck=http://'+backend+':18081\n'
 with tempfile.TemporaryDirectory() as td:
  fixture=pathlib.Path(td);script=fixture/'scripts/vault-compose-env.py';script.parent.mkdir()
  shutil.copyfile(root/'scripts/vault-compose-env.py',script)
  p=fixture/'configs/home/glider/glider-gfw.conf';p.parent.mkdir(parents=True)
  p.write_text('listen={{LISTEN_1_1}}\nforward={{FORWARD_1_1}}\ncheck=http://'+backend+':18081\n')
  env={k:v for k,v in os.environ.items() if not k.startswith(('VPS_OP_','VPS_RESOLVED_'))}
  env['VPS_OP_GLIDER_HOME_GLIDER_GFW_LISTEN_1_1']='http://:18080'
  env['VPS_OP_GLIDER_HOME_GLIDER_GFW_FORWARD_1_1']='http://'+upstream+':18082'
  child='import os;print(os.environ["VPS_RESOLVED_GLIDER_HOME_GLIDER_GFW_CONFIG"],end="")'
  r=subprocess.run([sys.executable,str(script),sys.executable,'-c',child],env=env,capture_output=True,check=True)
  assert r.stdout.decode()==config
  for mode,material in [('legacy with inert comments','# synthetic obsolete comment\n\n'+config),('public template',r.stdout.decode())]:
   run('run','-d','--pull','never','--name',proxy,'--network',net,'--tmpfs','/run/glider:rw,noexec,nosuid,mode=0700','-e','GLIDER_CONFIG',image,env=dict(os.environ,GLIDER_CONFIG=material))
   for _ in range(35):
    result=run('run','--rm','--pull','never','--network',net,'--entrypoint','/bin/sh','-e','http_proxy=http://'+proxy+':18080',helper,'-c','wget -qO- -T 2 http://'+backend+':18081/',check=False)
    if result.returncode==0 and result.stdout==b'glider-fixture':break
    time.sleep(.3)
   else:raise RuntimeError('synthetic forwarding failed')
   assert run('exec',proxy,'stat','-c','%a','/run/glider/glider.conf').stdout.strip()==b'600'
   assert b'GLIDER_CONFIG=' not in run('exec',proxy,'cat','/proc/1/environ').stdout
   print(mode,'native isolated two-hop forwarding and tmpfs/pass-through acceptance')
   remove(proxy)
finally:
 for name in (proxy,upstream,backend):remove(name)
 run('network','rm',net,check=False)
