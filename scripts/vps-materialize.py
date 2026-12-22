#!/usr/bin/env python3
"""Explicitly prepare durable host files for native consumers that cannot use env."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid

ROOT = Path("/var/lib/vps/credentials")
MAX_FILE_BYTES = 1024 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class MaterializeError(Exception):
    """A credential file cannot be prepared safely."""


def _open_dir(parent, name):
    try:
        return os.open(name, DIR_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        return os.open(name, DIR_FLAGS, dir_fd=parent)


def _private_dir(fd):
    st = os.fstat(fd)
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise MaterializeError("credential directory must be owner-owned mode 0700")


def _root_fd(root):
    if not root.is_absolute() or ".." in root.parts:
        raise MaterializeError("credential root must be absolute")
    fd = os.open("/", DIR_FLAGS)
    try:
        for part in root.parts[1:]:
            child = _open_dir(fd, part)
            os.close(fd)
            fd = child
        _private_dir(fd)
        return fd
    except Exception:
        os.close(fd)
        raise


def _validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {"files"}:
        raise MaterializeError("invalid file manifest")
    files = manifest["files"]
    if not isinstance(files, list) or not files:
        raise MaterializeError("empty file manifest")
    seen = set()
    for row in files:
        if not isinstance(row, dict) or set(row) != {"path", "reference", "mode"}:
            raise MaterializeError("invalid file entry")
        rel, ref, mode = row["path"], row["reference"], row["mode"]
        if not isinstance(rel, str) or not all(re.fullmatch(r"[A-Za-z0-9._-]+", part)
                and part not in (".", "..") for part in rel.split("/")) or rel in seen:
            raise MaterializeError("invalid or duplicate credential file path")
        if not isinstance(ref, str) or not re.fullmatch(r"op://configs/[^/\r\n]+/.+", ref) or "\n" in ref or "\r" in ref:
            raise MaterializeError("invalid configs vault reference")
        if mode not in ("0600", "0644"):
            raise MaterializeError("invalid credential file mode")
        seen.add(rel)
        yield rel.split("/"), ref, int(mode, 8)


def _existing(parent, name, value, mode):
    try:
        fd = os.open(name, FILE_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "rb") as file:
        st = os.fstat(file.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 \
                or stat.S_IMODE(st.st_mode) != mode:
            raise MaterializeError("existing credential file permissions or type differ")
        if file.read(MAX_FILE_BYTES + 1) != value:
            raise MaterializeError("existing credential file differs; explicit rotation required")
        return True


def _install(parent, name, value, mode):
    if _existing(parent, name, value, mode):
        return False
    tmp = ".prepare-" + uuid.uuid4().hex
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), mode)
            file.write(value)
            file.flush()
            os.fsync(file.fileno())
        try:
            # Link fully written inode atomically without overwriting a competing file.
            os.link(tmp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
        except FileExistsError:
            _existing(parent, name, value, mode)
            return False
        os.fsync(parent)
        return True
    finally:
        os.unlink(tmp, dir_fd=parent)
        os.fsync(parent)


def materialize(manifest, root, read_secret):
    entries = list(_validate_manifest(manifest))
    # Validate every source before creating any destination.
    values = []
    for parts, ref, mode in entries:
        value = read_secret(ref)
        if not isinstance(value, bytes) or not value or len(value) > MAX_FILE_BYTES:
            raise MaterializeError("vault file value missing or invalid size")
        values.append((parts, value, mode))
    rootfd = _root_fd(root)
    count = 0
    try:
        for parts, value, mode in values:
            fd = os.dup(rootfd)
            try:
                for part in parts[:-1]:
                    child = _open_dir(fd, part)
                    os.close(fd)
                    fd = child
                    _private_dir(fd)
                if _install(fd, parts[-1], value, mode):
                    count += 1
            finally:
                os.close(fd)
    finally:
        os.close(rootfd)
    return count


def read_vault(reference):
    wrapper = Path.home() / ".local/bin/op"
    op = str(wrapper) if os.access(wrapper, os.X_OK) else "op"
    result = subprocess.run([op, "read", "--no-newline", reference], capture_output=True, timeout=60)
    if result.returncode:
        raise MaterializeError("unable to resolve vault file reference")
    return result.stdout


def main(args):
    if len(args) != 1 or not re.fullmatch(r"[a-z0-9-]+", args[0]):
        print("Usage: scripts/vps-materialize.py <host>", file=sys.stderr)
        return 2
    path = Path(__file__).resolve().parents[1] / "compose-files" / (args[0] + ".json")
    try:
        count = materialize(json.loads(path.read_text()), ROOT, read_vault)
    except MaterializeError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Credential preparation failed; check host directory and manifest.", file=sys.stderr)
        return 2
    print(f"Prepared {count} new credential files; existing exact files retained.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
