#!/usr/bin/env python3
"""Pass vault-resolved inputs to Compose without accepting unresolved references."""
import json
from pathlib import Path
import os
import posixpath
import re
import sys
from urllib.parse import quote

INPUT = "VPS_OP_"
RESOLVED = "VPS_RESOLVED_"


def load_settings_template(env, prefix, relative_path):
    """Compose explicit typed configuration from JSON and whole-leaf secret refs.

    No interpolation of secret strings inside JSON. The JSON decoder and encoder
    handle quoting, dollar signs, newlines, and structured values.
    """
    source = Path(__file__).resolve().parents[1] / relative_path

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def resolve(value):
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, dict):
            if "$ref" not in value:
                return {key: resolve(item) for key, item in value.items()}
            ref = value.get("$ref")
            if (len(value) != 1 or not isinstance(ref, str)
                    or not re.fullmatch(r"(?:SECRET|META)_[A-Z0-9_]+", ref)):
                raise ValueError("invalid Ramjet credential reference")
            return env[prefix + ref]
        if isinstance(value, str) and value.startswith("op://"):
            raise ValueError("unresolved Ramjet credential reference")
        return value

    document = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(document, dict) or not document or "$ref" in document:
        raise ValueError("invalid Ramjet configuration")
    return resolve(document)


def append_accounting_backup(document, env):
    """B1-only typed addition; Home retains its exact common backup settings."""
    prefix = RESOLVED + "RAMJET_GO_ACCOUNTING_BACKUP_"
    if not any(key.startswith(prefix) for key in env):
        return
    backup = load_settings_template(env, prefix, "configs/b1/accounting/backup.json")
    if (backup["user"] != "accounting_backup" or not backup["password"]
            or len(backup["backup_encryption_password"]) < 32
            or backup["password"] == backup["backup_encryption_password"]):
        raise ValueError("invalid Accounting backup configuration")
    postgres = document["tasks"]["postgres"]
    for existing in postgres["dbs"] + postgres["encrypted_dbs"]:
        if (existing["database"] == backup["database"]
                or posixpath.normpath(existing["backup_file_prefix"].lstrip("/"))
                == posixpath.normpath(backup["backup_file_prefix"].lstrip("/"))):
            raise ValueError("duplicate Accounting backup destination")
    postgres["encrypted_dbs"].append(backup)


def compose_ramjet_json(env):
    prefix = RESOLVED + "RAMJET_GO_"
    if not any(key.startswith(prefix) for key in env):
        return
    document = load_settings_template(env, prefix, "configs/common/go-ramjet/settings.json")
    append_accounting_backup(document, env)
    outputs = {}
    for key, value in document.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", key):
            raise ValueError("invalid Ramjet configuration key")
        outputs[key] = json.dumps(value, ensure_ascii=False,
                                  allow_nan=False, separators=(",", ":"))
    for key, value in outputs.items():
        env[prefix + "VALUE_RAMJET__" + key.upper()] = value


def compose_python_ramjet_json(env):
    prefix = RESOLVED + "RAMJET_PYTHON_"
    if not any(key.startswith(prefix) for key in env):
        return
    if prefix + "SETTINGS_JSON" in env:
        raise ValueError("unexpected opaque Python Ramjet settings")
    document = load_settings_template(env, prefix, "configs/home/ramjet-python/settings.json")
    if any(not re.fullmatch(r"[A-Z][A-Za-z0-9_]*", key) for key in document):
        raise ValueError("invalid Python Ramjet configuration key")
    env[prefix + "SETTINGS_JSON"] = json.dumps(document, ensure_ascii=False,
                                               allow_nan=False, separators=(",", ":"))


def compose_home_ramjet_telemetry(env):
    """Choose a fixed receiver config and enforce a dedicated optional bearer."""
    prefix = RESOLVED + "HOME_RAMJET_TELEMETRY_"
    enabled = env.get("VPS_HOME_RAMJET_TELEMETRY_ENABLED")
    token = env.pop(prefix + "TOKEN", "")
    if enabled is None:
        return
    if enabled == "false":
        env[prefix + "TOKEN"] = ""
        env[prefix + "ENABLED"] = "false"
        env[prefix + "CONFIG"] = "/etc/otelcol/ramjet-python-disabled.yml"
        return
    if (enabled != "true" or not 16 <= len(token) <= 4096
            or any(not 33 <= ord(ch) <= 126 for ch in token)
            or not env.get(RESOLVED + "HOME_TOKEN")
            or token == env[RESOLVED + "HOME_TOKEN"]):
        raise ValueError("dedicated Home Python telemetry token unavailable")
    env[prefix + "TOKEN"] = token
    env[prefix + "ENABLED"] = "true"
    env[prefix + "CONFIG"] = "/etc/otelcol/ramjet-python-receiver.yml"


def render_glider_configs(env):
    """Render only explicit individual native directive values; no shell evaluation."""
    root = Path(__file__).resolve().parents[1]
    token = re.compile(r"[{][{]([A-Z][A-Z0-9_]*)[}][}]")
    for host, names in (("b1", ("glider-isp", "glider-sg", "glider-warp")),
                        ("home", ("glider-gfw",))):
        for name in names:
            prefix = RESOLVED + "GLIDER_" + host.upper() + "_" + name.upper().replace("-", "_") + "_"
            if not any(key.startswith(prefix) for key in env):
                continue
            if prefix + "CONFIG" in env:
                raise ValueError("opaque Glider config")
            template = (root / "configs" / host / "glider" / (name + ".conf")).read_text(encoding="utf-8")
            remaining = token.sub("", template)
            if "{{" in remaining or "}}" in remaining or "op://" in template:
                raise ValueError("invalid Glider reference")

            def resolve(match):
                value = env[prefix + match.group(1)]
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                    raise ValueError("invalid Glider directive value")
                return value

            env[prefix + "CONFIG"] = token.sub(resolve, template)


def compose_accounting_database_url(env):
    """Build one dedicated PostgreSQL URL with encoded component values."""
    prefix = RESOLVED + "ACCOUNTING_DB_"
    required = ("NAME", "USER", "PASSWORD")
    if not any(key.startswith(prefix) for key in env):
        return
    if set(key[len(prefix):] for key in env if key.startswith(prefix)) != set(required):
        raise ValueError("incomplete Accounting database tuple")
    name, user, password = (env.pop(prefix + key) for key in required)
    if name != "accounting" or user != "accounting":
        raise ValueError("Accounting must use its dedicated database role")
    pin = Path(__file__).resolve().parents[1] / "configs/b1/sso/issuer-public-key.pem"
    public_key = pin.read_text(encoding="ascii")
    if not public_key.startswith("-----BEGIN PUBLIC KEY-----\n") or "PRIVATE KEY" in public_key:
        raise ValueError("invalid Accounting issuer public key")
    env[RESOLVED + "ACCOUNTING_SSO_PUBLIC_KEY_PEM"] = public_key
    env[RESOLVED + "ACCOUNTING_DATABASE_URL"] = (
        f"postgres://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@postgre:5432/{quote(name, safe='')}?sslmode=disable"
    )


def register_accounting_sso_client(env):
    """Add the exact Accounting callback without rewriting any existing client's policy."""
    key = RESOLVED + "GRAPHQL__SETTINGS__WEB__SSO__CLIENTS"
    if key not in env:
        return
    source = Path(__file__).resolve().parents[1] / "configs/b1/accounting/sso-client.json"
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("duplicate SSO client or field")
            result[name] = value
        return result
    clients = json.loads(env[key], object_pairs_hook=unique)
    entry = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=unique)
    expected = {
        "redirect_uris": ["https://accounting.laisky.com/api/v1/auth/sso/callback"],
        "legacy_token_redirect": "deny",
    }
    if not isinstance(clients, dict) or entry != expected:
        raise ValueError("invalid registered Accounting SSO mapping")
    if "accounting" in clients and clients["accounting"] != entry:
        raise ValueError("conflicting Accounting SSO mapping")
    clients["accounting"] = entry
    env[key] = json.dumps(clients, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def main(args):
    """Validate op-run inputs and execute the original command with mapped env."""
    if not args:
        print("Usage: op run --env-file=... -- scripts/vault-compose-env.py <command>", file=sys.stderr)
        return 2
    env = dict(os.environ)
    # Never trust stale values from an earlier invocation.
    for key in tuple(env):
        if key.startswith(RESOLVED):
            del env[key]
    if env.get("VPS_HOME_RAMJET_TELEMETRY_ENABLED") != "true":
        # Disabled/non-Home invocations do not even inspect a stale optional input.
        env.pop(INPUT + "HOME_RAMJET_TELEMETRY_TOKEN", None)
    for key in tuple(env):
        if not key.startswith(INPUT):
            continue
        value = env.pop(key)
        suffix = key[len(INPUT):]
        if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", suffix):
            print("Invalid vault input name", file=sys.stderr)
            return 2
        if not value or value.startswith("op://"):
            print(f"Vault input {key} is empty or unresolved; use op run", file=sys.stderr)
            return 2
        env[RESOLVED + suffix] = value
    try:
        compose_ramjet_json(env)
        compose_python_ramjet_json(env)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        # JSON parser errors can include input text or private settings.
        print("Invalid Ramjet configuration or unavailable vault input", file=sys.stderr)
        return 2
    try:
        compose_home_ramjet_telemetry(env)
    except (ValueError, KeyError):
        print("Invalid Home Python telemetry configuration or unavailable dedicated vault input", file=sys.stderr)
        return 2
    try:
        compose_accounting_database_url(env)
        register_accounting_sso_client(env)
    except (OSError, ValueError, KeyError, TypeError):
        print("Invalid Accounting database configuration or unavailable vault input", file=sys.stderr)
        return 2
    try:
        render_glider_configs(env)
    except (OSError, ValueError, KeyError):
        print("Invalid Glider template or unavailable vault input", file=sys.stderr)
        return 2
    os.execvpe(args[0], args, env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
