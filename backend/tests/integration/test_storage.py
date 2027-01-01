"""Time-series storage and retention (plan 5.4; ARC §6.3, NFR-DATA-01, FR-RUN-03)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from pmp.core import (
    AccessDeniedError,
    Actor,
    Database,
    KeptPeriod,
    Principal,
    RetentionError,
    Role,
    RoleAssignment,
    apply_retention,
    get_retention,
    set_retention,
)
from pmp.ingestion import SAMPLES, Quality, SampleRow, read_samples, write_samples
from pmp.scoring import RETAINED_TABLES, refresh_scores, score_trend
from pmp.scoring.store import ScoreRecord
from tests.integration.conftest import clear_samples, clear_scores
from tests.integration.stored import store_scores, stored_scores

pytestmark = pytest.mark.integration
NOW = datetime(2026, 10, 21, 12, tzinfo=UTC)


@pytest.fixture
def db(database: Database) -> Database:
    with database.session() as s:
        clear_samples(s)
        clear_scores(s)
        s.execute(text("DELETE FROM retention_policy"))
    return database


def _scores(db: Database, start: datetime, hours: int, every: timedelta) -> None:
    times = [start + i * every for i in range(timedelta(hours=hours) // every + 1)]
    store_scores(
        db,
        [
            ScoreRecord(99, 1, ts, "Running", "Healthy", 10.0 + ts.hour, 80.0, 1.0, None, None)
            for ts in times
        ],
    )


def test_retention_removes_only_expired_data(db: Database) -> None:
    old, recent = NOW - timedelta(days=30 * 26), NOW - timedelta(days=1)
    with db.session() as s:
        write_samples(s, [SampleRow(1, ts, 1.0, Quality.GOOD, None) for ts in (old, recent)])
    _scores(db, old, 1, timedelta(minutes=1))
    _scores(db, recent, 1, timedelta(minutes=1))
    with db.session() as s:
        summary = apply_retention(s, NOW, 24, RETAINED_TABLES)
        policy = get_retention(s)
        samples = [ts for ts, _, _ in read_samples(s, 1, old, NOW)]
    assert samples == [recent]
    assert stored_scores(db)[0].ts >= recent
    assert policy.raw_months == 24
    assert policy.last_run_at == NOW
    assert "raw before 2024-10-20" in summary  # 24 months = 731 days


def test_retention_leaves_the_periods_still_in_use(db: Database) -> None:
    start = NOW - timedelta(days=1000)
    days = [start + timedelta(days=d) for d in range(0, 1000, 10)]
    limit = NOW - timedelta(days=731)

    def day(d: int) -> datetime:
        return start + timedelta(days=d)

    with db.session() as s:
        write_samples(s, [SampleRow(t, ts, 1.0, Quality.GOOD, None) for t in (1, 2) for ts in days])
        summary = apply_retention(
            s,
            NOW,
            24,
            (SAMPLES,),
            kept=[
                KeptPeriod("sample", "t1", day(200), day(400)),  # reaches past the limit
                KeptPeriod("sample", "t1", day(50), day(80)),
                KeptPeriod("sample", "t1", day(60), day(70)),  # inside the one before
                KeptPeriod("sample", "t2", day(500), day(600)),  # not old yet
                KeptPeriod("sample", "t9", day(0), day(10)),  # nothing stored
                KeptPeriod("score", "t2", day(0), day(100)),  # another kind of series
            ],
        )
        first, second = ([ts for ts, _, _ in read_samples(s, t, start, NOW)] for t in (1, 2))
    assert first == [d for d in days if day(50) <= d < day(80) or d >= day(200)]
    assert second == [d for d in days if d >= limit]
    assert "older data still in use kept (sample: 1 series)" in summary


def test_only_administrators_change_retention(db: Database) -> None:
    analyst = Actor.user(Principal(7, "a", (RoleAssignment(Role.ANALYST),)))
    with db.session() as s, pytest.raises(AccessDeniedError):
        set_retention(s, analyst, raw_months=12, aggregate_months=60)
    with db.session() as s, pytest.raises(RetentionError):
        set_retention(s, Actor.system(), raw_months=24, aggregate_months=12)
    with db.session() as s:
        policy = set_retention(s, Actor.system(), raw_months=12, aggregate_months=36)
    assert (policy.raw_months, policy.aggregate_months) == (12, 36)
    assert (policy.days["raw"], policy.days["hourly"]) == (365, 1096)
    with db.session() as s, pytest.raises(RetentionError, match="at least 90 days"):
        set_retention(s, Actor.system(), raw_months=1, aggregate_months=36)


def test_long_trends_read_the_hourly_aggregates(db: Database) -> None:
    """ARC §6.3: aggregates for trends longer than 30 days; same min and max as raw."""
    start = NOW - timedelta(days=40)
    _scores(db, start, 40 * 24, timedelta(minutes=10))
    refresh_scores(db, start, NOW)
    with db.session() as s:
        long = score_trend(s, 99, start, NOW, px=40)
        short = score_trend(s, 99, NOW - timedelta(days=10), NOW, px=10)
    assert long.source == "hourly"
    assert short.source == "raw"
    assert len(long.ts) == 40
    assert min(v for v in long.min["di"] if v is not None) == 10
    assert max(v for v in long.max["di"] if v is not None) == 33
