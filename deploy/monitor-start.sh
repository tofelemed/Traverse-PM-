#!/bin/sh
# Prometheus as an agent: reads PMP's metrics on the stack's network and sends the few named
# below to the central monitoring. None of them names equipment, a tag, a source or a person,
# or holds a measured value.
set -eu
: "${PMP_MONITOR_URL:?set PMP_MONITOR_URL in .env}" "${PMP_MONITOR_PASSWORD:?set PMP_MONITOR_PASSWORD in .env}"

printf '%s' "$PMP_MONITOR_PASSWORD" >/tmp/password
cat >/tmp/prometheus.yml <<YAML
global:
  scrape_interval: 1m
  external_labels:
    installation: "$PMP_MONITOR_NAME"
scrape_configs:
  - job_name: pmp
    static_configs:
      - targets: ["web:8000"]
    metric_relabel_configs:
      - source_labels: [__name__]
        regex: pmp_(build_info|ops_alerts|models|scoring_last_cycle_timestamp_seconds|backup_last_success_timestamp_seconds)
        action: keep
remote_write:
  - url: "$PMP_MONITOR_URL"
    basic_auth:
      username: "$PMP_MONITOR_NAME"
      password_file: /tmp/password
    proxy_from_environment: true
    write_relabel_configs:
      - source_labels: [__name__]
        regex: up|pmp_.+
        action: keep
YAML
if [ -n "${PMP_MONITOR_CA_FILE:-}" ]; then
    printf '    tls_config:\n      ca_file: "%s"\n' "$PMP_MONITOR_CA_FILE" >>/tmp/prometheus.yml
fi
exec prometheus --agent --config.file=/tmp/prometheus.yml --storage.agent.path=/prometheus \
    --web.listen-address=127.0.0.1:9090
