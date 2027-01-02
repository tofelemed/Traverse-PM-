"""Control-loop results and instrument health: what is stored, and what holds now."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, cast

import pytest
from confluent_kafka import Consumer, Producer, TopicPartition
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pmp.core import Actor, Database
from pmp.demo import VALVES, load_loop_results, register_valves, valve_messages
from pmp.demo.loopresults import valve_links
from pmp.ingestion import KAFKA_TRANSPORT, KafkaConfig, KafkaReader, get_transport
from pmp.ingestion.kafka import Store
from pmp.loops import (
    InstrumentKey,
    InstrumentStatus,
    InstrumentView,
    Links,
    LoopError,
    LoopKey,
    LoopView,
    MessageError,
    Outcome,
    handle_message,
    links_of,
    list_instruments,
    list_loops,
    set_links,
    suggested_instruments,
    suggested_loops,
)
from pmp.registry import get_asset, sync_library

pytestmark = pytest.mark.integration

END = datetime(2026, 12, 14, tzinfo=UTC)
LOOP, DEVICE = LoopKey("S1", "PIC-1002"), InstrumentKey("S1", "d-1")
ONLY = Links(frozenset(), frozenset({DEVICE}))


@pytest.fixture
def db(clean_registry: Database) -> Database:
    with clean_registry.session() as s:
        s.execute(
            text(
                "TRUNCATE loop_result, instrument_state, instrument_condition, "
                "instrument_source, asset_loop_link, reject_log"
            )
        )
    return clean_registry


def _result(end: datetime = END, **changes: Any) -> dict[str, Any]:
    ms = int(end.timestamp() * 1000)
    return {
        "eventType": "CPLM_GATE_RESULT",
        "loop_id": LOOP.loop_id,
        "window_kind": "12h",
        "windowStartMs": ms - 12 * 3600_000,
        "windowEndMs": ms,
        "purpose": "LIVE",
        "diagnosis": "CONFIRMED_OSCILLATION",
        "severity": "HIGH",
        "confidence": 0.92,
        "auto_pct": 1.0,
        "manual_pct": 0.0,
        "saturation_pct": 0.0,
        "triangularity": 0.49,
        "gate3_status": "PASS",
        "gate4_status": "PASS",
        "hypotheses": {"STICTION": {"score": 0.72, "state": "QUALIFIED", "disqualifiers": []}},
        "a_field_of_a_later_version": {"x": 1},
        **changes,
    }


def _send(db: Database, body: dict[str, Any], topic: str = "", now: datetime = END) -> Outcome:
    if not topic and "loop_id" in body:
        topic = f"traverse/cpa/v1/t/S1/loops/{body['loop_id']}/results/12h"
    with db.session() as s:
        return handle_message(s, topic, json.dumps(body), now)


def _loop(db: Database, now: datetime = END) -> LoopView:
    with db.session() as s:
        (view,) = list_loops(s, {LOOP}, now - timedelta(days=7), now)
    return view


def _state(sequence: int, at: datetime, *active: str, **changes: Any) -> dict[str, Any]:
    """`active`: diagnostics as flag:id."""
    diagnostics = [
        {
            "diagnostic_id": name,
            "native_code": "40",
            "message": f"text of {name}",
            "flags": [flag],
            "affected_variable_ids": [],
            "measurement_impact": "DEGRADED",
            "first_observed_at": at.isoformat(),
            "cause": "",
            "remedy": "",
            "source_record_ref": "x",
        }
        for flag, name in (a.split(":") for a in active)
    ]
    return {
        "schema_version": "1.0",
        "message_kind": "STATE_SNAPSHOT",
        "tenant_id": "t",
        "site_id": "S1",
        "producer_id": "p",
        "producer_epoch": 1,
        "sequence": sequence,
        "source_id": "src",
        "device_id": DEVICE.device_id,
        "observed_at": at.isoformat(),
        "verified_at": at.isoformat(),
        "state_complete": True,
        "scan_interval_s": 10800,
        "state": {
            "active_flags": [a.split(":")[0] for a in active],
            "native_status": "",
            "collection_state": "VERIFIED",
            "measurement_impact": "VALID",
            "diagnostics": diagnostics,
        },
        **changes,
    }


def _instrument(db: Database, now: datetime = END) -> InstrumentView:
    with db.session() as s:
        (view,) = list_instruments(s, ONLY, now - timedelta(days=7), now)
    return view


# ------------------------------------------------------------------ loop results


def test_the_valve_is_judged_by_its_own_hypothesis(db: Database) -> None:
    assert _send(db, _result()) is Outcome.STORED
    (latest,) = _loop(db).results
    assert latest.diagnosis == "CONFIRMED_OSCILLATION"  # the cause with the highest score
    assert (latest.stiction_state, latest.stiction_score) == ("QUALIFIED", 0.72)
    assert (latest.grade, latest.control_mode) == ("FINDING", "AUTO")


def test_a_window_that_was_not_judged_is_not_healthy(db: Database) -> None:
    """Its scores are 0 and its figures null: neither may be read as a good value."""
    _send(
        db,
        _result(diagnosis="EXCLUDED_MODE", confidence=0, auto_pct=0.2, manual_pct=0.8, rmse=None),
    )
    (latest,) = _loop(db).results
    assert (latest.grade, latest.control_mode) == ("NOT_ASSESSABLE", "MANUAL")
    assert latest.stiction_score is None
    assert latest.figures["rmse"] is None


NO_CALL = {"diagnosis": "NO_CALL", "hypotheses": {"STICTION": {"score": 0, "state": "NO_EVIDENCE"}}}


@pytest.mark.parametrize(
    ("changes", "grade"),
    [
        (NO_CALL, "ACCEPTABLE"),
        ({**NO_CALL, "auto_pct": 0.8}, "NO_FAULT_LIMITED"),
        ({**NO_CALL, "saturation_pct": None}, "NO_FAULT_LIMITED"),
        ({"diagnosis": "NO_CALL"}, "SYMPTOM_ONLY"),  # sticking is judged by its hypothesis
        ({**NO_CALL, "diagnosis": "TUNING_SLUGGISH"}, "NO_FAULT_LIMITED"),  # an unknown verdict
        ({**NO_CALL, "diagnosis": ""}, "NO_FAULT_LIMITED"),
        ({"diagnosis": "CLASSIFIED_OSCILLATION"}, "SYMPTOM_ONLY"),
        ({"diagnosis": "INSUFFICIENT_DATA"}, "NOT_ASSESSABLE"),
    ],
)
def test_the_grade_follows_from_the_result(
    db: Database, changes: dict[str, Any], grade: str
) -> None:
    _send(db, _result(**changes))
    assert _loop(db).results[-1].grade == grade


def test_a_recalculated_result_stays_and_a_late_live_one_replaces_a_live_one(db: Database) -> None:
    _send(db, _result())
    _send(db, _result(confidence=0.80))
    assert _loop(db).results[0].confidence == 0.80
    _send(db, _result(purpose="BACKFILL", confidence=0.70))
    assert _send(db, _result(confidence=0.99)) is Outcome.OLDER
    (only,) = _loop(db).results
    assert (only.confidence, only.recalculated) == (0.70, True)


def test_other_windows_and_trials_are_not_kept(db: Database) -> None:
    quarter = END + timedelta(minutes=15)
    for other in (
        _result(window_kind="24h"),
        _result(end=quarter),
        _result(purpose="EVALUATE"),
    ):
        assert _send(db, other) is Outcome.IGNORED


def test_an_old_result_is_shown_as_stale(db: Database) -> None:
    _send(db, _result())
    assert not _loop(db, END + timedelta(hours=2)).stale
    much_later = _loop(db, END + timedelta(days=30))
    assert much_later.stale
    assert len(much_later.results) == 1


@pytest.mark.parametrize(
    ("body", "topic", "reason"),
    [
        ([1], "", "not a JSON object"),
        ({"eventType": "OTHER"}, "", "unknown kind"),
        (_result(confidence=7), "", "confidence"),
        (_result(), "traverse/cpa/v1/t/S1/loops/OTHER/results/12h", "the topic names OTHER"),
        (_result(pmp_ext={"site_id": "S2"}), "traverse/cpa/v1/t/S1/loops/PIC-1002/x", "site S1"),
        (_result(), "elsewhere", "names the site"),
        (_state(1, END.replace(tzinfo=None)), "", "timezone"),
        (_state(1, END.replace(year=1899)), "", "before 1970"),
    ],
)
def test_what_cannot_be_used_is_refused_with_its_reason(
    db: Database, body: Any, topic: str, reason: str
) -> None:
    with db.session() as s, pytest.raises(MessageError, match=reason):
        handle_message(s, topic, json.dumps(body), END)


# ------------------------------------------------------------------ instruments


def test_a_condition_starts_is_replaced_and_ends(db: Database) -> None:
    t = [END - timedelta(hours=h) for h in (6, 4, 2, 0)]
    _send(db, _state(1, t[0], "F:bad-signal"))
    assert _instrument(db).status is InstrumentStatus.FAILURE
    _send(db, _state(2, t[1], "C:calibration"))
    _send(
        db,
        _state(
            3,
            t[2],
            pmp_ext={
                "tag_name": "PT-1002",
                "cleared": [
                    {
                        "diagnostic_id": "calibration",
                        "ended_at": (t[2] - timedelta(minutes=5)).isoformat(),
                        "close_reason": "RETURNED_OK",
                    }
                ],
            },
        ),
    )
    now = _instrument(db)
    assert (now.status, now.tag_name) == (InstrumentStatus.GOOD, "PT-1002")
    assert [(c.status.value, c.started_at, c.ended_at) for c in now.conditions] == [
        ("Function check", t[1], t[2] - timedelta(minutes=5)),
        ("Failure", t[0], t[1]),
    ]


def test_an_older_message_does_not_bring_a_condition_back(db: Database) -> None:
    _send(db, _state(2, END))
    assert _send(db, _state(1, END, "F:old")) is Outcome.OLDER
    assert _send(db, _state(2, END)) is Outcome.OLDER  # delivered twice
    assert _instrument(db).conditions == []
    restarted = _state(1, END, "M:friction", producer_epoch=2)
    assert _send(db, restarted) is Outcome.STORED
    assert _instrument(db).status is InstrumentStatus.MAINTENANCE_REQUIRED


def test_the_most_serious_of_several_flags_is_the_status(db: Database) -> None:
    _send(db, _state(1, END, "M:a", "S:b", "C:c"))
    assert _instrument(db).status is InstrumentStatus.FUNCTION_CHECK


def test_no_flags_is_good_only_when_that_is_known(db: Database) -> None:
    _send(db, _state(1, END, "M:friction"))
    lost = _state(2, END, state_complete=False)
    lost["state"] |= {"collection_state": "OFFLINE", "active_flags": []}
    _send(db, lost)
    view = _instrument(db)
    assert (view.status, view.last_known) == (
        InstrumentStatus.UNKNOWN,
        InstrumentStatus.MAINTENANCE_REQUIRED,
    )
    assert view.conditions[0].ended_at is None
    _send(db, _state(3, END))
    assert _instrument(db).status is InstrumentStatus.GOOD
    late = _instrument(db, END + timedelta(hours=10))  # three intervals have passed
    assert (late.status, late.last_known) == (InstrumentStatus.UNKNOWN, InstrumentStatus.GOOD)


def test_when_the_diagnostic_system_is_gone_nothing_is_known_to_be_good(db: Database) -> None:
    def source(state: str, at: datetime) -> dict[str, Any]:
        return {
            "message_kind": "SOURCE_AVAILABILITY",
            "site_id": "S1",
            "source_id": "src",
            "producer_epoch": 1,
            "published_at": at.isoformat(),
            "state": state,
            "since": at.isoformat(),
        }

    _send(db, _state(1, END))
    _send(db, source("ONLINE", END))
    will = source("OFFLINE", END - timedelta(days=1))  # written when the producer connected
    assert _send(db, will) is Outcome.STORED
    assert _instrument(db).status is InstrumentStatus.UNKNOWN
    _send(db, source("ONLINE", END + timedelta(minutes=1)))
    assert _instrument(db).status is InstrumentStatus.GOOD


# ------------------------------------------------------------------ instruments by changes


def _change(kind: str, at: datetime, **data: Any) -> dict[str, Any]:
    named = {"opened": "started_at", "closed": "ended_at", "health": "last_diagnostic_ts"}[kind]
    more = {"opened": {"ne107_category": "F", "severity": 5, "fault_code": "50"}}.get(kind, {})
    if kind != "health":
        more |= {"episode_id": "e-1", "tag_name": "PT-1002"}
    event = {"opened": "EPISODE_OPENED", "closed": "EPISODE_CLOSED"}
    return {
        "eventType": event.get(kind, "DEVICE_HEALTH_CHANGED"),
        "timestamp": at.isoformat(),
        "data": {
            "device_id": DEVICE.device_id,
            "source_system": "AMS",
            named: at.isoformat(),
            **more,
            **data,
        },
    }


T = [END - timedelta(days=d) for d in (4, 3, 2, 1)]
WEEK = [
    _change("health", T[0], new_health="GOOD"),
    _change("opened", T[1]),
    _change("health", T[1], new_health="FAILURE"),
    _change("closed", T[2], close_reason="SUPERSEDED", duration_seconds=86400),
    _change("opened", T[2], episode_id="e-2", ne107_category="C", severity=3, fault_code="40"),
    _change("health", T[2], new_health="CHECK_FUNCTION"),
    _change("closed", T[3], episode_id="e-2", close_reason="RETURNED_OK", duration_seconds=86400),
    _change("health", T[3], new_health="GOOD"),
]


def _tell(db: Database, body: dict[str, Any]) -> Outcome:
    with db.session() as s:
        return handle_message(s, "domain.instrument", json.dumps(body), END, site="S1")


@pytest.mark.parametrize("order", ["as sent", "backwards", "by topic", "twice"])
def test_changes_give_one_history_in_whatever_order_they_come(db: Database, order: str) -> None:
    messages = {
        "as sent": WEEK,
        "backwards": WEEK[::-1],
        "by topic": sorted(WEEK, key=lambda m: m["eventType"]),
        "twice": WEEK + WEEK,
    }[order]
    for m in messages:
        _tell(db, m)
    view = _instrument(db)
    assert (view.status, view.changes_only, view.verified_at) == (
        InstrumentStatus.GOOD,
        True,
        T[3],
    )
    assert view.tag_name == "PT-1002"
    assert [(c.status.value, c.started_at, c.ended_at, c.source) for c in view.conditions] == [
        ("Function check", T[2], T[3], "AMS"),
        ("Failure", T[1], T[2], "AMS"),
    ]


def test_a_condition_holds_until_its_end_is_reported(db: Database) -> None:
    for m in WEEK[:3]:
        _tell(db, m)
    much_later = _instrument(db, END + timedelta(days=5))
    assert much_later.status is InstrumentStatus.FAILURE
    assert much_later.verified_at == T[1]  # the time of the last report
    # The end was missed, but the instrument is reported good.
    _tell(db, _change("health", T[3], new_health="GOOD"))
    (only,) = _instrument(db).conditions
    assert only.ended_at == T[3]


def test_an_old_report_does_not_change_the_state(db: Database) -> None:
    for m in WEEK:
        _tell(db, m)
    assert _tell(db, WEEK[2]) is Outcome.OLDER
    assert _tell(db, WEEK[1]) is Outcome.OLDER
    assert _instrument(db).status is InstrumentStatus.GOOD


def test_the_whole_state_replaces_reported_changes(db: Database) -> None:
    _tell(db, WEEK[1])
    _send(db, _state(1, END, "M:friction"))
    assert _tell(db, _change("health", END, new_health="GOOD")) is Outcome.IGNORED
    view = _instrument(db)
    assert (view.status, view.changes_only) == (InstrumentStatus.MAINTENANCE_REQUIRED, False)


def test_a_message_without_a_site_needs_the_configured_one(db: Database) -> None:
    with db.session() as s, pytest.raises(MessageError, match="names the site"):
        handle_message(s, "domain.instrument", json.dumps(WEEK[0]), END)


# ------------------------------------------------------------------ equipment, test data


def test_the_test_data_tells_the_story_of_the_valves(db: Database) -> None:
    fleet = VALVES[:3]
    links = valve_links(fleet[0])
    messages = valve_messages(fleet, END, 60, 1)
    with db.session() as s:
        sync_library(s)
        register_valves(s, Actor.system(), fleet)
    load_loop_results(db, fleet, messages, END)
    with db.session() as s:
        asset = get_asset(s, fleet[0].asset)
        assert suggested_loops(s, asset.id) == {LoopKey("TEST", fleet[0].device)}
        assert suggested_instruments(s, suggested_loops(s, asset.id)) == links.instruments
        assert links_of(s, asset.id) == links
        (loop,) = list_loops(s, links.loops, END - timedelta(days=60), END)
        instruments = list_instruments(s, links, END - timedelta(days=60), END)
    sticking = [r for r in loop.results if r.stiction_state == "QUALIFIED"]
    assert sticking
    assert loop.results[0].grade == "ACCEPTABLE"
    assert loop.results[-1].grade == "ACCEPTABLE"  # repaired
    assert [i.tag_name for i in instruments] == ["FT3110", "FV3110"]
    friction = instruments[1].conditions[0]
    assert friction.status is InstrumentStatus.MAINTENANCE_REQUIRED
    assert friction.ended_at is not None
    # The positioner notices what the loop shows, and not before.
    assert friction.started_at > sticking[0].window_end


def test_only_loops_that_reported_can_be_linked(db: Database) -> None:
    with db.session() as s:
        sync_library(s)
        register_valves(s, Actor.system(), VALVES[:1])
        asset = get_asset(s, VALVES[0].asset)
        with pytest.raises(LoopError, match="No result has arrived"):
            set_links(s, Actor.system(), asset.id, Links(frozenset({LOOP})))


# ------------------------------------------------------------------ Kafka


@pytest.fixture
def cluster() -> tuple[str, Producer]:
    """The broker that the Kafka client library brings for tests."""
    producer = Producer({"test.mock.num.brokers": 1, "bootstrap.servers": "ignored"})
    (broker,) = producer.list_topics(timeout=10).brokers.values()
    return f"{broker.host}:{broker.port}", producer


def _read(db: Database, servers: str, until: Callable[[], bool], store: Store) -> None:
    reader = KafkaReader(db, KafkaConfig(servers, ("results",), "pmp-test"), store)
    thread = threading.Thread(target=reader.run)
    thread.start()
    try:
        deadline = time.monotonic() + 40
        while not until():
            assert time.monotonic() < deadline, "the messages did not arrive"
            time.sleep(0.2)
    finally:
        reader.stop()
        thread.join(timeout=20)
    assert not thread.is_alive()


class _Message:
    def __init__(self, body: dict[str, Any]) -> None:
        self.body = json.dumps(body).encode()

    def topic(self) -> str:
        return "results"

    def value(self) -> bytes:
        return self.body


@pytest.mark.parametrize(
    ("bad", "stored"),
    [
        ({"rmse": float("nan")}, True),  # no figure
        ({"pmp_ext": {"valve_id": "V" * 500}}, False),
        ({"recommendation": "a\x00b"}, False),
    ],
)
def test_no_message_can_stop_the_reader(db: Database, bad: dict[str, Any], stored: bool) -> None:
    store = partial(handle_message, site="S1")
    reader = KafkaReader(db, KafkaConfig("x", ("results",), "g"), store)
    group = [_Message(_result(**bad)), _Message(_result(loop_id="NEXT"))]
    reader._keep(cast(Any, group))
    with db.session() as s:
        loops = set(s.scalars(text("SELECT loop_id FROM loop_result")))
        refused = s.execute(text("SELECT reason, detail FROM reject_log")).all()
    assert loops == ({LOOP.loop_id, "NEXT"} if stored else {"NEXT"})
    assert len(refused) == (0 if stored else 1)


def test_the_reader_stores_refuses_and_goes_on_where_it_stopped(
    db: Database, cluster: tuple[str, Producer]
) -> None:
    servers, producer = cluster
    seen: list[bytes] = []
    failures = iter([True])

    def store(session: Session, topic: str, payload: bytes, now: datetime) -> object:
        if payload == b"last" and next(failures, False):
            # the whole group is tried again
            raise OperationalError("insert", {}, Exception("server closed the connection"))
        if payload == b"nonsense":
            raise MessageError("not JSON")
        seen.append(payload)
        return None

    for value in (b"first", b"nonsense", b"last"):
        producer.produce("results", value)
    producer.flush(10)
    _read(db, servers, lambda: b"last" in seen, store)
    with db.session() as s:
        row = s.execute(text("SELECT transport, source, detail FROM reject_log")).one()
        state = get_transport(s, KAFKA_TRANSPORT)
    assert tuple(row) == ("kafka", "results", "not JSON")
    assert state is not None
    assert not state.connected  # stopped
    assert state.last_message_at is not None

    # Committed only for what is stored or refused, and by then for all of it: a new start goes
    # on after it. (A second reader is not started here: the test broker waits long for it.)
    group = Consumer({"bootstrap.servers": servers, "group.id": "pmp-test"})
    partitions = group.list_topics("results", timeout=10).topics["results"].partitions
    committed = group.committed([TopicPartition("results", p) for p in partitions], timeout=10)
    group.close()
    assert sum(max(p.offset, 0) for p in committed) == 3
