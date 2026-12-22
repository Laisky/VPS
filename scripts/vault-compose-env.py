#!/usr/bin/env python3
"""Pass vault-resolved inputs to Compose without accepting unresolved references."""
import os
import re
import sys

INPUT = "VPS_OP_"
RESOLVED = "VPS_RESOLVED_"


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
    os.execvpe(args[0], args, env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
