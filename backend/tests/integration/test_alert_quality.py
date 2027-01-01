"""Alert quality against PostgreSQL (ISA-18.2 monitoring): the most frequent sources, those
that come and go, and the alerts that stand."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from pmp.core import Database
from pmp.registry import OutageSpec, find_asset, plan_outage
from pmp.reporting import AlertQuality, alert_quality
from tests.integration.test_alerts import _raise_alert, _t1
from tests.integration.test_cases import copy_alert
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration
START, END = LIVE - timedelta(days=30), LIVE + timedelta(days=30)


@pytest.fixture
def db(deployed: Database) -> Database:  # noqa: F811
    return deployed


def _quality(
    db: Database, start: datetime = START, end: datetime = END, now: datetime = END
) -> AlertQuality:
    with db.session() as s:
        return alert_quality(s, start, end, lambda _: True, now)


def _sql(db: Database, statement: str, **values: object) -> None:
    with db.session() as s:
        s.execute(text(statement), values)


def _activated(db: Database, alert_id: int, *at: datetime, severity: str = "Alert") -> None:
    """The entries an alert leaves when it is raised or comes back."""
    for ts in at:
        _sql(
            db,
            "INSERT INTO alert_event (alert_id, ts, action, to_state, severity, priority) "
            "VALUES (:a, :ts, 'raise', 'Active-Unacknowledged', :s, 'P1')",
            a=alert_id,
            ts=ts,
            s=severity,
        )


def test_the_sources_of_the_most_alerts_come_first(db: Database) -> None:
    first = _raise_alert(db)
    again, warning, sensor, earlier = (copy_alert(db, first) for _ in range(4))
    raised = LIVE + timedelta(hours=1)
    _sql(db, "UPDATE alert SET raised_at = :t WHERE id = :i", t=raised, i=again)
    _sql(db, "UPDATE alert SET severity = 'Warning' WHERE id = :i", i=warning)
    _sql(db, "UPDATE alert SET kind = 'sensor', tag_id = :t WHERE id = :i", t=_t1(db), i=sensor)
    _sql(db, "UPDATE alert SET raised_at = :t WHERE id = :i", t=START, i=earlier)

    found = _quality(db, start=START + timedelta(seconds=1))
    assert found.alerts == 3  # the warning and the alert before the window do not count
    index, t1 = found.frequent
    assert (index.sensor, index.source.count, index.source.last_at) == (None, 2, raised)
    assert (index.asset_code, index.model, index.version) == ("EQ-1", "main", 1)
    assert index.source.alert_id == again  # the latest one
    assert (t1.sensor, t1.source.count) == ("EQ1.T1", 1)
    with db.session() as s:
        hidden = alert_quality(s, START, END, lambda _: False, END)
    assert (hidden.alerts, hidden.frequent, hidden.returning, hidden.standing) == (0, [], [], [])


@pytest.mark.parametrize("new_alerts", [False, True])
def test_a_source_comes_and_goes_when_it_returned_three_times_in_a_day(
    db: Database, new_alerts: bool
) -> None:
    """Whether it returned as the same alert, which nobody had acknowledged, or as a new one."""
    alert_id = _raise_alert(db)
    _sql(db, "DELETE FROM alert_event")
    day = LIVE + timedelta(days=2)
    for hours in (0, 8, 16, 25):  # two returns in any 24 hours
        returned = copy_alert(db, alert_id) if new_alerts else alert_id
        _activated(db, returned, day + timedelta(hours=hours))
    _activated(db, alert_id, day + timedelta(hours=20), severity="Warning")  # tells nobody
    assert _quality(db).returning == []
    last = copy_alert(db, alert_id) if new_alerts else alert_id
    _activated(db, last, day + timedelta(hours=26))
    (source,) = _quality(db).returning
    assert (source.source.returns, source.source.alert_id) == (3, last)
    assert source.source.last_at == day + timedelta(hours=26)
    # A window that begins in the middle of it still sees what came before.
    assert len(_quality(db, start=day + timedelta(hours=26)).returning) == 1
    assert _quality(db, start=day + timedelta(hours=27)).returning == []


def test_an_alert_stands_when_it_has_been_active_for_over_a_week(db: Database) -> None:
    alert_id = _raise_alert(db)
    _sql(db, "DELETE FROM alert_event")
    _activated(db, alert_id, LIVE)
    week = LIVE + timedelta(days=7)
    assert _quality(db, now=week).standing == []
    over = week + timedelta(minutes=1)
    (standing,) = _quality(db, now=over).standing
    assert (standing.source.alert_id, standing.source.since) == (alert_id, LIVE)

    def count(change: str) -> int:
        _sql(db, f"UPDATE alert SET {change}")
        return len(_quality(db, now=over).standing)

    assert count("state = 'Shelved'") == 1  # hidden, not ended
    assert count("state = 'Out of service'") == 0
    assert count("state = 'Active-Acknowledged', condition_active = false") == 0
    assert count("condition_active = true") == 1
    with db.session() as s:
        pump = find_asset(s, "EQ-1")
        assert pump is not None
        outage = OutageSpec(over, over + timedelta(days=1), "Overhaul")
        plan_outage(s, ACTOR, pump.id, outage, now=over)
    assert _quality(db, now=over).standing == []  # suppressed by design
    _activated(db, alert_id, over - timedelta(days=2))  # it had gone and come back
    assert _quality(db, now=over + timedelta(days=2)).standing == []
