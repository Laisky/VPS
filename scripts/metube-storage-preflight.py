#!/usr/bin/env python3
"""Read-only activation gate: immutable image, verified public pins and mounted quotas."""
import argparse
import os
from pathlib import Path
import re
import sys

MIB = 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]


def verify_mount(path: Path, cap: int) -> int:
    if path.is_symlink() or not path.is_mount():
        raise ValueError(f"Required dedicated filesystem unavailable: {path}")
    stat = os.statvfs(path)
    if not 0 < stat.f_blocks * stat.f_frsize <= cap:
        raise ValueError(f"Filesystem capacity exceeds contract: {path}")
    if (path.stat().st_uid, path.stat().st_gid) != (1000, 1000):
        raise ValueError(f"Unexpected mount owner: {path}")
    return path.stat().st_dev


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-env", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("/var/lib/metube-tenants"))
    args = parser.parse_args()
    entries = [line.strip() for line in args.release_env.read_text().splitlines()
               if line.strip() and not line.strip().startswith("#")]
    if len(entries) != 1 or not re.fullmatch(
            r"METUBE_TENANT_IMAGE=ghcr[.]io/laisky/metube:[a-zA-Z0-9._-]+@sha256:[0-9a-f]{64}", entries[0]):
        raise ValueError("Require exactly one immutable, qualified Laisky MeTube image")
    pins = [ROOT / "configs/home/metube" / filename for filename in
            ("sso-ordinary-public.pem", "sso-scoped-public.pem")]
    if any(p.is_symlink() or not p.is_file() or not p.read_text().startswith("-----BEGIN PUBLIC KEY-----")
           for p in pins) or pins[0].read_bytes() == pins[1].read_bytes():
        raise ValueError("Require two distinct, locally verified issuer public keys")
    devices = [verify_mount(args.root, 520 * MIB)]
    devices += [verify_mount(args.root / "slots" / str(i), 256 * MIB) for i in range(16)]
    if len(set(devices)) != 17:
        raise ValueError("Metadata and all account slots must be distinct devices")
    print("MeTube source preflight: immutable reference, distinct public pins, 17 mounted filesystems")
    print("External release provenance, backing-file allocation, issuer pin values and host disk floor require separate operator verification.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f"MeTube preflight refused: {exc}", file=sys.stderr)
        sys.exit(1)
