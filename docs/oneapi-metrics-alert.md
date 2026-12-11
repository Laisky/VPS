# Optional One API metric freshness notification

The existing credential-free b1 health check already writes
`~/observability-health/latest.json` once per minute. It detects aged, missing
or unqueryable metrics even while One API serves requests. This script consumes
that same snapshot; it does not query One API, change the producer, start a
Collector, or install a scheduled job. Nothing is enabled by merging it.

## Before enabling (separate approval)

1. Check the live alert rule, contact point and delivery history first. If an
   existing independent notification already covers sustained missing and stale
   One API metrics, do not enable this script. A healthy uptime check or a
   successful deploy preflight does not cover this failure mode.
2. Use a private owner-readable (mode 0600) JSON file outside VPS. On b1,
   reuse the existing One API alert receiver with these keys:

   | Key | Value |
   | --- | --- |
   | `transport` | `oneapi_alert` |
   | `alert_api` | Existing `LOG_PUSH_API` HTTPS endpoint |
   | `alert_type` | Existing `LOG_PUSH_TYPE` |
   | `push_token` | Existing scoped `LOG_PUSH_TOKEN` |

   Keep the local file in sync if the scoped token or route is rotated. Do
   not copy the receiver's Telegram bot token or recipient ID to the
   health job, or put alert secrets in Git, cron arguments, or logs. The
   original direct Telegram configuration (`bot_token` and `chat_id`)
   is still accepted for installations already using it.
3. Verify delivery only to an authorized destination with synthetic snapshots
   and a separate private state directory; do not interrupt the live metrics
   feed as a test. Then append the following command to the **existing** minute
   check, so it is called after the snapshot write even when the health
   check exits nonzero. Keep cron's existing health-check command and exit
   handling; don't install a second polling job.

   ```sh
   python3 /path/to/VPS/scripts/oneapi_metrics_alert.py --config /path/to/private/oneapi-alert.json
   ```

The notifier sends once after 120 seconds of consecutive failed freshness checks,
then once when a verified fresh snapshot returns. The existing checker treats
a sample older than 180 seconds as stale, so expect around five to six minutes
from the last retained sample, or two to three minutes after samples disappear
outright. Old or repeated snapshots do not trigger notifications or recovery,
and a gap over 150 seconds restarts pending detection. A receiver HTTP 200 alone does not confirm delivery. An unacknowledged send is
retried with the next eligible snapshot; if the receiver got the first message
but its acknowledgement was lost, a duplicate is possible. A stopped b1
scheduler cannot notify on itself.

## Rollback

Remove the optional notifier invocation. Keep the health check and original
state untouched. The notifier writes only its own owner-only state and lock
files in the health check directory.
