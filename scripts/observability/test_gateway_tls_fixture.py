#!/usr/bin/env python3
"""Exact-image isolated gateway TLS rotation and authenticated rollback fixture."""
import http.client
import json
from pathlib import Path
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import uuid

def docker(*args):
    return subprocess.check_output(["docker",*args],stderr=subprocess.PIPE).decode().strip()

def openssl(*args):
    subprocess.run(["openssl",*map(str,args)],check=True,capture_output=True)

def leaf(root, num):
    key=root/f"leaf{num}.key"; csr=root/f"leaf{num}.csr"; cert=root/f"leaf{num}.crt"
    openssl("req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=home2.snake-carp.ts.net","-keyout",key,"-out",csr)
    ext=root/"ext.cnf"; ext.write_text("subjectAltName=DNS:home2.snake-carp.ts.net\nextendedKeyUsage=serverAuth\n")
    openssl("x509","-req","-in",csr,"-CA",root/"ca.crt","-CAkey",root/"ca.key","-set_serial",str(num+100),
            "-days","2","-extfile",ext,"-out",cert)
    return cert,key

def install(target, pair):
    for src,name in zip(pair,("home.crt","home.key")):
        temp=target/("."+name+".tmp");temp.write_bytes(src.read_bytes());temp.chmod(0o600)
        os.replace(temp,target/name)

def probe(ip, ca):
    ctx=ssl.create_default_context(cafile=str(ca))
    for _ in range(20):
        try:
            statuses=[]; identities=[]
            for auth in (False,True):
                c=http.client.HTTPSConnection("home2.snake-carp.ts.net",4318,context=ctx,timeout=3)
                c._create_connection=lambda a,timeout,source_address=None:socket.create_connection((ip,4318),timeout,source_address)
                c.connect();identities.append(c.sock.getpeercert(binary_form=True))
                h={"Content-Type":"application/json"}
                if auth:h["Authorization"]="Bearer synthetic-token"
                c.request("POST","/v1/metrics",body=b"{}",headers=h)
                r=c.getresponse();r.read();statuses.append(r.status);c.close()
            assert statuses==[401,200] and identities[0]==identities[1]
            return identities[0]
        except (OSError,http.client.HTTPException):
            time.sleep(0.5)
    raise AssertionError("TLS/auth readiness not reached")

def main(image):
    name="vps-gateway-tls-fixture-"+uuid.uuid4().hex[:10]
    docker("network","create","--internal",name)
    started=False
    try:
        with tempfile.TemporaryDirectory(prefix="gateway-tls-fixture-") as td:
            root=Path(td); tls=root/"tls";tls.mkdir(mode=0o700)
            openssl("req","-x509","-newkey","rsa:2048","-nodes","-days","3","-subj","/CN=Synthetic Root","-keyout",root/"ca.key","-out",root/"ca.crt")
            old,new=leaf(root,1),leaf(root,2)
            install(tls,old)
            config=root/"gateway.yaml"
            config.write_text("""extensions:
  bearertokenauth:
    token: synthetic-token
receivers:
  otlp:
    protocols:
      http:
        endpoint: 0.0.0.0:4318
        auth:
          authenticator: bearertokenauth
        tls:
          cert_file: /run/observability/home.crt
          key_file: /run/observability/home.key
exporters:
  debug: {}
service:
  extensions: [bearertokenauth]
  pipelines:
    metrics:
      receivers: [otlp]
      exporters: [debug]
""")
            docker("run","-d","--pull","never","--network",name,"--name",name,"--user","1000:1000",
                   "--mount",f"type=bind,src={config},dst=/etc/otelcol/config.yaml,readonly",
                   "--mount",f"type=bind,src={tls},dst=/run/observability,readonly",image,"--config=/etc/otelcol/config.yaml")
            started=True
            def ip():return json.loads(docker("inspect",name))[0]["NetworkSettings"]["Networks"][name]["IPAddress"]
            before=probe(ip(),root/"ca.crt")
            install(tls,new)
            # Current production does not configure reload_interval.
            assert probe(ip(),root/"ca.crt")==before
            docker("restart","--time","10",name)
            after=probe(ip(),root/"ca.crt")
            assert after!=before
            expected=subprocess.check_output(["openssl","x509","-in",str(new[0]),"-outform","DER"])
            assert after==expected
            install(tls,old);docker("restart","--time","10",name)
            assert probe(ip(),root/"ca.crt")==before
            print("Exact collector image: old/new/rollback leaf identity, same CA and auth 401/200 verified, no native reload enabled.")
    finally:
        if started:subprocess.run(["docker","rm","-f",name],capture_output=True)
        subprocess.run(["docker","network","rm",name],capture_output=True)

if __name__=="__main__":
    main(sys.argv[1])
