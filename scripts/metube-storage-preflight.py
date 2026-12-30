#!/usr/bin/env python3
"""Read-only activation gate for immutable MeTube and one private tenant directory."""
import argparse
import os
from pathlib import Path
import re
import stat
import sys

GIB = 1024**3
ROOT = Path(__file__).resolve().parents[1]
TENANTS = Path("/var/lib/metube-tenants")


def validate_release(path: Path):
    lines = [line.strip() for line in path.read_text().splitlines()
             if line.strip() and not line.strip().startswith("#")]
    if len(lines) != 1 or not re.fullmatch(
            r"METUBE_TENANT_IMAGE=ghcr[.]io/laisky/metube:[a-zA-Z0-9._-]+@sha256:[0-9a-f]{64}", lines[0]):
        raise ValueError("Require only the qualified immutable Laisky MeTube image")
    return lines[0].split("=", 1)[1]


def verify_directory(root, *, uid=1000, gid=1000):
    if root.is_symlink() or not root.is_dir() or root != root.resolve() or root == Path("/"):
        raise ValueError("Require an exact private tenant directory")
    info = root.stat()
    if info.st_uid != uid or info.st_gid != gid or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("Tenant directory must be service UID/GID-owned mode 0700")
    fs = os.statvfs(root)
    total = fs.f_blocks * fs.f_frsize
    free = fs.f_bavail * fs.f_frsize
    floor = max(20*GIB, total//5)
    if free <= floor:
        raise ValueError("Host disk free-space floor breached")
    return free, floor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-env", type=Path, required=True)
    args = parser.parse_args()
    validate_release(args.release_env)
    pins = [ROOT / "configs/home/metube" / filename for filename in
            ("sso-ordinary-public.pem", "sso-scoped-public.pem")]
    if any(p.is_symlink() or not p.is_file() or not p.read_text().startswith("-----BEGIN PUBLIC KEY-----")
           for p in pins) or pins[0].read_bytes() == pins[1].read_bytes():
        raise ValueError("Require two distinct, locally verified issuer public keys")
    free, floor = verify_directory(TENANTS)
    print(f"PASS immutable release, private directory (free={free}, floor={floor}), distinct pins")
    print("External release provenance, issuer pin values and actual app acceptance remain separate gates.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f"MeTube preflight refused: {exc}", file=sys.stderr)
        sys.exit(1)
