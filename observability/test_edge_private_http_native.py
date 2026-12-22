import pathlib,tempfile,json,uuid,subprocess,os,time,http.server,threading,http.client,ssl,socket,gzip,ipaddress
repo=pathlib.Path(__file__).resolve().parents[1]
tag=os.environ['VPS_EDGE_TEST_IMAGE']
assert tag.startswith('sha256:') or '@sha256:' in tag, 'Use exact immutable test image'
image=json.loads(subprocess.check_output(['docker','image','inspect',tag]))[0]['Id']
p=pathlib.Path(tempfile.mkdtemp(prefix='edge-dual-bridge-'));p.chmod(0o755)
project='edgefixture'+uuid.uuid4().hex[:8]
networks=[project+'-'+n for n in ('legacy','apps','unrelated')]
created=[];server=None;node=None;compose=None
def run(args,**kwargs):
 return subprocess.run(args,capture_output=True,text=True,timeout=kwargs.pop('timeout',30),**kwargs)
def check(args,**kwargs):
 q=run(args,**kwargs);assert q.returncode==0, 'fixture command failed: '+args[1];return q.stdout
try:
 for n in networks:
  check(['docker','network','create',n]);created.append(n)
  if n==networks[1]:
   # Engine20.10 needs an explicitly configured IPAM subnet for static addresses.
   subnet=json.loads(check(['docker','network','inspect',n]))[0]['IPAM']['Config'][0]['Subnet']
   check(['docker','network','rm',n]);created.remove(n)
   check(['docker','network','create','--subnet',subnet,n]);created.append(n)
 gateway=json.loads(check(['docker','network','inspect',networks[0]]))[0]['IPAM']['Config'][0]['Gateway']
 app_subnet=ipaddress.ip_network(json.loads(check(['docker','network','inspect',networks[1]]))[0]['IPAM']['Config'][0]['Subnet'])
 private_ip=str(app_subnet.broadcast_address-5)
 seen=[]
 class Peer(http.server.BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def do_POST(self):
   raw=self.rfile.read(int(self.headers['Content-Length']))
   if self.headers.get('Authorization')!='Bearer synthetic-home-token':self.send_response(401);self.end_headers();return
   if self.headers.get('Content-Encoding')=='gzip':raw=gzip.decompress(raw)
   seen.append((self.path,raw))
   body=b'{}'
   self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 server=http.server.ThreadingHTTPServer((gateway,0),Peer)
 threading.Thread(target=server.serve_forever,daemon=True).start()
 a=json.loads((repo/'observability/edge-private.json').read_text());o=a['settings']['otlp'];z=o['destinations'][0]
 for signal in ('logs','metrics','traces'):z[signal+'_endpoint']='http://'+gateway+':'+str(server.server_port)+'/v1/'+signal
 o['tls_cert_file']='/fixture/tls.crt';o['tls_key_file']='/fixture/tls.key';o['private_http_listen_addr']=private_ip+':4319'
 (p/'edge.json').write_text(json.dumps(a));(p/'edge.json').chmod(0o644)
 check(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(p/'tls.key'),'-out',str(p/'tls.crt'),'-days','1','-subj','/CN=fixture-edge'])
 (p/'tls.key').chmod(0o644);(p/'tls.crt').chmod(0o644)
 state=p/'state';state.mkdir();state.chmod(0o700)
 for sub in ('otlp','legacy'):
  d=state/sub;d.mkdir();d.chmod(0o700)
 c=json.loads((repo/'observability/edge-private.compose.json').read_text());c['name']=project
 c['networks']['default']['name']=networks[0];c['networks']['vps']['name']=networks[1]
 e=c['services']['edge'];e['image']=image;e['restart']='no';e['ports']=[];e['extra_hosts']=[];e['networks']['vps']['ipv4_address']=private_ip
 e['environment']['GO_FLUENTD_OTLP_TOKEN']='synthetic-edge-token';e['environment']['GO_FLUENTD_HOME_TOKEN']='synthetic-home-token'
 e['environment']['NO_PROXY']=gateway
 e['volumes']=[{'type':'bind','source':str(p/'edge.json'),'target':'/etc/edge.json','read_only':True},{'type':'bind','source':str(p),'target':'/fixture','read_only':True},{'type':'bind','source':str(state),'target':'/state'}]
 f=p/'compose.json';f.write_text(json.dumps(c))
 compose=['docker','compose','-p',project,'-f',str(f),'--profile','edge']
 check(compose+['up','-d','--pull','never','edge'])
 node=check(compose+['ps','-q','edge']).strip();assert node
 x=json.loads(check(['docker','inspect',node]))[0];ips={k:v['IPAddress'] for k,v in x['NetworkSettings']['Networks'].items()}
 assert set(ips)==set(networks[:2]) and not x['HostConfig']['PortBindings']
 assert ips[networks[1]]==private_ip
 for _ in range(80):
  try:
   with socket.create_connection((ips[networks[1]],4319),0.2):break
  except OSError:time.sleep(0.15)
 else:
  q=run(["docker","inspect",node,"--format","{{.State.Status}} {{.State.ExitCode}}"]); print("fixture state",q.stdout)
  q=run(["docker","logs","--tail","30",node]);print("synthetic logs",q.stderr[-2000:],q.stdout[-2000:])
  # Internal bridges may be intentionally inaccessible from host; actual app bridge checks determine acceptance.
 # use actual application bridge alias and HTTP wire, no host port;
 # hold stdin open until response to avoid TCP half-close cancellation
 def probe(net,host,auth,signal,body=b'{}'):
  headers=f"POST /v1/{signal} HTTP/1.1\r\nHost: {host}:4319\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n"
  if auth:headers+="Authorization: Bearer "+auth+"\r\n"
  wire=headers+"\r\n"+body.decode("utf8")
  return run(['docker','run','-i','--rm','--pull','never','--network',net,'--entrypoint','/bin/sh','haproxy:2.5.1-alpine','-c','(cat; sleep 3) | nc -w 6 "$1" 4319','fixture',host],input=wire,timeout=12)
 metric_body=json.dumps({'resourceMetrics':[{'scopeMetrics':[{'metrics':[{'name':'fixture.auth.metric','gauge':{'dataPoints':[{'timeUnixNano':str(time.time_ns()),'asInt':'1'}]}}]}]}]},separators=(',',':')).encode()
 for auth,code in [(None,'401'),('wrong','401'),('synthetic-edge-token','200')]:
  x=probe(networks[1],'observability-edge',auth,'metrics',metric_body)
  if code=='200' and 'HTTP/1.1 503' in x.stdout:
   for _ in range(10):
    time.sleep(1);x=probe(networks[1],'observability-edge',auth,'metrics',metric_body)
    if 'HTTP/1.1 200' in x.stdout:break
  assert ('HTTP/1.1 '+code) in x.stdout, ('private receiver auth response',code,x.stdout[:1000],x.stderr[:100])
 for n,host in [(networks[0],ips[networks[0]]),(networks[2],ips[networks[1]])]:
  x=probe(n,host,'synthetic-edge-token','metrics')
  assert 'HTTP/1.' not in x.stdout,'private interface reachable from wrong bridge'
 # old TLS remains available on its original network
 ctx=ssl.create_default_context(cafile=str(p/'tls.crt'))
 ctx.check_hostname=False # synthetic cert lacks live host DNS; chain is exact fixture cert
 c=http.client.HTTPSConnection(ips[networks[0]],4318,context=ctx,timeout=5)
 c.request('POST','/v1/metrics',metric_body,{'Content-Type':'application/json','Authorization':'Bearer synthetic-edge-token'})
 q=c.getresponse();q.read();assert q.status==200;c.close()
 now=str(time.time_ns())
 payloads={
  'logs':{'resourceLogs':[{'scopeLogs':[{'logRecords':[{'timeUnixNano':now,'body':{'stringValue':'fixture-edge-log'}}]}]}]},
  'metrics':{'resourceMetrics':[{'scopeMetrics':[{'metrics':[{'name':'fixture.edge.metric','gauge':{'dataPoints':[{'timeUnixNano':now,'asInt':'7'}]}}]}]}]},
  'traces':{'resourceSpans':[{'scopeSpans':[{'spans':[{'traceId':'0123456789abcdef0123456789abcdef','spanId':'0123456789abcdef','name':'fixture-edge-span','startTimeUnixNano':now,'endTimeUnixNano':str(int(now)+1000)}]}]}]},
 }
 baseline_count={s:sum(q[0]=="/v1/"+s for q in seen) for s in payloads}
 for signal,v in payloads.items():
  x=probe(networks[1],'observability-edge','synthetic-edge-token',signal,json.dumps(v,separators=(',',':')).encode())
  assert 'HTTP/1.1 200' in x.stdout, ('signal rejected',signal,x.stdout[:100])
 for _ in range(60):
  if all(sum(q[0]=='/v1/'+s for q in seen)>baseline_count[s] for s in payloads):break
  time.sleep(0.25)
 else:raise AssertionError('fixture peer missing forwarded signal: '+str([q[0] for q in seen]))
 print('native exact-image dual bridge: app alias auth 401/401/200, all 3 authenticated forwarded signals, old TLS200, wrong legacy interface and unrelated bridge denied, no host publish. Image',image)
finally:
 if compose:
  if node:
   q=run(['docker','logs','--tail','100',node]);(p/'fixture-log.txt').write_text(q.stdout+q.stderr)
   try:
    import urllib.request
    d=urllib.request.urlopen('http://'+ips[networks[0]]+':8080/monitor',timeout=3).read().decode();(p/'fixture-metrics.txt').write_text(d)
   except Exception: pass
  q=run(compose+['down','--timeout','30'],timeout=50)
  print('fixture container cleanup',q.returncode)
 if server:server.shutdown();server.server_close()
 for n in reversed(created):
  q=run(['docker','network','rm',n]);assert q.returncode==0
 print('fixture directory retained for nonsecret evidence',p)
