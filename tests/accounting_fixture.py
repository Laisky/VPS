"""Supply only the declared synthetic Accounting inputs to unrelated model tests."""


def add_accounting_synthetic_env(model, env):
    if "accounting" not in model["services"]:
        return
    settings = model["services"]["accounting"]["environment"]
    declared = {
        "ACCOUNTING_DATABASE_URL": ("VPS_RESOLVED_ACCOUNTING_DATABASE_URL", "postgres://accounting:fixture@postgre:5432/accounting"),
        "ACCOUNTING_SECRET_KEY": ("VPS_RESOLVED_ACCOUNTING_SECRET_KEY", "synthetic-accounting-encryption-key"),
        "ACCOUNTING_AUTH_EXTERNAL_SSO_PUBLIC_KEY_PEM": ("VPS_RESOLVED_ACCOUNTING_SSO_PUBLIC_KEY_PEM", "synthetic-public-key"),
        "APP_LOG_OTLP_TOKEN": ("VPS_RESOLVED_GO_FLUENTD_OTLP_TOKEN", "synthetic-edge-token"),
    }
    for field, (ref, value) in declared.items():
        if not settings[field].startswith(chr(36) + "{" + ref + ":?"):
            raise AssertionError("unexpected Accounting reference")
        env[ref] = value
