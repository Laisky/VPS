import ctypes,os,pathlib,socket,subprocess,tempfile,time,json
def run(*a):return subprocess.check_output(a,stderr=subprocess.PIPE)
def ip(*a):return run("/usr/sbin/ip",*a)
libc=ctypes.CDLL("libc.so.6",use_errno=True)
def spawn(peer,parent_iface,addresses,tests):
    ip("link","add",parent_iface,"type","veth","peer","name",peer)
    r,w=os.pipe(); rr,ww=os.pipe()
    pid=os.fork()
    if pid==0:
        os.close(w);os.close(rr)
        if libc.unshare(0x40000000)!=0:os._exit(2)
        os.read(r,1)
        ip("link","set","lo","up");ip("link","set",peer,"up")
        for address in addresses:ip("addr","add",address+"/32","dev",peer)
        ip("route","add","100.69.166.78/32","dev",peer)
        result=[]
        for source,port in tests:
            s=socket.socket();s.settimeout(1.5);s.bind((source,0))
            try:s.connect(("100.69.166.78",port));result.append(True)
            except OSError:result.append(False)
            finally:s.close()
        os.write(ww,json.dumps(result).encode());os.close(ww);os._exit(0)
    os.close(r);os.close(ww)
    # Child unshares before waiting; retry moving peer until its namespace differs.
    for _ in range(30):
        if os.readlink(f"/proc/{pid}/ns/net")!=os.readlink("/proc/self/ns/net"):break
        time.sleep(0.05)
    else:raise RuntimeError("child network namespace did not initialize")
    ip("link","set",peer,"netns",str(pid));ip("link","set",parent_iface,"up")
    for a in addresses:
        try:ip("route","add",a+"/32","dev",parent_iface)
        except subprocess.CalledProcessError:pass
    return pid,w,rr
def serve(port):
    s=socket.socket();s.bind(("100.69.166.78",port));s.listen(8);s.settimeout(.5)
    return s
def main(rules):
    ip("link","set","lo","up");ip("addr","add","100.69.166.78/32","dev","lo")
    run("/usr/sbin/nft","-f",rules);run("/usr/sbin/nft","-f",rules)
    sockets=[serve(14328),serve(14318)]
    b1=spawn("b1peer","tailscale0",["100.122.41.16","100.122.41.17"],
             [("100.122.41.16",14328),("100.122.41.17",14328),("100.122.41.17",14318)])
    os.write(b1[1],b"1");os.close(b1[1]);good=json.loads(os.read(b1[2],1024));os.waitpid(b1[0],0)
    # Remove first namespace routes/interface before adding spoofed expected source on LAN.
    subprocess.run(["/usr/sbin/ip","link","del","tailscale0"],capture_output=True)
    lan=spawn("lanpeer","lan0",["100.122.41.16"],[("100.122.41.16",14328),("100.122.41.16",14318)])
    os.write(lan[1],b"1");os.close(lan[1]);bad=json.loads(os.read(lan[2],1024));os.waitpid(lan[0],0)
    assert good==[True,False,True],good
    assert bad==[False,True],bad
    rules_json=json.loads(run("/usr/sbin/nft","-j","list","table","inet","vps_otlp_private"))
    counters=[expr["counter"]["packets"] for obj in rules_json["nftables"] if "rule" in obj for expr in obj["rule"]["expr"] if "counter" in expr]
    assert len(counters)==2 and all(n>0 for n in counters),counters
    for s in sockets:s.close()
    print("Isolated actual packets: B1 Tailnet accepted; wrong Tailnet source and spoofed B1 on LAN denied; legacy port14318 unchanged; both drop counters incremented.")
if __name__=="__main__":
    import sys
    main(sys.argv[1])
