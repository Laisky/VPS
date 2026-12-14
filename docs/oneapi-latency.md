# Diagnose a slow One API request

Use the existing One API traces and logs in the home observability stack. This is a read-only procedure: do not send a paid model request, change ingestion, or copy raw production records off home.

## Find the request and its logs

1. In One API's request/usage view, record the request time, model, streaming mode, status and elapsed time. Convert the browser's local time to UTC. Compare the same model and streaming mode; short probes and long generations are different workloads.
2. In Grafana Explore, use the existing trace datasource. If you already have the 32-character OpenTelemetry trace ID, open it directly. The older request ID on the billing record may use a different format; a failed lookup with that ID does not mean the trace is missing.
3. If all you have is a billing row, search a narrow window in the retained trace store. Match the `request_received` time to the request's recorded start, then confirm the duration and other available timing events. Do not choose a nearby span if more than one candidate matches. Expand only as needed; narrow the window further if the limit is hit.

From an approved internal query client, point `TRACE_READ_URL` and `LOG_READ_URL` at the existing read interfaces. Replace these example UTC times with a few seconds around the request. The filter below emits only native IDs and event names/times, not full span records.

```bash
set -o pipefail
START=2026-12-01T12:00:00Z
END=2026-12-01T12:00:06Z
curl -fsS --max-time 10 --get "$TRACE_READ_URL/select/logsql/query" \
  --data-urlencode "query=_time:[$START,$END] \"resource_attr:service.name\":=\"one-api\" \"span_attr:one_api.method\":* | limit 40" |
  jq -c '
    . as $span |
    {trace_id, events: [
      to_entries[] | select(.key | startswith("event:event_name:")) |
      (.key | split(":") | last) as $i |
      {name: .value, unix_nano: $span["event:event_time_unix_nano:" + $i]}
    ]} | select(any(.events[]; .name == "request_received"))'
```

Use the native trace ID in Grafana's trace-to-logs view or in retained VictoriaLogs. First verify the join with a count. The example uses a deliberately fictitious ID, which must be replaced with the verified native ID. A zero count is not proof that no request occurred; check the time window, retention and whether the service emitted a correlated log.

```bash
OTLP_TRACE_ID=0123456789abcdef0123456789abcdef
[[ $OTLP_TRACE_ID =~ ^[0-9a-f]{32}$ ]] || exit 1
curl -fsS --max-time 10 --get "$LOG_READ_URL/select/logsql/query" \
  --data-urlencode "query=_time:[$START,$END] service.name:=\"one-api\" trace_id:=\"$OTLP_TRACE_ID\" | stats count() as rows"
```

## Interpret the timing

| What you want to know | Trace event difference | What it actually measures |
| --- | --- | --- |
| Time before sending upstream | `request_forwarded` − `request_received` | Work before the recorded upstream dispatch. |
| Wait for upstream headers | `first_upstream_response` − `request_forwarded` | Time through the HTTP transport to response headers. This is not first token latency or provider compute time. |
| Time until One API started replying | `first_client_response` − `request_received` | First write by the gateway; not necessarily when the user's browser received it. |
| Read the upstream body | `upstream_completed` − `first_upstream_response` | Only when that adaptor records a successful body/stream boundary. With streaming this can include downstream backpressure. |
| Finish after reading upstream | `request_completed` − `upstream_completed` | Only for ordered events with a verified completion marker. For a stream this is the post-read tail, not all gateway work. |

Do not interpret a missing or out-of-order event as zero. Verify the boundaries for the adaptor/release you are examining. Some older adaptors do not emit `upstream_completed`, or record it at a later stage. Even with HTTP 200, the provider may send headers or keep-alives before the full result is ready. On retries, do not combine timestamps from different attempts. When the boundary is absent, report the time after headers as **unattributed**, not as gateway or provider time.

For a report, include the UTC window, model, streaming mode, sample count, success/failure filter, p50/p95 end-to-end time, and how many requests had enough events for attribution. Compute phase durations per request before aggregating; do not subtract percentiles. Do not include API keys, prompts, response bodies, user identifiers or raw logs in incident reports.

References: [VictoriaTraces query API](https://docs.victoriametrics.com/victoriatraces/querying/), [VictoriaLogs query API](https://docs.victoriametrics.com/victorialogs/querying/), [DeepSeek keep-alive behavior](https://api-docs.deepseek.com/quick_start/rate_limit/).
