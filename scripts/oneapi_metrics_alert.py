#!/usr/bin/env python3
"""Optional delivery for the existing b1 One API metrics freshness check."""

import argparse
import fcntl
import http.client
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from urllib.parse import urlsplit


CHECK = "app_metric_age_seconds"
MAX_GAP = 150
DEBOUNCE = 120
ALERT_MUTATION = """
mutation MetricsAlert($route: String!, $token: String!, $message: String!) {
    TelegramMonitorAlert(type: $route, token: $token, msg: $message) { name }
}
"""


def read_private(path):
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as handle:
        validate_private(os.fstat(handle.fileno()), stat.S_ISREG)
        data = handle.read(16385)
    if len(data) > 16384:
        raise ValueError("Oversized JSON")
    data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


def validate_private(metadata, kind):
    if not kind(metadata.st_mode) or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
        raise ValueError("Unsafe file permissions")


def timestamp(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid check timestamp")
    return value


def send(config, failing):
    message = (
        "[b1] One API metrics are missing, stale, or cannot be queried. "
        "This does not indicate API downtime."
        if failing
        else "[b1] One API metrics are fresh again."
    )
    transport = config.get("transport", "telegram")
    if transport == "oneapi_alert":
        endpoint, route, token = (config[key] for key in ("alert_api", "alert_type", "push_token"))
        if not (
            isinstance(endpoint, str) and 0 < len(endpoint) <= 2048
            and not any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in endpoint)
            and isinstance(route, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", route)
            and isinstance(token, str) and 0 < len(token.strip()) <= 1024 and token == token.strip()
        ):
            raise ValueError("Invalid alert route config")
        url = urlsplit(endpoint)
        if (
            url.scheme != "https" or not url.hostname or url.username is not None
            or url.password is not None or "?" in endpoint or "#" in endpoint
            or url.port not in (None, 443)
        ):
            raise ValueError("Expected an HTTPS alert endpoint without credentials, query or fragment")
        response = post_json(url.hostname, url.path or "/", {
            "query": ALERT_MUTATION,
            "variables": {"route": route, "token": token, "message": message},
        })
        data = response.get("data")
        receipt = data.get("TelegramMonitorAlert") if isinstance(data, dict) else None
        if response.get("errors") or not isinstance(receipt, dict) or receipt.get("name") != route:
            raise ValueError("Alert route did not acknowledge delivery")
        return
    if transport != "telegram":
        raise ValueError("Unknown alert transport")
    token, recipient = config["bot_token"], config["chat_id"]
    if not (
        isinstance(token, str) and re.fullmatch(r"[0-9]{1,32}:[A-Za-z0-9_-]{1,128}", token)
        and isinstance(recipient, str) and re.fullmatch(r"-?[0-9]{1,20}", recipient)
    ):
        raise ValueError("Invalid notification config")
    if post_json("api.telegram.org", f"/bot{token}/sendMessage", {
        "chat_id": recipient, "text": message,
    }).get("ok") is not True:
        raise ValueError("Notification was not acknowledged")


def post_json(host, path, payload):
    conn = http.client.HTTPSConnection(host, 443, timeout=5)
    try:
        conn.request("POST", path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read(4097)
        if response.status != 200 or len(body) > 4096:
            raise ValueError("Notification was not acknowledged")
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("Notification was not acknowledged")
        return data
    finally:
        conn.close()


def record(path, state):
    fd, temporary = tempfile.mkstemp(prefix=".oneapi-metrics-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def process(directory, config_path, now):
    validate_private(directory.lstat(), stat.S_ISDIR)
    with os.fdopen(
        os.open(directory / "oneapi-metrics-alert.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    ) as lock:
        validate_private(os.fstat(lock.fileno()), stat.S_ISREG)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        snapshot = read_private(directory / "latest.json")
        checked = timestamp(snapshot["checked_at_unix"])
        if not 0 <= now - checked <= MAX_GAP:
            raise ValueError("Snapshot is stale or from the future")
        checks, failures = snapshot["checks"], snapshot["failures"]
        if not isinstance(checks, dict) or CHECK not in checks or not isinstance(failures, list):
            raise ValueError("Freshness check missing from snapshot")
        state_path = directory / "oneapi-metrics-alert.json"
        try:
            state = read_private(state_path)
        except FileNotFoundError:
            state = {"checked": 0, "failed_since": None, "alerted": False}
        previous = timestamp(state["checked"])
        failed_since, alerted = state["failed_since"], state["alerted"]
        if type(alerted) is not bool or (failed_since is not None and timestamp(failed_since) > previous):
            raise ValueError("Invalid notification state")
        if checked <= previous:
            return
        failing = CHECK in failures
        if not failing:
            failed_since = None
        elif failed_since is None or checked - previous > MAX_GAP:
            failed_since = checked
        due = (failing and not alerted and checked - failed_since >= DEBOUNCE) or (alerted and not failing)
        delivery_error = False
        if due:
            try:
                send(read_private(config_path), failing)
            except (KeyError, ValueError, OSError, http.client.HTTPException):
                delivery_error = True
            else:
                alerted = failing
        record(state_path, {"checked": checked, "failed_since": failed_since, "alerted": alerted})
        if delivery_error:
            raise ValueError("Notification unacknowledged")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--state-dir", type=Path, default=Path.home() / "observability-health")
    args = parser.parse_args()
    try:
        process(args.state_dir, args.config, time.time())
        return 0
    except (KeyError, ValueError, OSError, OverflowError):
        # Cron diagnostics must never print endpoint details, chat IDs or tokens.
        print("One API metrics alert could not process a snapshot or deliver a notification.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
