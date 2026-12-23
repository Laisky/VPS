#!/usr/bin/env python3
"""Pass vault-resolved inputs to Compose without accepting unresolved references."""
import os
from pathlib import Path
import re
import sys

INPUT = "VPS_OP_"
RESOLVED = "VPS_RESOLVED_"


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
        render_glider_configs(env)
    except (OSError, ValueError, KeyError):
        print("Invalid Glider template or unavailable vault input", file=sys.stderr)
        return 2
    os.execvpe(args[0], args, env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
