#!/usr/bin/env python3
"""Validate current canonical observability models without resolving secrets."""
from pathlib import Path
import json
import re
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[2]
CREDENTIAL_WORDS=("TOKEN","PASSWORD","SECRET")

def require(value, message):
    if not value:
        raise ValueError(message)


def private_payloads(value):
    """Reject literal credentials without echoing their values in diagnostics."""
    if isinstance(value, dict):
        env = value.get("environment", {})
        if isinstance(env, list):
            env = dict(item.split("=", 1) for item in env if "=" in item)
        if isinstance(env, dict):
            reference = r"\$\{[A-Z_][A-Z0-9_]*(?::\?[^}]+)?\}"
            for key, item in env.items():
                if any(word in key.upper() for word in CREDENTIAL_WORDS):
                    require(
                        isinstance(item, str) and re.fullmatch(reference, item),
                        "credential fields must contain only required variable references",
                    )
                if key == "OTEL_EXPORTER_OTLP_HEADERS":
                    require(
                        isinstance(item, str)
                        and re.fullmatch("Authorization=Bearer%20" + reference, item),
                        "literal authorization forbidden",
                    )
        for item in value.values():
            private_payloads(item)
    elif isinstance(value, list):
        for item in value:
            private_payloads(item)
    elif isinstance(value, str):
        require(
            not re.search(r"://[^/\s:@]+:[^/\s@]+@", value), "URL credential forbidden"
        )
        require(
            not re.search(r"-----BEGIN|\$2[aby]\$", value),
            "credential payload forbidden",
        )



def validate(root):
    home=yaml.safe_load((root/"compose/home.yml").read_text())
    edge=json.loads((root/"compose/observability/b1-edge.json").read_text())
    require(not home.get("include"),"home uses direct models")
    services=home["services"]
    expected={"observability-"+r for r in ("gateway","victoria-metrics","victoria-logs","victoria-traces","grafana")}
    require({k for k in services if k.startswith("observability-")}==expected,"unexpected Home role")
    selected={k:services[k] for k in expected}
    selected["otel-collector"]=services["otel-collector"]
    private_payloads(selected)
    private_payloads(edge)
    for service in [*selected.values(),edge["services"]["edge"]]:
        for mount in service.get("volumes", []):
            source=mount.get("source","") if isinstance(mount,dict) else mount.split(":")[0]
            require(not source.startswith(("/opt/configs/","/home/laisky/observability-delivery/","./observability/")),"retired source forbidden")
        for path in service.get("env_file",[]):
            require(isinstance(path,str) and path.startswith("./configs/home/observability/"),"canonical role env source required")
    require(edge["name"]=="observability-qualification","stable role project required")
    require(not (root/"observability").exists(),"retired root stack remains")
    require(edge["services"]["edge"]["volumes"][0]["source"]=="./configs/b1/observability/edge-private.json","canonical edge source required")

class BoundaryTests(unittest.TestCase):
    def test_current_models(self):
        validate(ROOT)
    def test_literal_secrets_fail_without_output(self):
        for value in ({"environment":{"TOKEN":"synthetic-secret"}},{"endpoint":"http://synthetic:password@example.invalid"},{"key":"-----BEGIN PRIVATE KEY-----"}):
            with self.assertRaises(ValueError):
                private_payloads(value)

if __name__=="__main__":
    unittest.main()
