"""MQTT subscription (PHI-001 §5.1): topic to source, one transaction per message, and every
refused message or sample kept in the reject log with its reason."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta
from typing import Any, cast

import pytest

from pmp.ingestion import get_transport, list_rejections, list_unmapped_tags
from pmp.ingestion.mqtt import (
    BrokerConfig,
    MessageFormat,
    Subscriber,
    handle_message,
    handle_points,
    source_of,
)
from tests.integration.test_ingest_api import SOURCE, _count, setup  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration
CONFIG = BrokerConfig(url="mqtts://broker.test:8883")
TOPIC = f"pmp/v1/{SOURCE}/samples"


def test_the_source_is_read_from_the_topic() -> None:
    assert source_of(TOPIC, "pmp/v1") == SOURCE
    assert source_of("pmp/v1/a/b/samples", "pmp/v1") is None
    assert source_of("other/gw/samples", "pmp/v1") is None
    assert CONFIG.topic == "pmp/v1/+/samples"


def test_a_message_is_stored_and_a_bad_one_is_logged(setup: dict[str, Any]) -> None:  # noqa: F811
    now = setup["now"]
    body = {
        "source": SOURCE,
        "samples": [
            {"tag": "K101.TI1012.PV", "ts": now.isoformat(), "v": 78.4, "q": "Good"},
            {"tag": "K101.TI1012.PV", "ts": (now + timedelta(hours=1)).isoformat(), "v": 1},
        ],
    }
    late = timedelta(days=7)
    accepted, rejected = handle_message(
        setup["db"], CONFIG, TOPIC, json.dumps(body).encode(), now=now, late_window=late
    )
    assert (accepted, rejected) == (1, 1)  # the second sample is more than 5 min ahead
    assert _count(setup) == 1
    assert handle_message(setup["db"], CONFIG, TOPIC, b"not json", now=now, late_window=late) == (
        0,
        1,
    )
    with setup["db"].session() as s:
        reasons = [r.reason for r in list_rejections(s)]
    assert "malformed" in reasons
    assert len(reasons) >= 2


class _Client:
    """A broker connection that is always there."""

    connections = 0

    def reconnect_delay_set(self, **_: object) -> None: ...

    def connect(self, *_: object, **__: object) -> None:
        self.connections += 1

    def is_connected(self) -> bool:
        return True

    def loop_start(self) -> None: ...

    def loop_stop(self) -> None: ...

    def disconnect(self) -> None: ...


def test_only_one_worker_subscribes(
    setup: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two connections with one client ID would disconnect each other for ever."""
    monkeypatch.setattr("pmp.ingestion.mqtt.RETRY_S", 0.1)
    clients = [_Client(), _Client()]
    workers, threads = [], []
    for client in clients:
        worker = Subscriber(setup["db"], CONFIG, late_window=timedelta(days=7))
        worker.client = cast(Any, client)
        workers.append(worker)
        threads.append(threading.Thread(target=worker.run, daemon=True))
        threads[-1].start()
        time.sleep(1)
    try:
        assert [c.connections for c in clients] == [1, 0]
        with setup["db"].session() as s:
            state = get_transport(s, "mqtt")
        assert state is not None
        assert state.connected
        workers[0].stop()
        threads[0].join(5)
        time.sleep(1)
        assert [c.connections for c in clients] == [1, 1]  # the other one takes over
    finally:
        for worker, thread in zip(workers, threads, strict=True):
            worker.stop()
            thread.join(5)
    assert not any(t.is_alive() for t in threads)


def _point(now: datetime, device: str, value: float) -> tuple[str, bytes]:
    body = {"value": value, "quality": "GOOD", "ts": now.isoformat(), "device": device}
    return f"OT/{SOURCE}/FCS01/Temperature/{device}/PIDParams/PV", json.dumps(body).encode()


def test_gateway_values_are_stored_as_a_group(setup: dict[str, Any]) -> None:  # noqa: F811
    now = setup["now"]
    config = BrokerConfig(url="mqtts://broker.test", message_format=MessageFormat.TRAVERSE)
    messages = [
        _point(now, "K101.TI1012", 78.4),
        _point(now - timedelta(seconds=60), "K101.TI1012", 78.1),
        _point(now, "K101.ZI1015", 41.0),
        _point(now, "FIC9999", 1.0),
        (f"OT/{SOURCE}/FCS01/Flow/FIC1/PIDParams/PV", b"not json"),
    ]
    late = timedelta(days=7)
    result = handle_points(setup["db"], config, messages, now=now, late_window=late)
    assert result == (3, 2)
    assert _count(setup) == 3
    # the broker sends its retained values again after every reconnection
    handle_points(setup["db"], config, messages[:3], now=now, late_window=late)
    assert _count(setup) == 3
    with setup["db"].session() as s:
        refused = [r for r in list_rejections(s) if "FIC1.PV" in (r.detail or "")]
        assert [r.reason for r in refused] == ["malformed"]
        assert [t.source_name for t in list_unmapped_tags(s)] == ["FIC9999.PV"]
