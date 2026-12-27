#!/usr/bin/env python3
"""Read-only guard for staged B1/FS Nginx directory cutover."""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import subprocess


def inventory(root):
    if not root.is_dir() or root.is_symlink():
        raise ValueError("expected real directory")
    result = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_symlink() or not path.is_file():
            raise ValueError("unexpected directory entry")
        result[rel] = (stat.S_IMODE(path.stat().st_mode),
                       hashlib.sha256(path.read_bytes()).hexdigest())
    if not any(name.endswith(".conf") for name in result):
        raise ValueError("Nginx config missing")
    return result


def selected_container(containers):
    if len(containers) != 1:
        raise ValueError("expected exactly one running Nginx service")
    return containers[0]


def docker(*args):
    result = subprocess.run(["docker", *args], check=True, capture_output=True, timeout=30)
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=("b1", "fs"))
    parser.add_argument("root", type=Path, help="actual absolute clean VPS checkout")
    parser.add_argument("expected_image", help="exact currently running immutable image ID")
    parser.add_argument("phase", choices=("legacy", "canonical"))
    parser.add_argument("--expected-container", help="exact full container ID for pre/post verification")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    legacy = root / "nginx" / args.host
    canonical = root / "configs" / args.host / "nginx"
    if legacy.is_symlink():
        # The cleanup is only safe after both hosts use canonical binds.
        if args.phase != "canonical" or legacy.readlink() != Path(f"../configs/{args.host}/nginx") or legacy.resolve() != canonical:
            raise ValueError("unexpected legacy alias or phase")
        inventory(canonical)
    elif not legacy.exists():
        # Final layout has no compatibility alias. Still require a real
        # canonical configuration tree and the exact live readonly bind below.
        if args.phase != "canonical" or canonical.resolve() != canonical:
            raise ValueError("expected final canonical layout")
        inventory(canonical)
    elif inventory(legacy) != inventory(canonical):
        raise ValueError("legacy and canonical bind trees differ")
    if not args.expected_image.startswith("sha256:") or len(args.expected_image) != 71:
        raise ValueError("expected immutable full image ID")
    ids = docker("ps", "--quiet", "--no-trunc",
                 "--filter", "label=com.docker.compose.project=vps",
                 "--filter", "label=com.docker.compose.service=nginx").decode().splitlines()
    container = selected_container(ids)
    data = json.loads(docker("inspect", container))[0]
    if args.expected_container and container != args.expected_container:
        raise ValueError("container changed")
    if data["Image"] != args.expected_image or not data["State"]["Running"]:
        raise ValueError("image or running state changed")
    if data.get("RestartCount", 0) != 0:
        raise ValueError("Nginx restarted unexpectedly")
    mounts = [m for m in data["Mounts"] if m["Destination"] == "/etc/nginx/conf.d"]
    if len(mounts) != 1:
        raise ValueError("expected unique configuration bind")
    expected = legacy if args.phase == "legacy" else canonical
    bind = mounts[0]
    if bind.get("Type") != "bind" or bind.get("RW") or Path(bind["Source"]) != expected:
        raise ValueError("actual Nginx configuration bind does not match phase")
    docker("exec", container, "nginx", "-t")
    print(f"{args.host}: {args.phase} immutable image, exact content/mode, unique readonly bind and native parser passed")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError, KeyError):
        raise SystemExit("Nginx layout guard failed; no service mutation performed") from None
