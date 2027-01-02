"""Re-scoring, ingestion health and the stale-source e-mail (plan 8.7).

"Done when" (PRD): a re-score completes as a background job and replaces the outputs of
the selected version (FR-RUN-05); stopping the gateway feed raises a stale-source warning
within 3 scan intervals (FR-ING-07).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from pmp.alerting import AlertRuleSpec, RuleKind
from pmp.api.ops import operational_alerts
from pmp.core import (
    AccessDeniedError,
    Actor,
    Database,
    JobRegistry,
    Role,
    SeriesRows,
    TimeSeriesStore,
    Worker,
    get_job,
    series_of,
)
from pmp.ingestion import (
    BatchIn,
    accepted_between,
    ingest_batch,
    ingestion_health,
    source_health,
)
from pmp.modelling import get_model
from pmp.notifications import EventKind, Notifier
from pmp.prognostics import UrgencyBands
from pmp.scoring import (
    RESCORE_JOB,
    RescoreError,
    RescoreRequest,
    make_rescore_handler,
    queue_rescore,
    rescore_period,
)
from tests.integration.stored import change_scores, stored_scores
from tests.integration.test_alerts import _rules, _run, _scheduler
from tests.integration.test_notifications import (  # noqa: F401  (db and deployed are fixtures)
    Clock,
    Mailbox,
    actor,
    db,
    subscribe,
)
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def plant(db: Database) -> Iterator[Database]:  # noqa: F811
    """The notification tests' plant: EQ-1 deployed, users ana, max, moe and vic. The
    sources these tests feed are removed afterwards: other test files add their own."""
    with db.session() as s:
        s.execute(text("TRUNCATE ingest_source, ingest_minute, reject_log"))
    yield db
    with db.session() as s:
        s.execute(text("TRUNCATE ingest_source, ingest_minute, reject_log"))


def _version(plant: Database) -> int:
    with plant.session() as s:
        return get_model(s, "EQ-1", "main").latest.id


def _snapshot(plant: Database) -> tuple[object, ...]:
    with plant.session() as s:
        return (
            s.execute(text("SELECT id, state, priority FROM alert ORDER BY id")).all(),
            s.execute(text("SELECT count(*) FROM alert_event")).scalar_one(),
            s.execute(text("SELECT status, last_cycle, since FROM runtime_status")).all(),
            s.execute(text("SELECT count(*) FROM notification_log")).scalar_one(),
        )


def test_a_rescore_replaces_the_versions_outputs_and_nothing_else(plant: Database) -> None:
    _rules(plant, AlertRuleSpec(RuleKind.DI, 10, 20, persistence_n=2, persistence_m=2))
    _run(_scheduler(plant), 5)  # live cycles LIVE+1 .. LIVE+5 min, with an alert
    version = _version(plant)
    live = {r.ts: r.di for r in stored_scores(plant)}
    change_scores(plant, lambda r: replace(r, di=999.0, outputs=()))
    before = _snapshot(plant)
    seen: list[float] = []

    result = rescore_period(
        plant,
        RescoreRequest(version, LIVE - timedelta(hours=6), LIVE + timedelta(hours=1)),
        progress=lambda percent, **_: seen.append(percent),
    )

    newest = LIVE + timedelta(minutes=5)
    assert result.end == newest  # never past the latest live cycle
    assert (result.cycles, result.replaced) == (6 * 60 + 5, 4)
    assert seen[-1] == 100
    stored = stored_scores(plant)
    scores = {r.ts: r.di for r in stored}
    outputs = sum(1 for r in stored if r.outputs)
    assert len(scores) == 6 * 60 + 5 + 1
    assert scores[newest] == 999  # the live cycle is left alone
    for minute in range(1, 5):  # the same samples and model give the same DI
        ts = LIVE + timedelta(minutes=minute)
        assert scores[ts] == pytest.approx(live[ts])
    assert outputs == 6 * 60 + 5
    assert _snapshot(plant) == before  # no alert, alert event, status or e-mail changed

    again = rescore_period(plant, RescoreRequest(version, LIVE - timedelta(hours=1), LIVE))
    assert (again.cycles, again.replaced) == (60, 60)  # repeatable: a retried job is safe


def test_cycles_whose_samples_are_gone_keep_their_scores(plant: Database) -> None:
    """Raw samples are kept for a shorter time than scores."""
    version, start, gone = _version(plant), LIVE - timedelta(hours=4), LIVE - timedelta(minutes=90)
    rescore_period(plant, RescoreRequest(version, start, LIVE))
    before = {r.ts: (r.status, r.di) for r in stored_scores(plant)}
    with plant.session() as s:
        series = series_of(s)
        series.execute(f"delete from {series.database}.sample.** where time < {series.tick(gone)}")
    again = rescore_period(plant, RescoreRequest(version, start, LIVE))
    after = {r.ts: (r.status, r.di) for r in stored_scores(plant)}
    assert after.keys() == before.keys()
    assert {ts: v for ts, v in after.items() if ts < gone} == {
        ts: v for ts, v in before.items() if ts < gone
    }
    assert (again.kept, again.cycles) == (150, 90)


def test_a_rescored_cycle_takes_no_band_from_a_single_reading(plant: Database) -> None:
    with plant.session() as s:
        t1 = s.execute(text("SELECT id FROM tag WHERE source_name = 'EQ1.T1'")).scalar_one()
    _rules(
        plant,
        AlertRuleSpec(RuleKind.DI, 500, 900),
        AlertRuleSpec(RuleKind.SENSOR, 1e-7, 1e-6, tag_id=t1),
    )
    _run(_scheduler(plant), 1)
    rescore_period(plant, RescoreRequest(_version(plant), LIVE - timedelta(minutes=10), LIVE))
    assert {r.band for r in stored_scores(plant) if r.ts < LIVE} == {"Healthy"}


def test_a_rescore_is_queued_as_a_job_by_model_engineers(plant: Database) -> None:
    version = _version(plant)
    with plant.session() as s:
        s.execute(text("TRUNCATE job RESTART IDENTITY"))
        audit_before = s.execute(text("SELECT coalesce(max(id), 0) FROM audit_log")).scalar_one()
    now = datetime.now(UTC)
    period = RescoreRequest(version, LIVE - timedelta(hours=1), LIVE)
    with plant.session() as s, pytest.raises(AccessDeniedError):
        queue_rescore(s, actor(plant, "ana"), period, now)
    with plant.session() as s:
        for wrong, why in (
            (RescoreRequest(version, LIVE, LIVE), "end after it starts"),
            (RescoreRequest(version, LIVE, now + timedelta(hours=1)), "future"),
            (RescoreRequest(version, LIVE - timedelta(days=400), LIVE), "366 days"),
            (RescoreRequest(version + 99, LIVE - timedelta(hours=1), LIVE), "does not exist"),
        ):
            with pytest.raises(RescoreError, match=why):
                queue_rescore(s, actor(plant, "moe"), wrong, now)
        job_id = queue_rescore(s, actor(plant, "moe"), period, now)
    registry = JobRegistry()
    registry.register(RESCORE_JOB, make_rescore_handler(plant))
    assert Worker(plant, registry, name="t").run_once()
    with plant.session() as s:
        job = get_job(s, job_id)
        audited = s.execute(
            text("SELECT count(*) FROM audit_log WHERE action = 'rescore' AND id > :b"),
            {"b": audit_before},
        ).scalar_one()
    assert job is not None
    assert job.status.value == "succeeded"
    assert job.result is not None
    assert job.result["cycles"] == 60
    assert audited == 1


def _feed(plant: Database, at: datetime, lag: timedelta = timedelta(0)) -> None:
    batch = BatchIn.model_validate(
        {"source": "gw-1", "samples": [{"tag": t, "ts": at - lag, "v": 50.0} for t in ("EQ1.T1",)]}
    )
    with plant.session() as s:
        ingest_batch(s, batch, now=at, late_window=timedelta(days=3650))


def test_a_stopped_feed_is_stale_within_3_scan_intervals(plant: Database) -> None:
    stop = datetime.now(UTC).replace(microsecond=0)
    _feed(plant, stop)
    with plant.session() as s:
        (fresh,) = source_health(s, stop + timedelta(seconds=60))
        (stale,) = source_health(s, stop + timedelta(seconds=121))
        with pytest.raises(AccessDeniedError):
            ingestion_health(s, actor(plant, "ana"), stop)
        screen = ingestion_health(s, Actor.system(), stop + timedelta(seconds=121))
    assert (fresh.source, fresh.interval_s, fresh.tags) == ("gw-1", 60, 4)
    assert not fresh.stale
    assert stale.stale
    assert stale.stale_after < timedelta(seconds=3 * 60)
    assert (stale.accepted_total, stale.skewed, stale.skew_s) == (1, False, 0)
    assert stale.per_minute == pytest.approx(0.2)  # 1 sample in 5 minutes
    t1 = next(t for t in screen.tags if t.source_name == "EQ1.T1")
    t2 = next(t for t in screen.tags if t.source_name == "EQ1.T2")
    assert (t1.last_sample_ts, t1.stale) == (stop, True)
    assert t2.last_sample_ts is not None  # the fixture's history
    assert t2.stale

    _feed(plant, stop + timedelta(seconds=150), lag=timedelta(seconds=90))
    with plant.session() as s:
        (skewed,) = source_health(s, stop + timedelta(seconds=150))
    assert not skewed.stale
    assert (skewed.skew_s, skewed.skewed) == (90, True)  # a gateway clock 90 s behind


def test_accepted_samples_are_counted_by_the_minute_for_a_day(
    plant: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC).replace(second=30, microsecond=0)
    for ago in (timedelta(days=1), timedelta(hours=23), timedelta(minutes=1), timedelta(0)):
        _feed(plant, now - ago)
        _feed(plant, now - ago, lag=timedelta(seconds=10))
    asked: list[str] = []
    query = TimeSeriesStore.query

    def counted(self: TimeSeriesStore, sql: str) -> SeriesRows:
        asked.append(sql)
        return query(self, sql)

    monkeypatch.setattr(TimeSeriesStore, "query", counted)
    with plant.session() as s:
        # The minute that runs has taken the place of the same one yesterday.
        assert accepted_between(s, now - timedelta(days=2), now) == {"gw-1": 6}
        screen = ingestion_health(s, Actor.system(), now)
    assert screen.sources[0].per_minute == pytest.approx(0.4)  # the running minute is left out
    assert len(asked) == 1  # when each tag last sent: counting those of every tag takes seconds


def test_the_stale_source_is_emailed_to_subscribed_administrators_once(plant: Database) -> None:
    from pmp.core import RoleAssignment, create_user

    with plant.session() as s:
        create_user(
            s,
            ACTOR,
            username="ada",
            display_name="Ada",
            password="correct horse battery",
            assignments=[RoleAssignment(Role.ADMINISTRATOR)],
            email="ada@plant.test",
        )
    subscribe(plant, "ada", EventKind.SOURCE_STALE, minimum="P4")
    subscribe(plant, "moe", EventKind.SOURCE_STALE, minimum="P4")  # not an administrator
    stop = datetime.now(UTC).replace(microsecond=0)
    _feed(plant, stop)
    mailbox = Mailbox()
    clock = Clock(stop + timedelta(seconds=60))
    worker = Notifier(plant, mailbox, "https://pmp.test", clock=clock)
    worker.run_once()
    assert mailbox.sent == []
    clock.now = stop + timedelta(seconds=135)  # within 3 scan intervals of the stop
    worker.run_once()
    ((to, subject, body),) = mailbox.sent
    assert (to, subject) == ("ada@plant.test", "[PMP] Data source stale · gw-1")
    assert "has sent nothing for 135 s (scan interval 60 s)" in body
    assert "https://pmp.test/system/ingestion" in body
    clock.now += timedelta(minutes=10)
    worker.run_once()
    assert len(mailbox.sent) == 1  # once per stop
    _feed(plant, clock.now)  # back, then stopped again: warned again
    clock.now += timedelta(minutes=3)
    worker.run_once()
    assert len(mailbox.sent) == 2

    for _ in range(4):  # it sends again, with a clock that is ahead: nothing is accepted
        clock.now += timedelta(minutes=1)
        _feed(plant, clock.now, lag=-timedelta(minutes=10))
        worker.run_once()
    ((_, subject, body),) = mailbox.sent[2:]
    assert subject == "[PMP] Data source refused · gw-1"
    assert "(time stamps in the future: check the gateway clock)" in body
    with plant.session() as s:
        (refused,) = source_health(s, clock.now)
        assert (refused.stale, refused.refused_reason) == (False, "in_future")
        assert refused.refused_since == clock.now - timedelta(minutes=3)
        (alert,) = [a for a in operational_alerts(s, clock.now) if a.kind == "source_refused"]
        assert "has been refused for 3 min" in alert.text
    _feed(plant, clock.now)
    with plant.session() as s:
        assert source_health(s, clock.now)[0].refused_since is None


def test_results_give_every_models_current_health_in_one_call(plant: Database) -> None:
    from pmp.api.results import _results

    _rules(plant, AlertRuleSpec(RuleKind.DI, 10, 20, persistence_n=2, persistence_m=2))
    _run(_scheduler(plant), 2)
    with plant.session() as s:
        (model,) = _results(s, "SITE-A", UrgencyBands()).models
        assert _results(s, "EQ-1", UrgencyBands()).models == [model]
    assert (model.asset, model.model, model.band, model.status) == (
        "EQ-1",
        "main v1",
        "Alert",
        "Running",
    )
    assert (model.active_alerts, model.urgency) == (1, None)  # no forecast run yet
    assert model.di is not None
    assert model.health is not None
    assert model.last_cycle == LIVE + timedelta(minutes=2)
