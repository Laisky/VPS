#!/usr/bin/env python3
"""Native exact gateway image: additive HTTPS and private HTTP share persistent pipelines."""
import base64
import gzip
import http.client
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import time
import uuid
import sys

IMAGE="otel/opentelemetry-collector-contrib@sha256:fd328de2552466ad78385e1b1289c3f2402b1c45f265b252aab1955b42845ac1"
TOKEN="synthetic-private-otlp-token"
def docker(*args):
    return subprocess.check_output(["docker",*args],stderr=subprocess.PIPE).decode().strip()
def request(ip,port,ctx,token,marker=None):
    host="fixture.local"
    conn=(http.client.HTTPSConnection(host,port,context=ctx,timeout=5) if ctx else http.client.HTTPConnection(ip,port,timeout=5))
    if ctx:conn._create_connection=lambda a,timeout,source_address=None:socket.create_connection((ip,port),timeout,source_address)
    h={"Content-Type":"application/json"}
    if token:h["Authorization"]="Bearer "+token
    payload={} if marker is None else {"resourceLogs":[{"scopeLogs":[{"scope":{"name":"fixture"},"logRecords":[{"body":{"stringValue":marker},"timeUnixNano":str(time.time_ns())}]}]}]}
    try:
        conn.request("POST","/v1/logs",body=json.dumps(payload),headers=h)
        response=conn.getresponse();response.read();return response.status
    finally:conn.close()

def main(config,backend_image):
    name="vps-home-http-test-"+uuid.uuid4().hex[:10]
    docker("network","create","--internal",name)
    containers=[]
    try:
        with tempfile.TemporaryDirectory(prefix="home-gateway-dual-") as td:
            root=Path(td);tls=root/"tls";tls.mkdir(mode=0o700);state=root/"state";state.mkdir(mode=0o700)
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=fixture.local",
                "-addext","subjectAltName=DNS:fixture.local","-keyout",str(tls/"home.key"),"-out",str(tls/"home.crt")],check=True,capture_output=True)
            cfg=root/"gateway.yaml";cfg.write_bytes(config.read_bytes())
            backend=root/"backend.py"
            backend.write_text("""import gzip,http.server,threading,time
class Handler(http.server.BaseHTTPRequestHandler):
 def do_POST(self):
  b=self.rfile.read(int(self.headers.get('Content-Length','0')))
  if self.headers.get('Content-Encoding')=='gzip':b=gzip.decompress(b)
  for marker in (b'fixture-legacy-https-log',b'fixture-private-http-log'):
   if marker in b: print(marker.decode(),flush=True)
  self.send_response(200);self.send_header('Content-Length','0');self.end_headers()
 def log_message(self,*a): pass
for port in (9428,10428,8428):
 s=http.server.ThreadingHTTPServer(('0.0.0.0',port),Handler)
 threading.Thread(target=s.serve_forever,daemon=True).start()
while True: time.sleep(1)
""")
            back=name+"-backend"
            docker("run","-d","--pull","never","--network",name,"--name",back,
                   "--network-alias","victoria-logs","--network-alias","victoria-metrics","--network-alias","victoria-traces",
                   "--mount",f"type=bind,src={backend},dst=/fixture.py,readonly","--entrypoint","python3",backend_image,"-u","/fixture.py")
            containers.append(back)
            gw=name+"-gateway"
            args=["--user","1000:1000","--mount",f"type=bind,src={cfg},dst=/etc/otelcol/config.yaml,readonly",
                "--mount",f"type=bind,src={tls},dst=/run/observability,readonly",
                "--mount",f"type=bind,src={state},dst=/var/lib/otelcol","-e","HOME_TOKEN="+TOKEN]
            docker("run","--rm","--pull","never","--network","none",*args,IMAGE,"validate","--config=/etc/otelcol/config.yaml")
            docker("run","-d","--pull","never","--network",name,"--name",gw,*args,IMAGE,"--config=/etc/otelcol/config.yaml")
            containers.append(gw)
            ip=json.loads(docker("inspect",gw))[0]["NetworkSettings"]["Networks"][name]["IPAddress"]
            ctx=ssl.create_default_context(cafile=str(tls/"home.crt"))
            for port,context,marker in [(4318,ctx,"fixture-legacy-https-log"),(4319,None,"fixture-private-http-log")]:
                for _ in range(20):
                    try:
                        if request(ip,port,context,None)==401:break
                    except OSError:pass
                    time.sleep(0.5)
                else:raise AssertionError("listener readiness/auth failure")
                assert request(ip,port,context,"wrong")==401
                assert request(ip,port,context,TOKEN,marker)==200
            for _ in range(20):
                logs=docker("logs",back)
                if logs.count("fixture-legacy-https-log")==1 and logs.count("fixture-private-http-log")==1:break
                time.sleep(0.5)
            else:raise AssertionError("shared export pipeline did not deliver both log markers exactly once")
            print("Native exact gateway: TLS and HTTP no/wrong auth401, authorized200; both unique logs exported through shared persistent pipeline exactly once.")
    finally:
        for c in reversed(containers):subprocess.run(["docker","rm","-f",c],capture_output=True)
        subprocess.run(["docker","network","rm",name],capture_output=True)

if __name__=="__main__":main(Path(sys.argv[1]),sys.argv[2])
