"""Scores, sensor outputs and their hourly roll-ups in IoTDB (ADR-0001)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from sqlalchemy import text

from pmp.core import Database, RetainedTable, apply_retention
from pmp.scoring.scheduler import SCORE_TABLES
from pmp.scoring.series import SeriesScores, refresh_scores, score_store
from pmp.scoring.store import (
    OutputRecord,
    ScoreRecord,
    StatusRun,
    UnusedRun,
)
from tests.integration.conftest import clear_scores

pytestmark = pytest.mark.integration
T0 = datetime(2026, 9, 1, tzinfo=UTC)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
MODEL, V1, V2 = 7, 70, 71
STOPPED = 'Required sensor not usable: it\'s "T1"'


@pytest.fixture
def store(clean_models: Database) -> Iterator[SeriesScores]:
    with clean_models.session() as session:
        clear_scores(session)
        yield score_store(session)


@pytest.fixture
def refresh(clean_models: Database) -> Callable[..., None]:
    return partial(refresh_scores, clean_models)


def _output(tag: int, value: float | None, rule: str | None = None) -> OutputRecord:
    status = "Good" if rule is None else "Failure"
    z = None if value is None else value / 10
    return OutputRecord(tag, value, value, 0.5, 0.1, z, None, status, rule, rule is None)


def _score(ts: datetime, di: float | None = 1.0, version: int = V1) -> ScoreRecord:
    return ScoreRecord(
        MODEL,
        version,
        ts,
        "Running",
        "Healthy",
        di,
        None if di is None else 100 - di,
        1.0,
        None,
        None,
        (_output(1, di), _output(2, None if di is None else -di)),
    )


def _stopped(ts: datetime, reason: str | None = STOPPED) -> ScoreRecord:
    return replace(
        _score(ts, None),
        status="Insufficient data",
        band="Unknown",
        reason=reason,
        outputs=(_output(1, None, "stale"), _output(2, 3.0)),
    )


def _fill(store: SeriesScores, records: list[ScoreRecord]) -> int:
    first, last = min(r.ts for r in records), max(r.ts for r in records)
    model, version = records[0].model_id, records[0].version_id
    return store.replace(model, version, first, last + MINUTE, records)


def test_a_cycle_reads_back_as_written(store: SeriesScores) -> None:
    record, stopped = _score(T0, 4.0), _stopped(T0 + MINUTE)
    assert store.add(record)
    assert store.add(stopped)
    assert store.outputs_at(V1, T0) == list(record.outputs)
    assert store.outputs_at(V1, T0 + MINUTE) == list(stopped.outputs)
    assert store.outputs_at(V2, T0) == []
    wanted = [(MODEL, V1, T0), (MODEL, V1, T0 + MINUTE), (MODEL, V2, T0)]
    assert store.scores_at(wanted) == {
        (V1, T0): ("Healthy", 4.0, 96.0),
        (V1, T0 + MINUTE): ("Unknown", None, None),
    }
    assert store.scores_at([]) == {}


def test_replacing_leaves_nothing_of_what_was_there(store: SeriesScores) -> None:
    """A value that was there must not show through where the new cycle has none."""
    _fill(store, [_score(T0 + i * MINUTE, float(i)) for i in range(5)])
    new = [replace(_stopped(T0 + i * MINUTE), outputs=()) for i in (1, 2)]
    assert store.replace(MODEL, V1, T0 + MINUTE, T0 + 3 * MINUTE, new) == 2
    rows = store.score_rows(MODEL, V1, T0, T0 + HOUR, None, False)
    assert [r["di"] for r in rows] == [0.0, None, None, 3.0, 4.0]
    assert [r["health"] for r in rows] == [100.0, None, None, 97.0, 96.0]
    assert store.outputs_at(V1, T0 + MINUTE) == []
    assert store.replace(MODEL, V1, T0, T0 + DAY, []) == 5
    assert store.replace(MODEL, V1, T0, T0 + DAY, []) == 0
    assert store.latest_cycle(V1, None, False) is None


def test_a_cycle_whose_transaction_failed_is_stored_again(store: SeriesScores) -> None:
    """IoTDB is written before the transaction, so the failed attempt is still there: the
    second must replace all of it, also where it has no value."""
    kept = _score(T0, 4.0)
    assert store.add(kept)
    second = replace(_stopped(T0), outputs=(_output(1, None, "stale"),))
    assert store.is_new(MODEL, V1, T0)  # no runtime status says that it was completed
    assert store.add(second)
    assert store.scores_at([(MODEL, V1, T0)]) == {(V1, T0): ("Unknown", None, None)}
    assert store.outputs_at(V1, T0) == list(second.outputs)


def test_trends_join_the_versions_of_a_model(store: SeriesScores) -> None:
    _fill(store, [_score(T0 + i * MINUTE, float(i)) for i in range(10)])
    _fill(store, [_score(T0 + i * MINUTE, 100.0 + i, V2) for i in range(10, 20)])
    both = store.score_rows(MODEL, None, T0, T0 + HOUR, None, False)
    assert [r["ts"] for r in both] == [T0 + i * MINUTE for i in range(20)]
    assert len(store.score_rows(MODEL, V2, T0, T0 + HOUR, None, False)) == 10
    assert store.score_rows(MODEL + 1, None, T0, T0 + HOUR, None, False) == []

    buckets = store.score_rows(MODEL, None, T0, T0 + HOUR, 15 * 60, False)
    assert buckets == [
        {"ts": T0, "di_min": 0, "di_max": 114, "health_min": -14, "health_max": 100},
        {
            "ts": T0 + 15 * MINUTE,
            "di_min": 115,
            "di_max": 119,
            "health_min": -19,
            "health_max": -15,
        },
    ]
    outputs = store.output_rows([V1, V2], [1, 2, 3], T0, T0 + HOUR, 15 * 60, False)
    assert [(r["actual_min"], r["actual_max"]) for r in outputs[2]] == [(-114, 0), (-119, -115)]
    assert outputs[3] == []
    raw = store.output_rows([V1, V2], [1], T0, T0 + HOUR, None, False)
    assert [r["actual"] for r in raw[1]] == [*range(10), *range(110, 120)]


def test_a_bucket_without_a_value_is_kept_and_one_without_a_cycle_is_not(
    store: SeriesScores,
) -> None:
    _fill(store, [_score(T0), _stopped(T0 + 10 * MINUTE), _score(T0 + 30 * MINUTE)])
    rows = store.score_rows(MODEL, V1, T0, T0 + HOUR, 600, False)
    assert [(r["ts"], r["di_max"]) for r in rows] == [
        (T0, 1.0),
        (T0 + 10 * MINUTE, None),
        (T0 + 30 * MINUTE, 1.0),
    ]


def test_the_hourly_roll_up_agrees_and_follows_a_replacement(
    store: SeriesScores, refresh: Callable[..., None]
) -> None:
    _fill(store, [_score(T0 + i * 10 * MINUTE, float(i)) for i in range(12)])
    refresh(T0, T0 + 2 * HOUR)

    def extremes(hourly: bool) -> list[tuple[object, ...]]:
        rows = store.score_rows(MODEL, None, T0, T0 + DAY, 3600, hourly)
        outputs = store.output_rows([V1], [2], T0, T0 + DAY, 3600, hourly)[2]
        return [
            (r["ts"], r["di_min"], r["di_max"], o["actual_min"], o["actual_max"])
            for r, o in zip(rows, outputs, strict=True)
        ]

    assert extremes(True) == extremes(False)
    assert extremes(True) == [(T0, 0, 5, -5, 0), (T0 + HOUR, 6, 11, -11, -6)]

    # The first hour now has no value at all: none of the old ones may stay in its roll-up.
    stopped = [replace(_stopped(T0), outputs=(_output(2, None, "stale"),))]
    store.replace(MODEL, V1, T0, T0 + HOUR, stopped)
    refresh(T0, T0 + HOUR, (MODEL, V1))
    assert extremes(True) == extremes(False)
    assert extremes(True)[0] == (T0, None, None, None, None)


def test_status_runs_end_at_a_change_a_running_cycle_or_a_pause(store: SeriesScores) -> None:
    def at(minute: int) -> datetime:
        return T0 + minute * MINUTE

    outside = [replace(_score(at(m)), envelope_flag=True) for m in (0, 1)]
    inside = [replace(_score(at(m)), envelope_flag=False) for m in (2, 5, 9)]
    stopped = [_stopped(at(m)) for m in (3, 4, 6)]  # 5 runs again
    other = [_stopped(at(m), None) for m in (7, 8)]
    late = [_stopped(at(m)) for m in (10, 11, 30, 31)]  # nothing scored from 12 to 29
    _fill(store, [*outside, *inside, *stopped, *other, *late])
    # A new version takes over in the same status, one cycle later.
    _fill(store, [replace(_stopped(at(m)), version_id=V2) for m in (32, 33)])

    runs = store.status_runs(MODEL, None, T0, T0 + HOUR, 120, 500)
    status = "Insufficient data"
    assert runs == [
        StatusRun(at(3), at(4), status, STOPPED, False),
        StatusRun(at(6), at(6), status, STOPPED, False),
        StatusRun(at(7), at(8), status, None, False),
        StatusRun(at(10), at(11), status, STOPPED, False),
        StatusRun(at(30), at(33), status, STOPPED, False),
        StatusRun(at(0), at(1), "Running", None, True),
    ]
    one = store.status_runs(MODEL, V1, at(4), at(31), 120, 2)
    assert [(r.first, r.last) for r in one] == [(at(4), at(4)), (at(6), at(6))]


def test_unused_runs_end_at_a_used_cycle_or_another_reason(store: SeriesScores) -> None:
    rules = [None, "stale", "stale", None, "stale", "range", "range", None, "stale"]
    _fill(
        store,
        [
            replace(_score(T0 + i * MINUTE), outputs=(_output(1, 1.0, rule), _output(2, 1.0)))
            for i, rule in enumerate(rules)
        ],
    )
    later = replace(_score(T0 + 9 * MINUTE, version=V2), outputs=(_output(1, None, "stale"),))
    _fill(store, [later])
    runs = store.unused_runs([V1, V2], [1, 2, 3], T0, T0 + HOUR)
    expected = [(1, 2, "stale"), (4, 4, "stale"), (5, 6, "range"), (8, 9, "stale")]
    assert runs == {
        1: [UnusedRun(T0 + a * MINUTE, T0 + b * MINUTE, "Failure", r) for a, b, r in expected],
        2: [],
        3: [],
    }


def test_values_for_diagnosis_and_forecasts(store: SeriesScores) -> None:
    records = [_score(T0 + i * 5 * MINUTE, float(i)) for i in range(25)]
    records[4] = _stopped(records[4].ts)  # 00:20: no DI, sensor 1 unused, sensor 2 is 3
    _fill(store, records)
    hourly = store.z_history(V1, T0 + MINUTE, T0 + 2 * HOUR, 3600)
    assert hourly == [
        (T0 + HOUR, 1, 1.2, True),
        (T0 + HOUR, 2, -1.2, True),
        (T0 + 2 * HOUR, 1, 2.4, True),
        (T0 + 2 * HOUR, 2, -2.4, True),
    ]
    assert store.z_history(V1, T0 + MINUTE, T0 + 2 * MINUTE, 3600) == []
    # (00:00, 00:30]: the first cycle is left out, the last is included.
    start, end = T0, T0 + 30 * MINUTE
    quarters = [T0, T0 + 15 * MINUTE, T0 + 30 * MINUTE]
    assert store.quarter_hours(V1, "di", None, start, end) == list(
        zip(quarters, [1.5, 4.0, 6.0], strict=True)
    )
    assert store.quarter_hours(V1, "actual", 1, start, end) == list(
        zip(quarters, [1.5, 4.0, 6.0], strict=True)
    )
    assert store.quarter_hours(V1, "di", None, T0 + DAY, T0 + 2 * DAY) == []


def test_the_newest_cycle_and_counts(store: SeriesScores) -> None:
    flags = [True, False, False, True, None, None]
    records = [replace(_score(T0 + i * MINUTE), envelope_flag=flag) for i, flag in enumerate(flags)]
    _fill(store, [*records, _stopped(T0 + 6 * MINUTE)])
    assert store.latest_cycle(V1, None, False) == T0 + 6 * MINUTE
    assert store.latest_cycle(V1, None, True) == T0 + 5 * MINUTE
    assert store.latest_cycle(V1, T0 + 90 * timedelta(seconds=1), False) == T0 + MINUTE
    assert store.latest_cycle(V1, T0 - MINUTE, False) is None
    assert store.latest_cycle(V2, None, True) is None
    assert store.running_cycles(T0 + MINUTE, T0 + HOUR) == {V1: 5}
    assert store.outside_share(V1, T0, T0 + HOUR) == 0.5
    assert store.outside_share(V1, T0, T0 + 2 * MINUTE) == pytest.approx(1 / 3)
    assert store.outside_share(V1, T0 + 4 * MINUTE, T0 + HOUR) is None


def test_running_cycles_from_the_roll_up_are_those_of_the_cycles(
    store: SeriesScores, refresh: Callable[..., None]
) -> None:
    """Whole hours come from the roll-up, the ends and the newest hours from the cycles."""
    step = timedelta(minutes=10)
    for version, every in ((V1, 4), (V2, 7)):
        records = [_score(T0 + i * step, version=version) for i in range(60)]
        stops = [replace(_stopped(r.ts), version_id=version) for r in records[::every]]
        records[::every] = stops
        _fill(store, records)

    def cycles(start: datetime, end: datetime) -> dict[int, int]:
        span = range(60)
        inside = [i for i in span if start <= T0 + i * step < end]
        counts = {v: sum(i % n != 0 for i in inside) for v, n in ((V1, 4), (V2, 7))}
        return {v: n for v, n in counts.items() if n}

    periods = [
        (T0, T0 + 10 * HOUR),
        (T0 + 25 * MINUTE, T0 + 9 * HOUR + 35 * MINUTE),
        (T0 + 5 * MINUTE, T0 + 50 * MINUTE),
        (T0 + 8 * HOUR, T0 + 10 * HOUR),
    ]
    for start, end in periods:
        assert store.running_cycles(start, end) == cycles(start, end), "before any roll-up"
    refresh(T0 + 3 * HOUR, T0 + 7 * HOUR)
    for start, end in periods:
        assert store.running_cycles(start, end) == cycles(start, end), "some hours rolled up"
    store.count_older_hours()
    counted = store._counted_hours()
    assert counted is not None
    assert counted[0] == store.series.tick(T0)
    for start, end in periods:
        assert store.running_cycles(start, end) == cycles(start, end), "the older ones too"


def test_what_a_failed_cycle_left_is_written_over(store: SeriesScores) -> None:
    assert store.left_over(T0) == set()
    _fill(store, [_score(T0, 5.0)])
    _fill(store, [_score(T0 + MINUTE, version=V2)])
    assert store.left_over(T0) == {V1}
    again = replace(_score(T0, 7.0), outputs=(_output(2, 7.0),))
    assert store.add(again, store.left_over(T0))
    ((di, tags),) = [
        (r["di"], [o.tag_id for o in store.outputs_at(V1, T0)])
        for r in store.score_rows(MODEL, None, T0, T0 + MINUTE, None, False)
    ]
    assert (di, tags) == (7.0, [2])


def test_a_detector_without_an_envelope_and_no_data_at_all(store: SeriesScores) -> None:
    """Fields that never held a value, and versions that were never scored."""
    assert store.outside_share(V1, T0, T0 + HOUR) is None
    assert store.status_runs(MODEL, None, T0, T0 + HOUR, 120, 500) == []
    assert store.unused_runs([V1], [1], T0, T0 + HOUR) == {1: []}
    assert store.running_cycles(T0, T0 + HOUR) == {}
    _fill(store, [replace(_stopped(T0), outputs=(_output(1, None, "stale"),))])
    assert store.outside_share(V1, T0, T0 + HOUR) is None
    assert store.latest_cycle(V1, None, True) is None
    assert store.quarter_hours(V1, "di", None, T0 - HOUR, T0 + HOUR) == []
    assert store.score_rows(MODEL, None, T0, T0 + HOUR, None, False) == [
        {"ts": T0, "di": None, "health": None}
    ]


def test_expired_cycles_go_and_their_roll_ups_stay(
    store: SeriesScores, refresh: Callable[..., None], clean_models: Database
) -> None:
    now = T0 + 800 * DAY  # scores are kept two years, roll-ups five
    _fill(store, [_score(T0), _score(now - HOUR)])
    refresh(T0, T0 + HOUR)
    tables: tuple[RetainedTable, ...] = SCORE_TABLES
    with clean_models.session() as s:
        apply_retention(s, now, 24, (), scores=tables)
        # This run lies in the future: it would keep other tests' retention from being due.
        s.execute(text("DELETE FROM retention_policy"))
    raw = store.score_rows(MODEL, None, T0, now, None, False)
    assert [r["ts"] for r in raw] == [now - HOUR]
    hourly = store.score_rows(MODEL, None, T0, now, 86400, True)
    assert hourly[0]["ts"] == T0
