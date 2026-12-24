"""Supply only explicit synthetic Go Ramjet settings to unrelated model tests."""


def add_go_ramjet_synthetic_env(model, env):
    settings = model["services"].get("go-ramjet", {}).get("environment", {})
    if isinstance(settings, list):
        settings = dict(s.split("=", 1) for s in settings if "=" in s)
    for key, expression in settings.items():
        if not key.startswith("RAMJET__"):
            continue
        name = "VPS_RESOLVED_RAMJET_GO_VALUE_" + key
        if not expression.startswith(chr(36) + "{" + name + ":?"):
            raise AssertionError("unexpected Go Ramjet settings reference")
        env[name] = "{}"
