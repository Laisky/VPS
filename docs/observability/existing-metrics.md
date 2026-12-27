# Existing private metrics coverage

GraphQL on B1 and the Home node exporter already expose Prometheus-compatible
metrics on private Tailnet addresses. They are added to the canonical Home
VictoriaMetrics scrape configuration without changing application deployments,
networks, public ports, or credential requirements. The original five scrape jobs
are unchanged.

GraphQL's raw URL-labelled Gin metrics are intentionally excluded until the
application instruments bounded route templates. Keep only runtime, FileIO,
request-body, MCP auth/image, fixed One API call and metric-handler families.
The image deletion path and One API route labels are restricted to their source
code enums. The node exporter allowlist is restricted to resource counters,
capacity and collector health. Hardware inventory (disk serials, asset tags,
network addresses) is not collected. Neither job should gain a labeldrop that
collapses unrelated time series. Each job has bounded response, sample and
series limits. Monitor scrape failures and series limits rather than silently
removing the protections. The local native regression uses synthetic payloads;
no production data is needed.

## Acceptance and rollback

- Check the unchanged exact production VictoriaMetrics image using
  `-promscrape.config=/etc/promscrape.yaml -promscrape.config.dryRun` in a
  disposable dev container, with networking disabled. Run the opt-in exact-image
  test via `VPS_RUN_NATIVE_METRICS=1 python3 -m unittest discover -s tests/native -p test_existing_metrics_native.py`.
- Resolve the canonical Home deployment only, confirm no other service model
  changes. Check the existing Home gateway and storage. Do not publish ports,
  recreate exporters or change retention. Ensure the selected VM container's
  read-only bind actually sees the new bytes. A checkout can replace the
  pathname while the container keeps the old inode. The opt-in native test
  demonstrates that a reload alone will not update such a bind. To avoid a
  needless restart, retain a temporary hard link to the original regular
  file before a clean, exact-revision checkout, verify its bytes and inode,
  and (only when periodic config checking is disabled) write the complete
  validated candidate to that inode, fsync, and restore the canonical path
  with an atomic replace. Verify the canonical and live file digests match
  before signaling SIGHUP. On any failure restore the original complete bytes,
  original canonical checkout and reload; confirm existing targets recover.
  If the inode cannot safely be retained, use a qualified selected-service
  recreate with the same image and storage instead. No blanket compose up.
- Read `/api/v1/targets` privately; exactly the two new jobs should be up in
  addition to the five original jobs. Use aggregated queries such as
  `up{job="graphql-b1"}`, `up{job="node-home"}`,
  `count({service_name="graphql",job="graphql-b1"})`, and
  `count({service_name="node-exporter",job="node-home"})`. Check selected
  runtime and capacity metrics, no unapproved URL or inventory metric families,
  and no samples dropped by limits under normal operation. Do not export raw
  labels or user content. Verify previous One API/PostgreSQL queries still work
  and unrelated container IDs/restart counts are unchanged. Restore the prior
  configuration first on any unexpected degradation.

VictoriaMetrics supports per-target scrape and daily series limits as documented
at https://docs.victoriametrics.com/victoriametrics/sd_configs/ .
