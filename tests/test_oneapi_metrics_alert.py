import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "oneapi_metrics_alert", Path(__file__).resolve().parents[1] / "scripts/oneapi_metrics_alert.py"
)
alert = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(alert)


class FreshnessAlertTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.config = self.path / "telegram.json"
        self.write(self.config, {"bot_token": "123:fixture", "chat_id": "-456"})
        patcher = patch.object(alert.http.client, "HTTPSConnection")
        self.connect = patcher.start()
        self.addCleanup(patcher.stop)
        self.connection = self.connect.return_value
        self.ack = self.connection.getresponse.return_value
        self.ack.status = 200
        self.ack.read.return_value = b'{"ok":true}'

    def write(self, path, data, mode=0o600):
        path.write_text(json.dumps(data), encoding="utf-8")
        path.chmod(mode)

    def tick(self, when, age=20, *, clock=None, unrelated=False, write_snapshot=True):
        if write_snapshot:
            failures = [alert.CHECK] if age is None or age > 180 else []
            if unrelated:
                failures.append("business_health")
            self.write(self.path / "latest.json", {
                "checked_at_unix": when,
                "checks": {alert.CHECK: age},
                "failures": failures,
            })
        fake_time = when + 1 if clock is None else clock
        output = io.StringIO()
        with patch.object(alert.time, "time", return_value=fake_time), patch(
            "sys.argv", ["alert", "--state-dir", str(self.path), "--config", str(self.config)]
        ), contextlib.redirect_stdout(output):
            status = alert.main()
        self.assertNotIn("123:fixture", output.getvalue())
        self.assertNotIn("-456", output.getvalue())
        self.assertNotIn("scoped-fixture-token", output.getvalue())
        self.assertNotIn("fixture secret detail", output.getvalue())
        return status

    def messages(self):
        return [json.loads(call.args[2])["text"] for call in self.connection.request.call_args_list]

    def test_sustained_missing_stale_then_fresh(self):
        self.assertEqual(0, self.tick(1000, unrelated=True))
        self.assertEqual(0, self.tick(1060, None))
        self.assertEqual(0, self.tick(1120, 181))
        self.assertEqual([], self.messages())
        self.assertEqual(0, self.tick(1180, None))
        self.assertIn("does not indicate API downtime", self.messages()[0])
        self.assertEqual(0, self.tick(1240, 190))
        self.assertEqual(1, len(self.messages()))
        self.assertEqual(0, self.tick(1300))
        self.assertIn("fresh again", self.messages()[1])
        self.assertEqual(0, self.tick(1300))
        self.assertEqual(0, self.tick(1240, None))
        self.assertEqual(2, len(self.messages()))
        self.assertEqual(("api.telegram.org", 443), self.connect.call_args.args)
        self.assertEqual(0o600, (self.path / "oneapi-metrics-alert.json").stat().st_mode & 0o777)

    def test_transient_or_interrupted_checks_do_not_advance_debounce(self):
        for when, age in [(1000, None), (1060, 20), (1120, 200), (1180, 200), (1400, 200), (1460, 200)]:
            self.assertEqual(0, self.tick(when, age))
        self.assertEqual([], self.messages())
        self.assertEqual(0, self.tick(1520, 200))
        self.assertEqual(1, len(self.messages()))

    def test_rejected_alert_and_recovery_are_retried(self):
        self.tick(1000, None)
        self.tick(1060, None)
        self.ack.status = 429
        self.assertEqual(2, self.tick(1120, None))
        self.ack.status = 200
        self.assertEqual(0, self.tick(1180, None))
        self.ack.read.return_value = b'{"ok":false}'
        self.assertEqual(2, self.tick(1240))
        self.ack.read.return_value = b'{"ok":true}'
        self.assertEqual(0, self.tick(1300))
        self.assertEqual(4, len(self.messages()))

    def test_invalid_old_or_future_snapshot_never_recovers(self):
        self.tick(1000, None)
        self.tick(1060, None)
        self.tick(1120, None)
        self.assertEqual(2, self.tick(1180, clock=1400))
        self.assertEqual(2, self.tick(1180, clock=1179))
        self.write(self.path / "latest.json", {"checked_at_unix": 1180, "checks": {}, "failures": []})
        self.assertEqual(2, self.tick(1180, write_snapshot=False))
        self.assertEqual(1, len(self.messages()))
        self.assertEqual(0, self.tick(1180))
        self.assertEqual(2, len(self.messages()))

    def test_unsafe_credential_never_sends_and_snapshot_is_unchanged(self):
        self.tick(1000, None)
        self.tick(1060, None)
        self.config.chmod(0o644)
        self.assertEqual(2, self.tick(1120, None))
        original = (self.path / "latest.json").read_bytes()
        self.assertEqual(0, self.tick(1120, write_snapshot=False))
        self.assertEqual(original, (self.path / "latest.json").read_bytes())
        self.connect.assert_not_called()
        self.config.chmod(0o600)
        self.assertEqual(0, self.tick(1180, None))
        self.assertEqual(1, len(self.messages()))


    def use_existing_route(self, **updates):
        config = {
            "transport": "oneapi_alert",
            "alert_api": "https://alerts.example.invalid/query",
            "alert_type": "oneapi",
            "push_token": "scoped-fixture-token",
        }
        self.write(self.config, config | updates)

    def test_existing_route_sends_one_alert_and_one_recovery(self):
        self.use_existing_route()
        self.ack.read.return_value = b'{"data":{"TelegramMonitorAlert":{"name":"oneapi"}}}'
        for when, age in [(1000, None), (1060, 190), (1120, None), (1180, 190), (1240, 15), (1300, 15)]:
            self.assertEqual(0, self.tick(when, age))
        self.assertEqual(2, self.connection.request.call_count)
        for index, call in enumerate(self.connection.request.call_args_list):
            self.assertEqual(("POST", "/query"), call.args[:2])
            self.assertEqual(("alerts.example.invalid", 443), self.connect.call_args_list[index].args)
            payload = json.loads(call.args[2])
            self.assertIn("TelegramMonitorAlert", payload["query"])
            self.assertNotIn("scoped-fixture-token", payload["query"])
            self.assertEqual("oneapi", payload["variables"]["route"])
            self.assertEqual("scoped-fixture-token", payload["variables"]["token"])
            self.assertIn(("cannot be queried", "fresh again")[index], payload["variables"]["message"])

    def test_graphql_errors_and_wrong_receipts_are_not_acknowledgements(self):
        self.use_existing_route()
        for when in (1000, 1060):
            self.assertEqual(0, self.tick(when, None))
        for when, payload in [
            (1120, {"errors": [{"message": "fixture secret detail"}], "data": {"TelegramMonitorAlert": {"name": "oneapi"}}}),
            (1180, {"data": {"TelegramMonitorAlert": {"name": "other"}}}),
            (1240, {"data": None}),
        ]:
            self.ack.read.return_value = json.dumps(payload).encode()
            self.assertEqual(2, self.tick(when, None))
        self.ack.read.return_value = b'{"data":{"TelegramMonitorAlert":{"name":"oneapi"}}}'
        self.assertEqual(0, self.tick(1300, None))
        self.assertEqual(0, self.tick(1360, None))
        self.assertEqual(4, self.connection.request.call_count)

    def test_invalid_existing_route_is_never_contacted(self):
        self.assertEqual(0, self.tick(1000, None))
        self.assertEqual(0, self.tick(1060, None))
        for when, url in [
            (1120, "http://alerts.example.invalid/query"),
            (1180, "https://user:pw@alerts.example.invalid/query"),
            (1240, "https://alerts.example.invalid/query?token=x"),
            (1300, "https://alerts.example.invalid/query#frag"),
            (1360, "https://alerts.example.invalid:444/query"),
        ]:
            self.use_existing_route(alert_api=url, bot_token="123:fixture", chat_id="-456")
            self.assertEqual(2, self.tick(when, None))
        self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
