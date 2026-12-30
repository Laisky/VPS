"""Keep the B1 GraphQL application cutover isolated and refs-only."""
from pathlib import Path
import re
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]


def env_rows(name):
    """Read only tracked literals or unresolved references, never the vault."""
    contents = (ROOT / name).read_text()
    return dict(line.split("=", 1) for line in contents.splitlines()
                if line and not line.startswith("#"))


class GraphQLB1EnvContract(unittest.TestCase):
    def test_refs_and_runtime_paths(self):
        known = env_rows("configs/b1/graphql/credentials.env")
        native = env_rows("configs/b1/graphql/runtime.env")
        self.assertEqual(len(native), 159)
        self.assertTrue(all(k.startswith("LAISKY_BLOG_GRAPHQL_") for k in native))
        self.assertTrue(all(re.fullmatch(r"op://configs/[A-Za-z0-9_/-]+", v) for v in known.values()))
        linked = {}
        for key, value in native.items():
            checked = re.fullmatch(r"\${VPS_RESOLVED_([A-Z0-9_]+):\?Use scripts/vps-compose b1}", value)
            if checked:
                linked["VPS_OP_" + checked[1]] = key
            else:
                self.assertRegex(value, r"^(?:true|false|-?[0-9]+(?:\.[0-9]+)?|[A-Za-z][A-Za-z0-9_-]{0,40})$")
                self.assertNotRegex(key, r"(?i)(?:SECRET|PASSW|__KEY|__TOKEN|__WALLET)")
        self.assertEqual(set(linked), set(known))
        # The scoped journal's values must never be literals or a caller
        # selected identity. Keep the three protected fields separate.
        journal = "GRAPHQL_SETTINGS__TELEGRAM__ALERT_JOURNAL__"
        for suffix in ("ALERT_ID", "OWNER_UID", "READER_KEY_HASH"):
            key = "VPS_OP_" + journal + suffix
            self.assertIn(key, known)
            self.assertEqual(linked[key], "LAISKY_BLOG_" + journal + suffix)
        self.assertEqual(len({known["VPS_OP_" + journal + suffix]
                              for suffix in ("ALERT_ID", "OWNER_UID", "READER_KEY_HASH")}), 3)
        # The scoped issuer is an independent concealed vault field, never a
        # literal or an alias of the ordinary issuer or client policy.
        scoped = "VPS_OP_GRAPHQL_SETTINGS__WEB__SSO_API_KEY_JWT__PRIVATE_KEY"
        self.assertIn(scoped, known)
        self.assertEqual(linked[scoped], "LAISKY_BLOG_GRAPHQL_SETTINGS__WEB__SSO_API_KEY_JWT__PRIVATE_KEY")
        self.assertEqual(list(known.values()).count(known[scoped]), 1)
        manifest = (ROOT / "configs/b1/env-files.txt").read_text().splitlines()
        self.assertEqual(manifest.count("configs/b1/graphql/credentials.env"), 1)
        model = yaml.safe_load((ROOT / "compose/b1.yml").read_text())
        app = model["services"]["graphql"]
        self.assertEqual(app["env_file"], ["./configs/b1/graphql/runtime.env"])
        self.assertIn("--config=", app["command"].split())
        self.assertNotIn("GOOGLE_APPLICATION_CREDENTIALS", app["environment"])
        self.assertEqual(len(app["volumes"]), 1)
        self.assertEqual(app["volumes"][0]["source"], "/var/lib/vps/credentials/observability/edge-token")
        self.assertEqual(app["environment"]["APP_LOG_OTLP_TOKEN_FILE"], "/run/observability/edge-token")
        home = yaml.safe_load((ROOT / "compose/home.yml").read_text())
        self.assertNotIn("graphql", home["services"])
