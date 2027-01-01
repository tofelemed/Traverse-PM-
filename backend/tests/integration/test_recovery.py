"""After an outage the cycles it left out are scored, without late alerts."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from pmp.alerting import AlertRuleSpec, RuleKind
from pmp.core import Database, JobRegistry, TimeSeriesError, Worker
from pmp.modelling import Action, change_status
from pmp.scoring import RECOVER_JOB, Scheduler, make_rescore_handler
from pmp.scoring.series import SeriesScores
from tests.integration.stored import stored_scores
from tests.integration.test_alerts import _rules
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    Clock,
    _write,
    deployed,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def plant(deployed: Database) -> Database:  # noqa: F811
    with deployed.session() as s:
        s.execute(text("TRUNCATE job RESTART IDENTITY"))
    return deployed


def _at(minutes: int) -> datetime:
    return LIVE + timedelta(minutes=minutes)


def _tick(db: Database, *minutes: int) -> None:
    """A new worker process that scores these minutes."""
    clock = Clock(LIVE)
    scheduler = Scheduler(db, clock=clock)
    for minute in minutes:
        clock.now = _at(minute) + timedelta(seconds=30)
        assert [r.ts for r in scheduler.tick()] == [_at(minute)]


def test_a_clock_that_was_ahead_does_not_stop_scoring(plant: Database) -> None:
    _tick(plant, 1, 2)
    _tick(plant, 6 * 60)  # six hours ahead for one cycle
    _tick(plant, 3)  # a new process
    clock = Clock(_at(6 * 60 + 1) + timedelta(seconds=30))
    scheduler = Scheduler(plant, clock=clock)
    scheduler.tick()
    for minute in (4, 5):  # and within one
        clock.now = _at(minute) + timedelta(seconds=30)
        assert [(r.ts, r.written) for r in scheduler.tick()] == [(_at(minute), True)]


def _jobs(db: Database) -> list[dict[str, Any]]:
    with db.session() as s:
        rows = s.execute(
            text(
                "SELECT status, payload, result, attempts, run_after > now() AS waits "
                "FROM job WHERE type = :t ORDER BY id"
            ),
            {"t": RECOVER_JOB},
        )
        return [dict(r) for r in rows.mappings()]


def _run_jobs(db: Database) -> None:
    registry = JobRegistry()
    registry.register(RECOVER_JOB, make_rescore_handler(db, only_missing=True))
    with db.session() as s:
        # The scheduler can have queued others, such as its daily drift check.
        s.execute(text("DELETE FROM job WHERE type <> :t"), {"t": RECOVER_JOB})
        s.execute(text("UPDATE job SET run_after = now() WHERE status = 'queued'"))
    assert Worker(db, registry, name="t").run_once()


def _alerts(db: Database) -> tuple[Any, ...]:
    with db.session() as s:
        return (
            s.execute(text("SELECT id, state, priority FROM alert ORDER BY id")).all(),
            s.execute(text("SELECT count(*) FROM alert_event")).scalar_one(),
            s.execute(text("SELECT status, last_cycle, since FROM runtime_status")).all(),
        )


def test_an_outage_leaves_no_gap_and_raises_no_late_alert(plant: Database) -> None:
    _rules(plant, AlertRuleSpec(RuleKind.DI, 10, 20, persistence_n=2, persistence_m=2))
    # A fault that comes and goes while nothing is scored.
    _write(plant, _at(10), 10, **{"EQ1.T1": lambda i: 380.0})
    _tick(plant, 4, 5, 35, 36)
    (job,) = _jobs(plant)
    assert (job["status"], job["waits"]) == ("queued", True)  # senders deliver first
    before = _alerts(plant)
    live = {r.ts: r for r in stored_scores(plant)}

    _run_jobs(plant)

    (job,) = _jobs(plant)
    assert job["status"] == "succeeded"
    assert (job["result"]["cycles"], job["result"]["replaced"]) == (29, 0)
    stored = {r.ts: r for r in stored_scores(plant)}
    assert sorted(stored) == [_at(m) for m in range(4, 37)]
    assert all(len(r.outputs) == 4 for r in stored.values())
    assert {ts: stored[ts] for ts in live} == live  # live cycles stay as they were
    fault = stored[_at(15)]  # it is there to be seen
    assert max(o.actual or 0 for o in fault.outputs) == 380
    assert (fault.di or 0) > max(r.di or 0 for r in live.values())
    assert _alerts(plant) == before


def test_a_recovery_that_failed_halfway_is_completed(
    plant: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tick(plant, 5, 35)
    insert = SeriesScores._insert_scores

    def fail(self: SeriesScores, records: Any) -> None:
        insert(self, records[:10])
        raise TimeSeriesError("down")

    with monkeypatch.context() as m:
        m.setattr(SeriesScores, "_insert_scores", fail)
        _run_jobs(plant)
    assert _jobs(plant)[0]["status"] == "queued"  # to be tried again
    _run_jobs(plant)
    (job,) = _jobs(plant)
    assert (job["status"], job["attempts"], job["result"]["cycles"]) == ("succeeded", 2, 19)
    stored = stored_scores(plant)
    assert [r.ts for r in stored] == [_at(m) for m in range(5, 36)]
    assert all(len(r.outputs) == 4 for r in stored)


def test_time_paused_is_not_an_outage(plant: Database) -> None:
    clock = Clock(_at(5) + timedelta(seconds=30))
    scheduler = Scheduler(plant, clock=clock)
    scheduler.tick()
    with plant.session() as s:
        change_status(s, ACTOR, "EQ-1", "main", Action.PAUSE)
    clock.now += timedelta(minutes=10)
    scheduler.tick()
    with plant.session() as s:
        change_status(s, ACTOR, "EQ-1", "main", Action.RESUME)
    clock.now += timedelta(minutes=10)
    scheduler.tick()
    assert [r.ts for r in stored_scores(plant)] == [_at(5), _at(25)]
    assert _jobs(plant) == []


def test_a_store_that_was_away_is_recovered_too(
    plant: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock(_at(5) + timedelta(seconds=30))
    scheduler = Scheduler(plant, clock=clock)
    scheduler.tick()

    def down(*args: Any) -> bool:
        raise TimeSeriesError("down")

    with monkeypatch.context() as m:
        m.setattr(SeriesScores, "add", down)
        clock.now += timedelta(minutes=10)
        with pytest.raises(TimeSeriesError):
            scheduler.tick()
    clock.now += timedelta(minutes=10)
    scheduler.tick()
    _run_jobs(plant)
    assert [r.ts for r in stored_scores(plant)] == [_at(m) for m in range(5, 26)]
