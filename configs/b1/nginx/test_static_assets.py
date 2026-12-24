#!/usr/bin/env python3
"""Offline static web tree copy and Nginx visibility test.

Optional --source points to an explicitly authorized readonly source tree;
the only copy is temporary and all body comparisons stay on the host.
Default is a fully synthetic fixture. No published ports or upstreams.
"""
import argparse
import http.client
import json
import pathlib
import stat
import subprocess
import tempfile
import time
import urllib.parse
import uuid


def run(*args):
    return subprocess.check_output(args, stderr=subprocess.PIPE)


def request(ip, path):
    for _ in range(8):
        try:
            conn = http.client.HTTPConnection(ip, 80, timeout=5)
            try:
                conn.request("GET", path)
                r = conn.getresponse()
                return r.status, r.read()
            finally:
                conn.close()
        except OSError:
            time.sleep(0.5)
    raise AssertionError("isolated fixture did not start")


def main(image, readonly_source):
    name = "vps-b1-assets-" + uuid.uuid4().hex[:10]
    run("docker", "network", "create", "--internal", name)
    containers = []
    try:
        with tempfile.TemporaryDirectory(prefix="vps-b1-assets-") as tmp:
            root = pathlib.Path(tmp)
            source = readonly_source or root / "original"
            if readonly_source is None:
                (source / "gptchat").mkdir(parents=True)
                (source / "app_index").mkdir()
                (source / "gptchat/direct.js").write_bytes(b"synthetic bundle \x00\xff")
                (source / "gptchat/metadata.json").write_text('{"fixture":true}')
                (source / "app_index/fixture.txt").write_text("synthetic static asset")
                (source / "app_index/empty.txt").touch()
            assert source.is_dir()
            copy = root / "durable"
            copy.mkdir()
            run("rsync", "-aHAX", "--numeric-ids", str(source)+"/", str(copy)+"/")
            assert run("rsync", "-aHAXnci", "--numeric-ids", "--delete",
                       str(source)+"/", str(copy)+"/") == b""
            files = [f for f in source.rglob("*") if f.is_file()]
            assert files and not any(f.is_symlink() for f in source.rglob("*"))
            for f in files:
                dest = copy / f.relative_to(source)
                a, b = f.stat(), dest.stat()
                assert (a.st_uid, a.st_gid, stat.S_IMODE(a.st_mode), a.st_mtime_ns) == (
                    b.st_uid, b.st_gid, stat.S_IMODE(b.st_mode), b.st_mtime_ns)
                assert f.read_bytes() == dest.read_bytes()
            # Original app route alias unchanged. The additional fixture-only
            # location makes the otherwise legacy assets individually observable.
            conf = root / "fixture.conf"
            conf.write_text("""server {
                 listen 80;
                 location ^~ /web/ {
                     autoindex on;
                     alias /opt/configs/nginx/www/app_index/html/;
                 }
                 location ^~ /__fixture/assets/ {
                     alias /opt/configs/nginx/www/;
                 }
             }""")
            baseline = None
            for index, tree in enumerate((source, copy)):
                container = name + "-" + str(index)
                run("docker", "run", "-d", "--pull", "never", "--network", name, "--name", container,
                    "--mount", f"type=bind,src={conf},dst=/etc/nginx/conf.d/default.conf,readonly",
                    "--mount", f"type=bind,src={tree},dst=/opt/configs/nginx/www,readonly", image)
                containers.append(container)
                ip = json.loads(run("docker", "inspect", container))[0]["NetworkSettings"]["Networks"][name]["IPAddress"]
                for f in files:
                    path = "/__fixture/assets/" + urllib.parse.quote(f.relative_to(source).as_posix())
                    assert request(ip, path) == (200, f.read_bytes()), "static body mismatch"
                observed = [request(ip, "/web/")[0], request(ip, "/web/fixture-missing")[0]]
                if baseline is None:
                    baseline = observed
                else:
                    assert observed == baseline
                if not (source / "app_index/html").exists():
                    assert observed == [404, 404]
            print(f"Exact copy and isolated Nginx visibility: {len(files)} files, {sum(f.stat().st_size for f in files)} bytes; original /web/ status parity {baseline}.")
    finally:
        for container in reversed(containers):
            subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        subprocess.run(["docker", "network", "rm", name], capture_output=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("--source", type=pathlib.Path)
    args = parser.parse_args()
    main(args.image, args.source)
