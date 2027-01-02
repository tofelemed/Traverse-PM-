"""Samples and their hourly roll-up in IoTDB (ADR-0001)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import pytest
from sqlalchemy import text

from pmp.core import (
    Actor,
    Database,
    JsonClient,
    SeriesRows,
    TimeSeriesError,
    TimeSeriesStore,
)
from pmp.ingestion import Quality, SampleRow, TagCoverage, tag_coverage
from pmp.ingestion.rollup import keep_rollup, refresh_rollup
from pmp.ingestion.service import refresh_coverage
from pmp.ingestion.store import Samples, store_of
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    TagSpec,
    resolve_tag_ids,
    upsert_asset,
    upsert_tag,
)

pytestmark = pytest.mark.integration
T0 = datetime(2026, 9, 1, tzinfo=UTC)
MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)
G, U, B = Quality.GOOD, Quality.UNCERTAIN, Quality.BAD


@pytest.fixture
def store(clean_ingestion: Database) -> Samples:
    with clean_ingestion.session() as session:
        return store_of(session)


def _row(tag: int, ts: datetime, value: float = 1.0, quality: Quality = G) -> SampleRow:
    return SampleRow(tag, ts, value, quality, None)


def _frame(rows: list[tuple[int, datetime, float]]) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=["tag_id", "ts", "value"])
    codes = pd.array([None] * len(rows), dtype="Int64")
    return frame.assign(quality=0, quality_code=codes)


def test_a_period_starts_included_and_ends_excluded(store: Samples) -> None:
    store.write([_row(1, T0 + i * MINUTE, i / 3, [G, U, B][i % 3]) for i in range(5)])
    assert store.read(1, T0 + MINUTE, T0 + 3 * MINUTE) == [
        (T0 + MINUTE, 1 / 3, U),
        (T0 + 2 * MINUTE, 2 / 3, B),
    ]
    edge = timedelta(microseconds=1)
    assert len(store.read(1, T0 + edge, T0 + 2 * MINUTE + edge)) == 2
    assert store.read(2, T0, T0 + HOUR) == []


def test_writing_again_replaces_and_the_last_of_two_wins(store: Samples) -> None:
    store.write([_row(1, T0, 1.0)])
    store.write([_row(1, T0, 2.0, B)])
    assert store.read(1, T0, T0 + HOUR) == [(T0, 2.0, B)]
    store.write([_row(1, T0, 3.0), _row(1, T0 + MINUTE, 4.0)], overwrite=False)
    assert [v for _, v, _ in store.read(1, T0, T0 + HOUR)] == [2.0, 4.0]


def test_an_import_counts_new_and_existing_rows(store: Samples) -> None:
    store.write([_row(1, T0, 1.0), _row(2, T0 + MINUTE, 1.0)])
    frame = _frame([(1, T0, 9.0), (1, T0 + MINUTE, 9.0), (2, T0, 9.0), (2, T0 + MINUTE, 9.0)])
    assert store.existing(frame) == 2
    assert store.total(None) == 2  # looking writes nothing
    assert store.write_frame(frame, overwrite=False) == (2, 2)
    assert [v for _, v, _ in store.read(1, T0, T0 + HOUR)] == [1.0, 9.0]
    assert store.write_frame(frame, overwrite=True) == (0, 4)
    assert [v for _, v, _ in store.read(1, T0, T0 + HOUR)] == [9.0, 9.0]


@pytest.mark.parametrize("limit", [1, 3])
def test_the_last_samples_of_tags_with_different_rates(store: Samples, limit: int) -> None:
    every = {1: timedelta(seconds=1), 2: MINUTE, 3: 10 * MINUTE, 4: timedelta(days=30)}
    for tag, step in every.items():
        store.write([_row(tag, T0 - i * step, float(i)) for i in range(5)])
    store.write([_row(5, T0 - timedelta(days=300), 7.0), _row(1, T0 + MINUTE, 99.0)])
    found = store.last_many([1, 2, 3, 4, 5, 6], T0, limit)
    for tag, step in every.items():
        expected = [(T0 - i * step, float(i), G) for i in reversed(range(limit))]
        assert found[tag] == expected
        assert store.last(tag, T0, limit) == expected
    assert found[5] == [(T0 - timedelta(days=300), 7.0, G)]
    assert found[6] == store.last(6, T0, limit) == []
    beside = store.last_side_by_side([6, 3, 1, 5, 4, 2], T0, limit)  # what the scoring reads
    for tag, points in found.items():
        row = beside.row_of[tag]
        kept = slice(limit - int(beside.count[row]), None)  # the newest in the last column
        ts = [
            (t - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1) for t, *_ in points
        ]
        assert (beside.ts[row, kept] // 1000).tolist() == ts
        assert beside.value[row, kept].tolist() == [v for _, v, _ in points]
        assert beside.quality[row, kept].tolist() == [int(q) for *_, q in points]


def test_the_last_samples_of_silent_and_new_tags_are_read_together(
    store: Samples, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gateway that stops makes all its tags silent: one question for each of them took 7 s
    of every cycle with 5,000 tags."""
    day = timedelta(days=1)
    silent, new, daily = range(1, 31), range(31, 51), range(51, 54)
    rows = [
        _row(t, T0 - day - t * timedelta(seconds=1) - i * step, float(i))
        for t in silent
        for step in [timedelta(seconds=10) if t % 2 else 5 * MINUTE]
        for i in range(8)
    ]
    rows += [_row(t, T0 - i * MINUTE, float(i), U) for t in new for i in range(t % 3 + 1)]
    rows += [_row(t, T0 - i * day, float(i)) for t in daily for i in range(6)]
    store.write(rows)
    tags = [*silent, *new, *daily, 99]
    expected = {t: store.last(t, T0, 5) for t in tags}
    asked: list[str] = []
    query = TimeSeriesStore.query

    def counted(self: TimeSeriesStore, sql: str) -> SeriesRows:
        asked.append(sql)
        return query(self, sql)

    monkeypatch.setattr(TimeSeriesStore, "query", counted)
    assert store.last_many(tags, T0, 5) == expected
    assert len(asked) < 20  # of 54 tags: only what sends rarely is read by itself
    assert [len(expected[t]) for t in (1, 2, 31, 32, 33, 51, 99)] == [5, 5, 2, 3, 1, 5, 0]


def test_counts_and_what_has_history(store: Samples) -> None:
    assert (store.newest(), store.total(None), store.counts(T0)) == (None, 0, {})
    store.write([_row(1, T0 + i * MINUTE) for i in range(4)] + [_row(2, T0)])
    assert store.counts(T0) == {1: 4, 2: 1}
    assert store.counts(T0 + MINUTE, T0 + 2 * MINUTE) == {1: 2}
    assert (store.total(None), store.total([1]), store.total([2, 3])) == (5, 4, 1)
    assert store.with_history([1, 2, 3]) == {1, 2}
    assert store.newest() == T0 + 3 * MINUTE


def test_trend_and_coverage_come_from_whole_hours(
    store: Samples, clean_ingestion: Database
) -> None:
    # hours 0 and 1, hour 3 (one hour empty: no gap), hour 8 (four empty hours: a gap)
    hours = {0: (1.0, 60), 1: (2.0, 30), 3: (3.0, 1), 8: (4.0, 2)}
    store.write(
        [
            _row(1, T0 + h * HOUR + i * MINUTE, value)
            for h, (value, n) in hours.items()
            for i in range(n)
        ]
    )
    refresh_rollup(clean_ingestion, T0, T0 + 9 * HOUR)
    assert store.coverage() == [TagCoverage(1, T0, T0 + 9 * HOUR, 93, 1)]
    assert store.trend(1, T0, T0 + 4 * HOUR, 1) == [(T0 + h * HOUR, hours[h][0]) for h in (0, 1, 3)]
    (first, second, *_) = store.trend(1, T0, T0 + 9 * HOUR, 2)
    assert first[1] == pytest.approx((60 * 1.0 + 30 * 2.0) / 90)  # weighted by samples
    assert second[1] == 3.0


def test_coverage_is_kept_and_a_new_tag_is_counted_at_once(clean_ingestion: Database) -> None:
    actor = Actor.system()
    with clean_ingestion.session() as s:
        upsert_asset(s, actor, AssetSpec("P-1", "Pump", AssetLevel.SITE))
        for name in ("A", "B"):
            upsert_tag(s, actor, TagSpec("gw", name, "P-1", "bar", 0, 9, 60))
        ids = [*resolve_tag_ids(s, "gw", ["A"]).values(), *resolve_tag_ids(s, "gw", ["B"]).values()]
        store = store_of(s)
        store.write([_row(ids[0], T0), _row(ids[0], T0 + MINUTE), _row(999, T0)])
    refresh_rollup(clean_ingestion, T0, T0 + HOUR)
    with clean_ingestion.session() as s:
        refresh_coverage(s)  # the tag 999 is no longer registered
    store.write([_row(ids[0], T0 + 2 * MINUTE), _row(ids[1], T0)])
    refresh_rollup(clean_ingestion, T0, T0 + HOUR)
    with clean_ingestion.session() as s:
        first, second = tag_coverage(s, ids)
        assert (first.tag_id, first.samples) == (ids[0], 2)  # as last counted
        assert (second.tag_id, second.samples) == (ids[1], 1)  # counted now
        assert tag_coverage(s, ids[1:]) == [second]
        refresh_coverage(s)
        assert tag_coverage(s, ids)[0].samples == 3


def test_recalculating_keeps_hours_whose_samples_are_gone(
    store: Samples, clean_ingestion: Database
) -> None:
    """The roll-up is kept for years longer than the samples it came from."""
    series = store.series
    store.write([_row(1, T0), _row(1, T0 + 5 * HOUR)])
    refresh_rollup(clean_ingestion, T0, T0 + 40 * 24 * HOUR)
    series.execute(f"delete from {store.raw}.*.* where time < {series.tick(T0 + HOUR)}")
    refresh_rollup(clean_ingestion, T0, T0 + 5 * HOUR)
    assert store.total(None) == 1
    assert store.trend(1, T0, T0 + 6 * HOUR, 1) == [(T0, 1.0), (T0 + 5 * HOUR, 1.0)]


def test_an_unreachable_store_is_told_apart_and_nothing_is_committed(
    clean_ingestion: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pmp.core.jsonhttp.BACK_OFF_S", 0)
    away = TimeSeriesStore(JsonClient("IoTDB", "http://127.0.0.1:1", allow_http=True), "root.x")

    def receive() -> None:
        with clean_ingestion.session() as s:
            s.execute(text("INSERT INTO gateway_source (code, name) VALUES ('gone', 'gone')"))
            Samples(away).write([_row(1, T0)])

    with pytest.raises(TimeSeriesError, match="cannot be reached"):
        receive()
    with clean_ingestion.session() as s:
        found = s.scalar(text("SELECT count(*) FROM gateway_source WHERE code = 'gone'"))
    assert found == 0


def test_a_new_database_takes_values_at_once(
    store: Samples, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a place to keep them yet, IoTDB refuses the first values (error 305)."""
    new = TimeSeriesStore(store.series.client, f"{store.series.database}_new")
    write, refusals = new.insert, iter([TimeSeriesError("IoTDB answered 305")])

    def refused_once(*args: Any) -> None:
        for refusal in refusals:
            raise refusal
        write(*args)

    monkeypatch.setattr(new, "insert", refused_once)
    monkeypatch.setattr("pmp.core.timeseries.time.sleep", lambda _: None)
    try:
        new.prepare()
        Samples(new).write([_row(1, T0)])
        assert new.query(f"count timeseries {new.database}.first_value.**").columns == {
            "count(timeseries)": [0]
        }
        new.prepare()  # it is there: nothing is written to try it
    finally:
        new.execute(f"delete database {new.database}")


def test_an_account_with_rights_on_the_one_database_is_enough(store: Samples) -> None:
    """What docs/security-asvs-l1.md advises for a server that the plant has already."""
    root, name = store.series, f"{store.series.database.removeprefix('root.')}_user"
    root.execute(f"create user {name} 'only-one-1'")
    try:
        root.execute(f"grant READ, WRITE on {root.database}.** to user {name}")
        client = JsonClient(
            "IoTDB", root.client.base, username=name, password="only-one-1", allow_http=True
        )
        mine = TimeSeriesStore(client, root.database)
        mine.prepare()
        assert root.database in mine.check()
        Samples(mine).write([_row(1, T0), _row(2, T0)])
        assert [v for _, v, _ in Samples(mine).read(1, T0, T0 + MINUTE)] == [1.0]
        mine.execute(f"delete timeseries {root.database}.**")
        with pytest.raises(TimeSeriesError, match="803"):
            TimeSeriesStore(client, f"{root.database}_other").prepare()
        with pytest.raises(TimeSeriesError, match="803"):
            mine.execute(f"delete database {root.database}")
    finally:
        root.execute(f"drop user {name}")


def test_the_worker_keeps_the_roll_up_and_goes_on_after_an_outage(
    clean_ingestion: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    spans: list[timedelta] = []

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            if len(spans) >= 9:
                self.set()
            return self.is_set()

    def refresh(_db: Database, start: datetime, end: datetime) -> None:
        spans.append(end - start)
        if len(spans) == 2:
            raise TimeSeriesError("IoTDB cannot be reached")

    others: list[timedelta] = []
    monkeypatch.setattr("pmp.ingestion.rollup.refresh_rollup", refresh)
    keep_rollup(
        clean_ingestion,
        timedelta(days=7),
        Stop(),
        [lambda _db, start, end: others.append(end - start)],
    )
    late, recent = timedelta(days=7), timedelta(hours=2)
    assert spans == [late, *[recent] * 6, late, recent]  # the failed round is done again
    # Scores are never late: only what an outage may have left unfinished is looked at again.
    assert others == [late, late, *[recent] * 6]
