"""The daily drift check asks for the retraining of models that no longer fit (plan step 7)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import text

from pmp.alerting.models import Alert
from pmp.core import Database, JobRegistry, Worker
from pmp.modelling import ReviewSource, ReviewView, get_model, list_reviews, resolve_review
from pmp.scoring import DRIFT_JOB, Scheduler, check_drift, make_drift_handler
from pmp.scoring.runtime import OUTSIDE_DUTY
from pmp.scoring.store import ScoreRecord
from tests.integration.stored import store_scores
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    Clock,
    deployed,
)

pytestmark = pytest.mark.integration
NOW = LIVE + timedelta(days=7)


def _scores(db: Database, *, di: float, outside: int = 0, unscored: int = 0, days: int = 4) -> None:
    """`days` of cycles, of which `outside` in ten are outside the envelope and `unscored`
    in ten outside the trained duty."""
    with db.session() as s:
        model = get_model(s, "EQ-1", "main")
    records = []
    for i in range(days * 1440):
        ts = NOW - timedelta(minutes=i + 1)
        if i % 10 < unscored:
            reason = f"{OUTSIDE_DUTY}: EQ1.MOTOR is not within 130 to 170"
            status, band, value, flag = "Not in operating mode", "Unknown", None, None
        else:
            reason, status, band, value = None, "Running", "Healthy", di
            flag = i % 10 >= 10 - outside
        health = None if value is None else 100 - value
        records.append(
            ScoreRecord(
                model.id, model.latest.id, ts, status, band, value, health, 1.0, flag, reason
            )
        )
    store_scores(db, records)


def _requests(db: Database, *, open_only: bool = True) -> list[ReviewView]:
    with db.session() as s:
        model = get_model(s, "EQ-1", "main").id
        return list_reviews(s, model_id=model, open_only=open_only)


def test_a_model_that_drifted_gets_one_request(deployed: Database) -> None:  # noqa: F811
    _scores(deployed, di=0.5)
    assert check_drift(deployed, NOW) == {"checked": 1, "requested": 0, "failed": 0}
    assert _requests(deployed) == []

    _scores(deployed, di=0.5, unscored=3)
    assert check_drift(deployed, NOW)["requested"] == 1
    (asked,) = _requests(deployed)
    assert (asked.source, asked.action.value) == (ReviewSource.DRIFT, "retrain")
    assert "outside the trained duty for 30%" in asked.reason
    assert asked.requested_by is None

    # Not again while it is open, nor for 30 days after an engineer closed it.
    later = NOW + timedelta(days=1)
    assert check_drift(deployed, later)["requested"] == 0
    with deployed.session() as s:
        resolve_review(s, ACTOR, asked.id, "The low load was a trial", now=later)
    assert check_drift(deployed, later)["requested"] == 0
    assert len(_requests(deployed, open_only=False)) == 1


def test_a_level_that_moved_counts_without_an_alert(deployed: Database) -> None:  # noqa: F811
    _scores(deployed, di=99.0)
    with deployed.session() as s:
        model = get_model(s, "EQ-1", "main")
        s.add(
            Alert(
                model_id=model.id,
                version_id=model.latest.id,
                kind="di",
                state="Normal",  # raised and closed again
                severity="Warning",
                priority="P2",
                condition_active=False,
                raised_at=NOW - timedelta(days=2),
                trace={},
            )
        )
    assert check_drift(deployed, NOW) == {"checked": 1, "requested": 0, "failed": 0}
    with deployed.session() as s:  # of a vibration zone: nothing that the model found
        zone = """UPDATE alert SET trace = '{"limit": {"source": "zone"}}',
                  conditions = '{"zone": {"severity": "Warning", "text": "Zone C"}}'"""
        s.execute(text(zone))
    assert check_drift(deployed, NOW)["requested"] == 1
    assert "median Deviation Index was 99.0 %" in _requests(deployed)[0].reason


def test_too_little_running_time_says_nothing(deployed: Database) -> None:  # noqa: F811
    _scores(deployed, di=99.0, days=2)
    assert check_drift(deployed, NOW) == {"checked": 0, "requested": 0, "failed": 0}


def test_the_check_runs_once_a_day(deployed: Database) -> None:  # noqa: F811
    with deployed.session() as s:
        s.execute(text("TRUNCATE job, ops_state"))
    clock = Clock(NOW)

    def queued(after: timedelta) -> int:
        clock.now = NOW + after
        Scheduler(deployed, clock=clock).tick()  # a new leader each time
        with deployed.session() as s:
            found = s.execute(text("SELECT count(*) FROM job WHERE type = :t"), {"t": DRIFT_JOB})
            return int(found.scalar_one())

    assert queued(timedelta()) == 1
    assert queued(timedelta(hours=23)) == 1
    assert queued(timedelta(hours=24)) == 2
    registry = JobRegistry()
    registry.register(DRIFT_JOB, make_drift_handler(deployed, clock))
    assert Worker(deployed, registry, name="t").run_once()
