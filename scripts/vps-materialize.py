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


def _relative_path(value):
    if not isinstance(value, str) or not all(
            re.fullmatch(r"[A-Za-z0-9._-]+", part) and part not in (".", "..")
            for part in value.split("/")):
        raise MaterializeError("invalid credential file path")
    return value.split("/")


def _reference(value):
    if (not isinstance(value, str)
            or not re.fullmatch(r"op://configs/[^/\r\n]+/.+", value)
            or "\n" in value or "\r" in value):
        raise MaterializeError("invalid configs vault reference")
    return value


def _validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {"files"}:
        raise MaterializeError("invalid file manifest")
    files = manifest["files"]
    if not isinstance(files, list) or not files:
        raise MaterializeError("empty file manifest")
    seen = set()
    for row in files:
        if not isinstance(row, dict) or set(row) not in (
                {"path", "reference", "mode"}, {"path", "json_source", "mode"}):
            raise MaterializeError("invalid file entry")
        rel, mode = row["path"], row["mode"]
        parts = _relative_path(rel)
        if rel in seen:
            raise MaterializeError("duplicate credential file path")
        if mode not in ("0600", "0644"):
            raise MaterializeError("invalid credential file mode")
        if "reference" in row:
            source = ("reference", _reference(row["reference"]))
        else:
            path = row["json_source"]
            _relative_path(path)
            if not path.endswith(".json") or mode != "0600":
                raise MaterializeError("JSON credential source requires private mode 0600")
            source = ("json", path)
        seen.add(rel)
        yield parts, source, int(mode, 8)


def _secret_bytes(read_secret, reference):
    value = read_secret(_reference(reference))
    if not isinstance(value, bytes) or not value or len(value) > MAX_FILE_BYTES:
        raise MaterializeError("vault file value missing or invalid size")
    return value


def render_json_source(source_root, relative, read_secret):
    """Resolve only complete JSON string leaves, using JSON encoding, never raw interpolation."""
    if source_root is None:
        raise MaterializeError("JSON credential source root is required")
    root = source_root.resolve()
    path = root.joinpath(*_relative_path(relative))
    if path.resolve(strict=True) != path:
        raise MaterializeError("JSON credential source must not be a symlink")
    with os.fdopen(os.open(path, FILE_FLAGS), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise MaterializeError("JSON credential source must be a regular file")
        raw = stream.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise MaterializeError("JSON credential source exceeds size limit")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result or "op://" in key:
                raise MaterializeError("invalid or duplicate JSON credential key")
            result[key] = value
        return result

    resolved = 0
    resolved_bytes = 0

    def resolve(value):
        nonlocal resolved, resolved_bytes
        if isinstance(value, dict):
            return {key: resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, str) and "op://" in value:
            resolved += 1
            secret = _secret_bytes(read_secret, value)
            resolved_bytes += len(secret)
            if resolved_bytes > MAX_FILE_BYTES:
                raise MaterializeError("JSON credential values exceed size limit")
            return secret.decode("utf-8")
        return value

    try:
        document = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(document, dict):
            raise MaterializeError("JSON credential source must be an object")
        result = (json.dumps(resolve(document), ensure_ascii=False, indent=2,
                             allow_nan=False) + "\n").encode("utf-8")
    except (ValueError, UnicodeError, RecursionError):
        raise MaterializeError("invalid JSON credential source or UTF-8 value") from None
    if not resolved:
        raise MaterializeError("JSON credential source has no vault references")
    if len(result) > MAX_FILE_BYTES:
        raise MaterializeError("rendered JSON credential file exceeds size limit")
    return result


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


def materialize(manifest, root, read_secret, source_root=None):
    entries = list(_validate_manifest(manifest))
    # Validate every source before creating any destination.
    values = []
    for parts, (kind, source), mode in entries:
        value = (_secret_bytes(read_secret, source) if kind == "reference"
                 else render_json_source(source_root, source, read_secret))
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
        count = materialize(json.loads(path.read_text()), ROOT, read_vault, path.parents[1])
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
