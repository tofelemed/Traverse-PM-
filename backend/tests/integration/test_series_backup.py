"""The time series in IoTDB are copied and come back the same (ADR-0001, NFR-REL-03). Needs
PMP_TEST_IOTDB_URL; the pipeline runs it against the version used in production."""

from __future__ import annotations

import fcntl
import os
import shutil
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from pmp.core import (
    BackupError,
    BackupResult,
    Database,
    last_backup,
    restore,
    restore_series,
    run_backup,
    series_of,
)
from pmp.core.timeseries import TimeSeriesStore
from pmp.scoring import RETAINED_TABLES
from pmp.scoring.series import refresh_scores
from pmp.scoring.store import OutputRecord, ScoreRecord
from tests.integration.conftest import ADMIN_URL
from tests.integration.stored import store_scores

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("pg_dump") is None, reason="no PostgreSQL client tools"),
]
T0 = datetime(2026, 9, 1, 22, tzinfo=UTC)
NOW = datetime(2026, 9, 20, 2, 30, tzinfo=UTC)
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
SAMPLE = [("value", "DOUBLE"), ("quality", "INT32"), ("code", "INT64")]
BRANCHES = ("sample", "score", "score_1h", "sensor_output", "sensor_output_1h")


@pytest.fixture
def series(clean_models: Database) -> TimeSeriesStore:
    with clean_models.session() as session:
        found = series_of(session)
    if found is None:
        pytest.skip("needs an IoTDB server: PMP_TEST_IOTDB_URL")
    return found


@pytest.fixture
def other(series: TimeSeriesStore) -> Iterator[TimeSeriesStore]:
    """A second, empty database on the same server, to restore into."""
    target = TimeSeriesStore(series.client, "root.pmp_test_restored")
    target.prepare()
    target.execute(f"delete database {target.database}")
    yield target
    target.prepare()
    target.execute(f"delete database {target.database}")


def _sample(series: TimeSeriesStore, tag: int, at: datetime, value: float) -> None:
    device = f"{series.database}.sample.t{tag}"
    series.insert(SAMPLE, [device], [series.tick(at)], [(value, 0, None)])


def _fill(db: Database, series: TimeSeriesStore) -> None:
    for hours in (0, 1, 3, 100):  # two days, then two without anything, then one more
        _sample(series, 1, T0 + hours * HOUR, 20.1 + hours)
        _sample(series, 2, T0 + hours * HOUR, -hours / 3)
    good = OutputRecord(1, 20.1, 20.0, 0.1, 0.2, 0.3, None, "Good", None, True)
    bad = OutputRecord(2, None, None, None, None, None, None, "Failure", 'a "b", it\'s', False)
    first = ScoreRecord(7, 70, T0, "Running", "Healthy", 1.5, 98.5, 1.0, None, None)
    first = replace(first, outputs=(good, bad))
    stopped = ScoreRecord(
        7, 70, T0 + 5 * HOUR, "NotScored", "Unknown", None, None, 0.0, None, "Stopped"
    )
    store_scores(db, [first, stopped])
    refresh_scores(db, T0 - DAY, T0 + DAY)


def _content(series: TimeSeriesStore) -> dict[str, list[tuple[object, ...]]]:
    out = {}
    for branch in BRANCHES:
        prefix = f"{series.database}.{branch}."
        rows = series.query(f"select * from {prefix}** align by device")
        names = sorted(n for n in rows.columns if n != "Device")
        columns = [rows.columns[n] for n in names]
        devices = [d.removeprefix(prefix) for d in rows.columns["Device"]]
        out[branch] = sorted(
            (d, t, *((n, v) for n, v in zip(names, values, strict=True) if v is not None))
            for d, t, *values in zip(devices, rows.times, *columns, strict=True)
        )
    return out


def _backup(
    db: Database, url: str, series: TimeSeriesStore, at: datetime, to: Path
) -> BackupResult:
    nothing = to.parent / "no-artefacts"
    return run_backup(db, url, nothing, to, now=at, store=series, tables=RETAINED_TABLES)


def _files(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in (folder / "series").rglob("*.parquet")}


def test_the_time_series_come_back_as_they_were(
    clean_models: Database,
    database_url: str,
    series: TimeSeriesStore,
    other: TimeSeriesStore,
    tmp_path: Path,
) -> None:
    _fill(clean_models, series)
    made = _backup(clean_models, database_url, series, NOW, tmp_path / "b")
    assert made.series is not None

    rows = restore_series(other, made.series)

    content = _content(other)
    assert content == _content(series)
    assert all(content.values())  # something of every kind was compared
    assert rows == sum(len(r) for r in content.values())
    with pytest.raises(BackupError, match="already has time series"):
        restore_series(other, made.series)


def test_only_what_changed_is_written_again(
    clean_models: Database,
    database_url: str,
    series: TimeSeriesStore,
    other: TimeSeriesStore,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "b"
    _fill(clean_models, series)
    first = _backup(clean_models, database_url, series, NOW, folder)
    before = _files(folder)
    _backup(clean_models, database_url, series, NOW + HOUR, folder)
    assert _files(folder) == before  # nothing changed

    _sample(series, 1, T0 + timedelta(minutes=30), 5.0)  # a late value
    second = _backup(clean_models, database_url, series, NOW + DAY, folder)

    new = _files(folder) - before
    assert len(new) == 1
    assert next(iter(new)).startswith("series/sample/20260901-")
    assert before <= _files(folder)  # the first copy still needs the old one
    assert first.series is not None
    assert second.series is not None
    restore_series(other, second.series)
    assert _content(other) == _content(series)

    # The first two copies expire, and with them the file that only they named.
    replaced = {f for f in before if f.startswith("series/sample/20260901-")}
    _backup(clean_models, database_url, series, NOW + 100 * DAY, folder)
    assert len(list(folder.glob("*-series.json"))) == 1
    assert _files(folder) == (before - replaced) | new


def test_a_restore_is_refused_before_anything_is_written(
    clean_models: Database,
    database_url: str,
    series: TimeSeriesStore,
    other: TimeSeriesStore,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "b"
    _fill(clean_models, series)
    made = _backup(clean_models, database_url, series, NOW, folder)
    name = "pmp_series_restore_test"
    empty = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            connection.execute(text(f"CREATE DATABASE {name}"))
        with pytest.raises(BackupError, match="set PMP_IOTDB_URL"):
            restore(empty, made.dump, None, tmp_path / "a")
        with pytest.raises(BackupError, match="already has time series"):
            restore(empty, made.dump, None, tmp_path / "a", series)
        lost = folder / sorted(_files(folder))[0]
        lost.rename(lost.with_suffix(".away"))
        with pytest.raises(BackupError, match="1 files are missing"):
            restore(empty, made.dump, None, tmp_path / "a", other)
        lost.with_suffix(".away").rename(lost)

        done = restore(empty, made.dump, None, tmp_path / "a", other)  # still empty: it works
        assert done["series_rows"] == sum(len(r) for r in _content(series).values())
    finally:
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        admin.dispose()


def test_a_store_that_fails_makes_the_backup_fail(
    clean_models: Database, database_url: str, series: TimeSeriesStore, tmp_path: Path
) -> None:
    _fill(clean_models, series)
    broken = TimeSeriesStore(series.client, "root.pmp_test")

    def refuse(*_: object) -> None:
        raise OSError("disk full")

    broken.query = refuse  # type: ignore[method-assign, assignment]
    with pytest.raises(BackupError, match="disk full"):
        _backup(clean_models, database_url, broken, NOW, tmp_path / "b")
    with clean_models.session() as session:
        run = last_backup(session)
    assert run is not None
    assert run.status == "failed"


def test_one_backup_at_a_time(database: Database, database_url: str, tmp_path: Path) -> None:
    folder = os.open(tmp_path, os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        with pytest.raises(BackupError, match="is running"):
            run_backup(database, database_url, tmp_path / "none", tmp_path)
    finally:
        os.close(folder)
