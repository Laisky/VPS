#!/usr/bin/env python3
"""Start only preserved observation containers after external ACL boot checks."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import re

D=['/usr/bin/docker','--host','unix:///var/run/docker.sock']
PROJECT='observability-qualification'
EXPECTED={
 'b1': {'edge':(134217728,250000000,'/home/laisky/observability-state/edge','/state')},
 'home2': {'gateway':(805306368,500000000,'/home/laisky/observability-state/home/collector','/var/lib/otelcol'),
           'grafana':(201326592,250000000,'/home/laisky/observability-state/home/grafana','/var/lib/grafana'),
           'victoria-metrics':(268435456,500000000,'/home/laisky/observability-state/home/metrics','/storage'),
           'victoria-logs':(268435456,500000000,'/home/laisky/observability-state/home/logs','/storage'),
           'victoria-traces':(268435456,500000000,'/home/laisky/observability-state/home/traces','/storage')},
}
# Source/image identity is additionally bound by the host-local immutable input.
IMAGES={'edge':'sha256:b17b86881054c45e483a5ba0de95bf57114a612ca7207ba9a6f38cc96d4b8137'}
FMT='{"id":{{json .Id}},"image":{{json .Image}},"running":{{json .State.Running}},"oom":{{json .State.OOMKilled}},"dead":{{json .State.Dead}},"memory":{{json .HostConfig.Memory}},"swap":{{json .HostConfig.MemorySwap}},"cpu":{{json .HostConfig.NanoCpus}},"restart":{{json .HostConfig.RestartPolicy}},"mounts":{{json .Mounts}},"ports":{{json .HostConfig.PortBindings}},"user":{{json .Config.User}},"project":{{json (index .Config.Labels "com.docker.compose.project")}},"service":{{json (index .Config.Labels "com.docker.compose.service")}}}'


def run(args):
    """Suppress all raw Docker errors; no compose/pull/tag/remove paths exist."""
    p=subprocess.run(D+args,capture_output=True,text=True,timeout=60)
    if p.returncode:
        raise ValueError('Scoped observation command failed')
    return p.stdout


def expected_ports(host, name):
    """Bind only approved exact host IPs and fixed receiver/management ports."""
    if host=='b1':
        return {('4318/tcp','100.122.41.16','14319'),('8080/tcp','127.0.0.1','18088')}
    ports={'gateway':((4318,14318),(8888,18888)),'grafana':((3000,23000),),
           'victoria-metrics':((8428,18428),),'victoria-logs':((9428,19428),),'victoria-traces':((10428,20428),)}
    return {(str(internal)+'/tcp',ip,str(external)) for internal,external in ports[name]
            for ip in ('127.0.0.1','100.69.166.78')}


def validate(item, host, name, image):
    """Refuse wrong resource/state mounts, images, bindings and restart policies."""
    memory,cpu,source,target=EXPECTED[host][name]
    ports={(p,x['HostIp'],x['HostPort']) for p,xs in item['ports'].items() for x in xs or []}
    state=[m for m in item['mounts'] if m['Destination']==target]
    if (item['project']!=PROJECT or item['service']!=name or item['image']!=image
        or item['user']!='1000:1000' or item['oom'] or item['dead'] or item['memory']!=memory or item['swap']!=memory
        or item['cpu']!=cpu or ports!=expected_ports(host,name)
        or item['restart']!={'Name':'on-failure','MaximumRetryCount':5}
        or len(state)!=1 or state[0]['Type']!='bind' or state[0]['Source']!=source or not state[0]['RW']):
        raise ValueError('Observation start invariant failed')
    if name in ('edge','gateway') and not any(m['Type']=='bind' and m['Source']=='/opt/configs/observability/secrets' and m['Destination']=='/run/observability' and m['RW'] is False for m in item['mounts']):
        raise ValueError('Observation TLS mount invariant failed')
    return item


def operate(host, check=False):
    """Preflight every selected container before starting any stopped member."""
    if os.getuid()!=1000 or host not in EXPECTED:
        raise ValueError('Wrong observation start identity/host')
    if Path('/opt/configs/observability/local/boot.disabled').exists():
        raise ValueError('Observation boot start explicitly held')
    images=dict(IMAGES)
    if host=='home2':
        file=Path('/opt/configs/observability/local/production.images.json')
        fd=os.open(file,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd) as stream:
            st=os.fstat(stream.fileno())
            if st.st_uid!=1000 or st.st_mode&0o077 or st.st_size>16384:
                raise ValueError('Private image metadata invalid')
            images=json.load(stream)
        if set(images)!=set(EXPECTED[host]) or any(not isinstance(v,str) or re.fullmatch(r'sha256:[0-9a-f]{64}',v) is None for v in images.values()):
            raise ValueError('Immutable image metadata invalid')
    items=[]
    for name in EXPECTED[host]:
        ids=run(['ps','-aq','--filter','label=com.docker.compose.project='+PROJECT,
                 '--filter','label=com.docker.compose.service='+name]).split()
        if len(ids)!=1:
            raise ValueError('Observation member absent/ambiguous')
        items.append((name,validate(json.loads(run(['inspect','--format',FMT,ids[0]])),host,name,images[name])))
    if not check:
        missing=sum(EXPECTED[host][name][0] for name,item in items if not item['running'])
        if missing:
            memory={s.split(':')[0]:int(s.split()[1]) for s in Path('/proc/meminfo').read_text().splitlines()}
            reserve=(512 if host=='b1' else 1024)*1024**2
            if memory['MemAvailable']*1024<missing+reserve:
                raise ValueError('Observation startup headroom insufficient')
            for name,limit in (('memory',0.5),('io',1.0)):
                full=next(s for s in Path('/proc/pressure',name).read_text().splitlines() if s.startswith('full '))
                if float(full.split()[1].split('=')[1])>limit:
                    raise ValueError('Observation startup pressure elevated')
        address='100.122.41.16' if host=='b1' else '100.69.166.78'
        # An assigned Tailnet address is required before binding/start; no sleep
        # or unrelated daemon restart is hidden in this helper.
        addresses=json.loads(subprocess.run(['/usr/sbin/ip','-j','address','show','dev','tailscale0'],capture_output=True,text=True,check=True).stdout)
        if not any(a.get('local')==address for d in addresses for a in d.get('addr_info',[])):
            raise ValueError('Approved Tailnet address absent')
        for name,item in items:
            if not item['running']:
                run(['start',item['id']])
                current=validate(json.loads(run(['inspect','--format',FMT,item['id']])),host,name,images[name])
                if not current['running']:
                    raise ValueError('Observation failed to start')
    return {'passed':True,'host':host,'check_only':check,'members':len(items),
            'started':0 if check else sum(not x['running'] for _,x in items)}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args()
    try:
        print(json.dumps(operate(socket.gethostname().split('.')[0],a.check)));return 0
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):
        print('STOP: observation boot check failed; diagnostics suppressed');return 2


if __name__=='__main__':
    raise SystemExit(main())
