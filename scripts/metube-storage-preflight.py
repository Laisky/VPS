#!/usr/bin/env python3
"""Read-only activation gate for the immutable app and dynamic project quota pool."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

GIB = 1024**3
ROOT = Path(__file__).resolve().parents[1]
POOL = Path("/var/lib/metube-quota-pool")
BACKING = Path("/var/lib/metube-quota-volumes/pool.ext4")
HELPER = Path("/usr/local/lib/metube/quota_allocator.py")
SOCKET = Path("/run/metube-quota/allocator.sock")


def validate_release(path: Path):
    lines = [line.strip() for line in path.read_text().splitlines()
             if line.strip() and not line.strip().startswith("#")]
    if len(lines) != 2:
        raise ValueError("Require exactly the immutable release and verified quota helper SHA256")
    entries = dict(line.split("=", 1) for line in lines)
    if set(entries) != {"METUBE_TENANT_IMAGE", "METUBE_QUOTA_HELPER_SHA256"}:
        raise ValueError("Unexpected release environment key")
    if not re.fullmatch(r"ghcr[.]io/laisky/metube:[a-zA-Z0-9._-]+@sha256:[0-9a-f]{64}", entries["METUBE_TENANT_IMAGE"]):
        raise ValueError("Require qualified immutable Laisky MeTube image")
    if not re.fullmatch(r"[0-9a-f]{64}", entries["METUBE_QUOTA_HELPER_SHA256"]):
        raise ValueError("Require exact reviewed quota helper digest")
    return entries


def verify_pool(root, backing):
    if root.is_symlink() or not root.is_mount() or root == Path("/") or root.stat().st_uid != 0 or root.stat().st_mode & 0o022:
        raise ValueError("Require dedicated root-owned non-worker-writable mounted quota pool")
    if backing.is_symlink() or not backing.is_file():
        raise ValueError("Require dedicated regular backing file")
    info = backing.stat()
    if info.st_uid != 0 or info.st_mode & 0o022 or info.st_blocks * 512 < info.st_size:
        raise ValueError("Backing file must be root-owned and fully preallocated")
    source, fstype, raw_options = subprocess.check_output(
        ["findmnt", "-n", "-o", "SOURCE,FSTYPE,OPTIONS", "--mountpoint", str(root)],
        text=True, timeout=10).strip().split()
    options = set(raw_options.split(","))
    if fstype != "ext4" or not {"prjquota", "nodev", "nosuid", "noexec"}.issubset(options) or "discard" in options:
        raise ValueError("Dedicated ext4 pool requires project quotas and restricted mount options")
    if source not in subprocess.check_output(
            ["losetup", "-j", str(backing), "--noheadings", "--output", "NAME"],
            text=True, timeout=10).split():
        raise ValueError("Pool is not mounted from exact configured backing file")
    fs = os.statvfs(backing.parent)
    total = fs.f_blocks * fs.f_frsize
    free = fs.f_bavail * fs.f_frsize
    floor = max(20*GIB, total//5)
    if free < floor:
        raise ValueError("Host disk free-space floor breached")
    return free, floor


def verify_helper(helper, socket, digest):
    info = helper.stat()
    if helper.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("Require root-owned trusted helper file")
    if hashlib.sha256(helper.read_bytes()).hexdigest() != digest:
        raise ValueError("Quota helper does not match qualified source/image digest")
    info = socket.stat()
    if socket.is_symlink() or not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or info.st_gid != 1000 or stat.S_IMODE(info.st_mode) != 0o660:
        raise ValueError("Require running root-owned allocator socket with service-group-only access")
    subprocess.run(["systemctl", "is-active", "--quiet", "metube-quota.service"], check=True, timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-env", type=Path, required=True)
    args = parser.parse_args()
    entries = validate_release(args.release_env)
    pins = [ROOT / "configs/home/metube" / filename for filename in
            ("sso-ordinary-public.pem", "sso-scoped-public.pem")]
    if any(p.is_symlink() or not p.is_file() or not p.read_text().startswith("-----BEGIN PUBLIC KEY-----")
           for p in pins) or pins[0].read_bytes() == pins[1].read_bytes():
        raise ValueError("Require two distinct, locally verified issuer public keys")
    free, floor = verify_pool(POOL, BACKING)
    verify_helper(HELPER, SOCKET, entries["METUBE_QUOTA_HELPER_SHA256"])
    print(f"PASS immutable release, dedicated dynamic project-quota pool (free={free}, floor={floor}), distinct pins and exact running allocator")
    print("External release provenance, issuer pin values and actual service-UID quota/native acceptance remain separate gates.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"MeTube preflight refused: {exc}", file=sys.stderr)
        sys.exit(1)
