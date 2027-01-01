"""The Traverse OT gateway's one-value messages (gateway ICD §3.1)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy.exc import OperationalError

from pmp.core import Database, Settings, TimeSeriesError
from pmp.ingestion import mqtt as module
from pmp.ingestion.gateway import Point, Refusal, parse_point
from pmp.ingestion.mqtt import BrokerConfig, MessageFormat, Subscriber, broker_config

TOPIC = "OT/SITE-A/FCS01/Flow/FIC1001/PIDParams/PV"
BODY: dict[str, Any] = {
    "value": 60.4,
    "unit": "t/h",
    "quality": "GOOD",
    "ts": "2026-12-30T06:52:44.761Z",
    "source": "opc_ua",
    "seq": 0,
    "device": "FIC1001",
    "site": "SITE-A",
    "item": "PV",
}


def _parse(topic: str = TOPIC, **changes: Any) -> Point | Refusal | None:
    return parse_point(topic, json.dumps(BODY | changes).encode())


def test_a_value_becomes_a_sample_of_its_site_and_device() -> None:
    point = _parse()
    assert isinstance(point, Point)
    assert (point.source, point.sample.tag, point.sample.v) == ("SITE-A", "FIC1001.PV", 60.4)
    assert point.sample.ts == datetime(2026, 12, 30, 6, 52, 44, 761000, tzinfo=UTC)
    assert point.sample.q == "Good"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("uncertain", "Uncertain"),
        ("Bad", "Bad"),
        (0, 0),
        ("STALE", "Bad"),
        (None, "Bad"),
        (True, "Bad"),
    ],
)
def test_an_unknown_quality_is_never_good(raw: object, expected: object) -> None:
    point = _parse(quality=raw)
    assert isinstance(point, Point)
    assert point.sample.q == expected


def test_tuning_items_are_ignored() -> None:
    assert _parse(TOPIC.replace("/PV", "/P"), item="P") is None


@pytest.mark.parametrize(
    ("topic", "changes", "reason"),
    [
        ("pmp/v1/gw/samples", {}, "malformed"),
        ("OT/SITE-A/FCS01/Flow//PIDParams/PV", {}, "malformed"),
        (TOPIC, {"device": "FIC1002"}, "source_mismatch"),
        (TOPIC, {"site": "SITE-B"}, "source_mismatch"),
        (TOPIC, {"value": "text"}, "malformed"),
        (TOPIC, {"ts": "2026-12-30T06:52:44"}, "malformed"),
    ],
)
def test_a_message_that_cannot_be_trusted_is_refused(
    topic: str, changes: dict[str, Any], reason: str
) -> None:
    refusal = _parse(topic, **changes)
    assert isinstance(refusal, Refusal)
    assert refusal.reason == reason


def test_a_missing_value_is_left_to_the_ingest_rules() -> None:
    point = _parse(value=None, quality="BAD")  # stored nowhere, logged there as no_value
    assert isinstance(point, Point)
    assert point.sample.v is None


@pytest.mark.parametrize("payload", [b"60.4", b"not json", b"\xff", b'{"value": NaN}'])
def test_a_payload_that_is_not_the_agreed_object_is_refused(payload: bytes) -> None:
    assert isinstance(parse_point(TOPIC, payload), Refusal)


def test_the_format_comes_from_the_settings() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://x/y",
        secret_key="test",
        mqtt_url="mqtts://broker.test",
        mqtt_format="traverse",
        mqtt_topics="OT/SITE-A/+/+/+/PIDParams/+, OT/SITE-A/+/+/+/diagnostics/+",
        _env_file=None,
    )
    config = broker_config(settings)
    assert config is not None
    assert config.message_format is MessageFormat.TRAVERSE
    assert config.filters == (
        "OT/SITE-A/+/+/+/PIDParams/+",
        "OT/SITE-A/+/+/+/diagnostics/+",
    )
    assert config.topic_of("SITE-A") == "OT/SITE-A/#"
    assert BrokerConfig(url="mqtt://b").topic_of("gw-1") == "pmp/v1/gw-1/samples"


class _Client:
    def __init__(self) -> None:
        self.acked: list[int] = []

    def ack(self, mid: int, _qos: int) -> None:
        self.acked.append(mid)


def _subscriber(monkeypatch: pytest.MonkeyPatch) -> tuple[Subscriber, _Client]:
    config = BrokerConfig(url="mqtt://broker.test", message_format=MessageFormat.TRAVERSE)
    subscriber = Subscriber(cast(Database, None), config, late_window=timedelta(days=7))
    client = _Client()
    monkeypatch.setattr(subscriber, "client", client)
    monkeypatch.setattr(subscriber, "_note_message", lambda _now: None)
    monkeypatch.setattr(module, "RETRY_S", 0)
    return subscriber, client


def _messages(*mids: int) -> list[Any]:
    return [SimpleNamespace(topic=f"t{m}", payload=b"", mid=m, qos=1) for m in mids]


@pytest.mark.parametrize(
    "away",
    [
        OperationalError("insert", {}, Exception("server closed the connection")),
        TimeSeriesError("IoTDB cannot be reached"),
    ],
)
def test_a_group_waits_for_the_storage_before_it_is_acknowledged(
    monkeypatch: pytest.MonkeyPatch, away: Exception
) -> None:
    subscriber, client = _subscriber(monkeypatch)
    calls = 0

    def store(*_a: object, **_k: object) -> tuple[int, int]:
        nonlocal calls
        calls += 1
        assert client.acked == []
        if calls < 3:
            raise away
        return 2, 0

    monkeypatch.setattr(module, "handle_points", store)
    subscriber._store(_messages(1, 2))
    assert calls == 3
    assert client.acked == [1, 2]


@pytest.mark.parametrize("error", [OperationalError("x", {}, Exception()), ValueError("bad")])
def test_a_batch_message_waits_or_is_refused_like_any_other(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    subscriber, client = _subscriber(monkeypatch)
    subscriber.config = BrokerConfig(url="mqtt://broker.test")
    refused: list[str] = []
    failures = iter([error])

    def store(*_a: object, **_k: object) -> tuple[int, int]:
        if found := next(failures, None):
            raise found
        return 1, 0

    def refuse(message: Any, _now: object, _error: object) -> bool:
        refused.append(message.topic)
        return True

    monkeypatch.setattr(module, "handle_message", store)
    monkeypatch.setattr(subscriber, "_refuse", refuse)
    for message in _messages(1, 2):
        subscriber._on_message(cast(Any, client), None, message)
    for _ in range(2):  # each batch is a transaction by itself
        group = subscriber._next_group()
        assert len(group) == 1
        subscriber._store(group)
    assert client.acked == [1, 2]
    assert refused == (["t1"] if isinstance(error, ValueError) else [])


def test_one_bad_message_does_not_hold_up_its_group(monkeypatch: pytest.MonkeyPatch) -> None:
    subscriber, client = _subscriber(monkeypatch)
    refused: list[str] = []

    def store(_db: object, _config: object, messages: Any, **_k: object) -> tuple[int, int]:
        if any(topic == "t2" for topic, _ in messages):
            raise ValueError("cannot be stored")
        return len(messages), 0

    def refuse(message: Any, _now: object, _error: object) -> bool:
        refused.append(message.topic)
        return True

    monkeypatch.setattr(module, "handle_points", store)
    monkeypatch.setattr(subscriber, "_refuse", refuse)
    subscriber._store(_messages(1, 2, 3))
    assert client.acked == [1, 2, 3]
    assert refused == ["t2"]
