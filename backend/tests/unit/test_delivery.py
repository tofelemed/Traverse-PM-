"""What is delivered around the code: the stack, and the checks of the pipeline."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[3]
# A Kafka producer, an MQTT publication, or a request that changes something.
WRITES = re.compile(r"Producer\b|\.publish\(|\"(PUT|PATCH|DELETE)\"|nonQuery|insertRecords")


def _services() -> dict[str, str]:
    """Each service of the stack with its lines."""
    text = (ROOT / "deploy" / "compose.yaml").read_text().split("\nservices:\n")[1]
    text = re.split(r"\n(?=\S)", text)[0]
    parts = re.split(r"^  ([a-z][\w-]*):\n", text, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_only_the_proxy_is_reached_from_outside_and_by_tls() -> None:
    """NFR-SEC-01. Caddy's own default is TLS 1.2 and newer, and port 80 only redirects."""
    services = _services()
    assert {"proxy", "db", "web", "worker"} <= set(services)
    assert [name for name, lines in services.items() if "\n    ports:" in lines] == ["proxy"]
    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text()
    assert re.search(r"^\s+tls \{\$PMP_TLS", caddyfile, re.MULTILINE)
    assert not re.search(r"auto_https|protocols|^http://", caddyfile, re.MULTILINE)


def test_what_reads_from_the_plant_writes_nothing_back() -> None:
    """NFR-SEC-02: whoever builds a write path to a plant system has to change this test."""
    ingestion = ROOT / "backend" / "pmp" / "ingestion"
    readers = [ingestion / "mqtt.py", ingestion / "kafka.py", *(ingestion / "history").glob("*.py")]
    assert {"pi.py", "iotdb.py", "sql.py"} <= {file.name for file in readers}
    for file in readers:
        code = file.read_text()
        assert not WRITES.search(code), file
        # IoTDB is asked with a POST; its other addresses are not used.
        assert set(re.findall(r'\.post\(\s*"([^"]+)"', code)) <= {"/rest/v2/query"}, file


def test_known_vulnerabilities_stop_the_pipeline_on_every_push_and_every_week() -> None:
    """NFR-SEC-03."""
    for workflow, started_by in (("ci.yml", "push:"), ("weekly.yml", "schedule:")):
        text = (ROOT / ".github" / "workflows" / workflow).read_text()
        assert started_by in text
        for check in ("make audit", "make fe-audit", "make scan"):
            assert re.search(rf"{check}$", text, re.MULTILINE), (workflow, check)
        assert "continue-on-error" not in text
