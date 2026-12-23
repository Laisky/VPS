#!/usr/bin/env python3
"""Pass vault-resolved inputs to Compose without accepting unresolved references."""
import json
import os
import re
import sys

INPUT = "VPS_OP_"
RESOLVED = "VPS_RESOLVED_"


def compose_ramjet_json(env):
    """Compose explicit typed configuration from JSON and whole-leaf secret refs.

    No interpolation of secret strings inside JSON. The JSON decoder and encoder
    handle quoting, dollar signs, newlines, and structured values.
    """
    prefix = RESOLVED + "RAMJET_GO_"
    templates = [env.pop(prefix + name, None) for name in
                 ("CONFIG_JSON", "B1_CONFIG_JSON")]
    if templates[0] is None:
        if templates[1] is not None:
            raise ValueError("missing common Ramjet configuration")
        return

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
                    or not re.fullmatch(r"SECRET_[A-Z0-9_]+", ref)):
                raise ValueError("invalid Ramjet credential reference")
            return env[prefix + ref]
        if isinstance(value, str) and value.startswith("op://"):
            raise ValueError("unresolved Ramjet credential reference")
        return value

    outputs = {}
    for raw in templates:
        if raw is None:
            continue
        document = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(document, dict) or not document:
            raise ValueError("invalid Ramjet configuration")
        for key, value in document.items():
            if not re.fullmatch(r"RAMJET__[A-Z0-9_]+", key) or key in outputs:
                raise ValueError("invalid or duplicate Ramjet configuration key")
            outputs[key] = json.dumps(resolve(value), ensure_ascii=False,
                                      allow_nan=False, separators=(",", ":"))
    for key, value in outputs.items():
        env[prefix + "VALUE_" + key] = value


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
    except (ValueError, KeyError, TypeError, RecursionError):
        # JSON parser errors can include input text or private settings.
        print("Invalid Go Ramjet configuration or unavailable vault input", file=sys.stderr)
        return 2
    os.execvpe(args[0], args, env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
