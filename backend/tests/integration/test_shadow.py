"""A new version is scored in shadow beside the one in service (plan step 7)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from pmp.alerting import AlertRuleSpec, RuleKind
from pmp.alerting.models import Alert
from pmp.core import Database, JobRegistry, Worker
from pmp.modelling import (
    Action,
    change_status,
    get_model,
    list_shadow_versions,
    run_training,
    save_draft,
    start_training,
)
from pmp.scoring import (
    SHADOW_JOB,
    Scheduler,
    ShadowReport,
    make_shadow_handler,
    score_shadow,
    score_trend,
    shadow_report,
)
from pmp.scoring.series import score_store
from pmp.scoring.shadow import MAX_SHADOW
from tests.integration.stored import stored_scores
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    Clock,
    _definition,
    _write,
    deployed,
)

pytestmark = pytest.mark.integration
RULES = [AlertRuleSpec(RuleKind.DI, 15, 25)]


@pytest.fixture
def waiting(deployed: Database, tmp_path: Path) -> tuple[Database, int]:  # noqa: F811
    """Version 2 of EQ-1's model, validated at LIVE while version 1 is in service."""
    with deployed.session() as s:
        save_draft(s, ACTOR, _definition())
        view, _ = start_training(s, ACTOR, "EQ-1", "main", queue=False, confirmed_healthy=True)
    assert run_training(deployed, view.id, tmp_path)["status"] == "Validated"
    with deployed.session() as s:
        s.execute(
            text("UPDATE model_version SET status_changed_at = :t WHERE id = :v"),
            {"t": LIVE, "v": view.id},
        )
        s.execute(text("TRUNCATE job RESTART IDENTITY"))
    return deployed, view.id


def _report(db: Database, version: int, rules: list[AlertRuleSpec]) -> ShadowReport | None:
    with db.session() as s:
        return shadow_report(s, get_model(s, "EQ-1", "main").id, version, 60, rules)


def _count(db: Database, table: str) -> int:
    with db.session() as s:
        return int(s.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def test_shadow_scores_are_kept_apart_and_raise_nothing(waiting: tuple[Database, int]) -> None:
    db, version = waiting
    assert _report(db, version, RULES) is None
    _write(db, LIVE, 60)
    _write(db, LIVE + timedelta(hours=1), 60, **{"EQ1.T1": lambda i: 390.0 + i % 3})

    now = LIVE + timedelta(hours=1)
    assert score_shadow(db, version, now) == 50  # ten minutes are left for late samples
    assert score_shadow(db, version, now) == 0
    assert score_shadow(db, version, now + timedelta(hours=1)) == 60  # goes on where it stopped

    assert stored_scores(db) == []  # none among the scores of versions in service
    with db.session() as s:
        model = get_model(s, "EQ-1", "main").id
        assert score_trend(s, model, LIVE, LIVE + timedelta(hours=3)).ts == []
    assert (_count(db, "alert"), _count(db, "runtime_status")) == (0, 0)

    with db.session() as s:  # of the version in service, and nothing that its model found
        s.add(
            Alert(
                model_id=model,
                version_id=get_model(s, "EQ-1", "main").latest.id,
                kind="sensor",
                tag_id=_tag(db),
                state="Active-Unacknowledged",
                severity="Alert",
                priority="P1",
                condition_active=True,
                raised_at=LIVE + timedelta(minutes=30),
                trace={"limit": {"source": "zone", "text": "Zone D"}},
                conditions={"zone": {"severity": "Alert", "text": "Zone D"}},
            )
        )
    report = _report(db, version, RULES)
    assert report is not None
    # The spike rule leaves out three cycles until it accepts the new level.
    assert (report.start, report.cycles, report.running) == (LIVE, 110, 107)
    assert (report.result.rules[0].alerts, report.in_service_alerts) == (1, 0)  # the fault
    assert not report.long_enough
    tag = _tag(db)
    by_sensor = _report(db, version, [AlertRuleSpec(RuleKind.SENSOR, 3, 5, tag_id=tag)])
    assert by_sensor is not None
    assert by_sensor.result.rules[0].alerts == 1
    high = _report(db, version, [AlertRuleSpec(RuleKind.DI, 1e6, 1e7)])
    assert high is not None
    assert high.result.per_week == 0


def _tag(db: Database) -> int:
    with db.session() as s:
        return get_model(s, "EQ-1", "main").latest.sensors[0].tag_id


def test_only_the_newest_validated_version_is_in_shadow(
    waiting: tuple[Database, int], tmp_path: Path
) -> None:
    db, version = waiting

    def in_shadow() -> list[int]:
        with db.session() as s:
            return [v.version_id for v in list_shadow_versions(s)]

    assert in_shadow() == [version]
    _write(db, LIVE, 60)
    with db.session() as s:
        save_draft(s, ACTOR, _definition())  # version 3, a draft
    assert in_shadow() == []
    with db.session() as s:
        s.execute(text("DELETE FROM model_version WHERE status = 'Draft'"))
        change_status(s, ACTOR, "EQ-1", "main", Action.DEPLOY)
    assert in_shadow() == []
    assert score_shadow(db, version, LIVE + timedelta(hours=1)) == 0


def test_shadow_ends_after_thirty_days(waiting: tuple[Database, int]) -> None:
    db, version = waiting
    with db.session() as s:  # validated 30 days before the first cycle that would be scored
        s.execute(
            text("UPDATE model_version SET status_changed_at = :t WHERE id = :v"),
            {"t": LIVE - MAX_SHADOW, "v": version},
        )
    score_shadow(db, version, LIVE + timedelta(hours=1))
    report = _report(db, version, RULES)
    assert report is not None
    assert report.end == LIVE


def test_the_scheduler_queues_a_shadow_job_once_an_hour(waiting: tuple[Database, int]) -> None:
    db, version = waiting
    _write(db, LIVE, 180)
    clock = Clock(LIVE + timedelta(minutes=30))
    scheduler = Scheduler(db, clock=clock)

    def queued(at: datetime) -> int:
        clock.now = at
        scheduler.tick()
        with db.session() as s:
            return int(
                s.execute(
                    text("SELECT count(*) FROM job WHERE type = :t"), {"t": SHADOW_JOB}
                ).scalar_one()
            )

    assert queued(clock.now) == 1
    assert queued(clock.now + timedelta(minutes=50)) == 1
    assert queued(clock.now + timedelta(minutes=10)) == 2
    with db.session() as s:
        s.execute(text("TRUNCATE job"))
    ahead = clock.now + timedelta(hours=5)
    scheduler._shadow_queued = ahead  # the clock was wrong then, and is right again
    assert queued(clock.now) == 1

    registry = JobRegistry()
    registry.register(SHADOW_JOB, make_shadow_handler(db, clock))
    worker = Worker(db, registry, name="t")
    assert worker.run_once()
    report = _report(db, version, RULES)
    assert report is not None
    assert report.cycles == 80


def test_hours_in_which_nothing_could_be_scored_do_not_stop_the_roll_ups(
    waiting: tuple[Database, int],
) -> None:
    """Without any live sample a version has cycles but never a deviation index, a series
    IoTDB then does not know."""
    db, version = waiting
    start = LIVE + timedelta(days=2)
    with db.session() as s:
        s.execute(
            text("UPDATE model_version SET status_changed_at = :t WHERE id = :v"),
            {"t": start, "v": version},
        )
    assert score_shadow(db, version, start + timedelta(hours=1)) == 50
    with db.session() as s:
        model = get_model(s, "EQ-1", "main").id
        rolled = score_store(s, shadow=True)
        rows = rolled.series.query(f"select n from {rolled.scores}_1h.m{model}.v{version}")
        assert sum(next(iter(rows.columns.values()))) == 50
