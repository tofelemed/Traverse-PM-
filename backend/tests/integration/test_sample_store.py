"""Both places samples can be kept give the same answers (ADR-0001). The IoTDB half needs
PMP_TEST_IOTDB_URL; the pipeline runs it against the version used in production."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from pmp.core import Database, JsonClient, TimeSeriesError, TimeSeriesStore, series_of
from pmp.ingestion import Quality, SampleRow, TagCoverage
from pmp.ingestion.rollup import keep_rollup, refresh_rollup
from pmp.ingestion.store import IotdbSamples, PostgresSamples, SampleStore

pytestmark = pytest.mark.integration
T0 = datetime(2026, 9, 1, tzinfo=UTC)
MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)
G, U, B = Quality.GOOD, Quality.UNCERTAIN, Quality.BAD


@pytest.fixture(params=["timescaledb", "iotdb"])
def store(request: pytest.FixtureRequest, clean_ingestion: Database) -> Iterator[SampleStore]:
    if request.param == "timescaledb":
        with Session(clean_ingestion.engine) as session:  # not begun, so a test can commit
            yield PostgresSamples(session)
        return
    with clean_ingestion.session() as session:
        series = series_of(session)
        if series is None:
            pytest.skip("needs an IoTDB server: PMP_TEST_IOTDB_URL")
        yield IotdbSamples(series)


@pytest.fixture
def refresh(store: SampleStore, clean_ingestion: Database) -> Callable[[datetime, datetime], None]:
    """Bring the roll-up up to date, as after a history import."""

    def run(start: datetime, end: datetime) -> None:
        if isinstance(store, PostgresSamples):
            store.session.commit()  # the roll-up is calculated on another connection
        refresh_rollup(clean_ingestion, start, end)

    return run


def _row(tag: int, ts: datetime, value: float = 1.0, quality: Quality = G) -> SampleRow:
    return SampleRow(tag, ts, value, quality, None)


def _frame(rows: list[tuple[int, datetime, float]]) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=["tag_id", "ts", "value"])
    codes = pd.array([None] * len(rows), dtype="Int64")
    return frame.assign(quality=0, quality_code=codes)


def test_a_period_starts_included_and_ends_excluded(store: SampleStore) -> None:
    store.write([_row(1, T0 + i * MINUTE, i / 3, [G, U, B][i % 3]) for i in range(5)])
    assert store.read(1, T0 + MINUTE, T0 + 3 * MINUTE) == [
        (T0 + MINUTE, 1 / 3, U),
        (T0 + 2 * MINUTE, 2 / 3, B),
    ]
    edge = timedelta(microseconds=1)
    assert len(store.read(1, T0 + edge, T0 + 2 * MINUTE + edge)) == 2
    assert store.read(2, T0, T0 + HOUR) == []


def test_writing_again_replaces_and_the_last_of_two_wins(store: SampleStore) -> None:
    store.write([_row(1, T0, 1.0)])
    store.write([_row(1, T0, 2.0, B)])
    assert store.read(1, T0, T0 + HOUR) == [(T0, 2.0, B)]
    store.write([_row(1, T0, 3.0), _row(1, T0 + MINUTE, 4.0)], overwrite=False)
    assert [v for _, v, _ in store.read(1, T0, T0 + HOUR)] == [2.0, 4.0]


def test_an_import_counts_new_and_existing_rows(store: SampleStore) -> None:
    store.write([_row(1, T0, 1.0), _row(2, T0 + MINUTE, 1.0)])
    frame = _frame([(1, T0, 9.0), (1, T0 + MINUTE, 9.0), (2, T0, 9.0), (2, T0 + MINUTE, 9.0)])
    assert store.existing(frame) == 2
    assert store.total(None) == 2  # looking writes nothing
    assert store.write_frame(frame, overwrite=False) == (2, 2)
    assert [v for _, v, _ in store.read(1, T0, T0 + HOUR)] == [1.0, 9.0]
    assert store.write_frame(frame, overwrite=True) == (0, 4)
    assert [v for _, v, _ in store.read(1, T0, T0 + HOUR)] == [9.0, 9.0]


@pytest.mark.parametrize("limit", [1, 3])
def test_the_last_samples_of_tags_with_different_rates(store: SampleStore, limit: int) -> None:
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


def test_counts_and_what_has_history(store: SampleStore) -> None:
    assert (store.newest(), store.total(None), store.counts(T0)) == (None, 0, {})
    store.write([_row(1, T0 + i * MINUTE) for i in range(4)] + [_row(2, T0)])
    assert store.counts(T0) == {1: 4, 2: 1}
    assert store.counts(T0 + MINUTE, T0 + 2 * MINUTE) == {1: 2}
    assert (store.total(None), store.total([1]), store.total([2, 3])) == (5, 4, 1)
    assert store.with_history([1, 2, 3]) == {1, 2}
    assert store.newest() == T0 + 3 * MINUTE


def test_trend_and_coverage_come_from_whole_hours(
    store: SampleStore, refresh: Callable[[datetime, datetime], None]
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
    refresh(T0, T0 + 9 * HOUR)
    assert store.coverage() == [TagCoverage(1, T0, T0 + 9 * HOUR, 93, 1)]
    assert store.trend(1, T0, T0 + 4 * HOUR, 1) == [(T0 + h * HOUR, hours[h][0]) for h in (0, 1, 3)]
    (first, second, *_) = store.trend(1, T0, T0 + 9 * HOUR, 2)
    assert first[1] == pytest.approx((60 * 1.0 + 30 * 2.0) / 90)  # weighted by samples
    assert second[1] == 3.0


def test_recalculating_keeps_hours_whose_samples_are_gone(clean_ingestion: Database) -> None:
    """The roll-up is kept for years longer than the samples it came from."""
    with clean_ingestion.session() as session:
        series = series_of(session)
    if series is None:
        pytest.skip("needs an IoTDB server: PMP_TEST_IOTDB_URL")
    store = IotdbSamples(series)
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
            IotdbSamples(away).write([_row(1, T0)])

    with pytest.raises(TimeSeriesError, match="cannot be reached"):
        receive()
    with clean_ingestion.session() as s:
        found = s.scalar(text("SELECT count(*) FROM gateway_source WHERE code = 'gone'"))
    assert found == 0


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
    with clean_ingestion.session() as session:
        if series_of(session) is None:
            assert spans == []  # TimescaleDB does it by itself
            return
    late, recent = timedelta(days=7), timedelta(hours=2)
    assert spans == [late, *[recent] * 6, late, recent]  # the failed round is done again
    # Scores are never late: only what an outage may have left unfinished is looked at again.
    assert others == [late, late, *[recent] * 6]
