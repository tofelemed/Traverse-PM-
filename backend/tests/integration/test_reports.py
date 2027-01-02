"""Case-history performance indicators (PHI-001 §13.2)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from pmp.alerting import (
    AlertError,
    AlertQuery,
    Judgement,
    alert_history,
    get_alerts,
    judge,
    search_alerts,
)
from pmp.cases import (
    Announcement,
    CaseError,
    CaseStatus,
    Outcome,
    add_action,
    change_status,
    close_case,
    complete_action,
    create_case,
    mode_evidence,
    report_failure,
    update_case,
    work_effect,
)
from pmp.core import AccessDeniedError, Database
from pmp.diagnostics import Direction, ModeSpec, Symptom, save_mode
from pmp.modelling import ReviewAction, list_maintenance, list_reviews
from pmp.modelling.reviews import resolve_on_deploy
from pmp.registry import RoleSpec, upsert_asset_type, upsert_role
from pmp.reporting import (
    Breakdown,
    Indicators,
    breakdown,
    case_indicators,
    repeated_findings,
)
from tests.integration.stored import give_type
from tests.integration.test_alerts import _raise_alert
from tests.integration.test_cases import actor, copy_alert, db  # noqa: F401  (a fixture)
from tests.integration.test_model_reviews import NOW, _monitored_case
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration


def test_a_false_alert_counts_against_the_model_weeks_scored(db: Database) -> None:  # noqa: F811
    alert_id = _raise_alert(db)
    case_id, ana = _monitored_case(db, alert_id)
    with db.session() as s:
        close_case(s, ana, case_id, Outcome.FALSE_ALERT, now=NOW)
        raised = get_alerts(s, [alert_id])[0].raised_at
        found = case_indicators(
            s, raised - timedelta(days=1), NOW + timedelta(days=1), lambda _: True
        )
        hidden = case_indicators(
            s, raised - timedelta(days=1), NOW + timedelta(days=1), lambda _: False
        )
    assert (found.alerts, found.judged, found.false_alerts, found.cases_closed) == (1, 1, 1, 1)
    assert found.false_share == 1.0
    assert found.model_weeks > 0  # the cycles the model was scored normally
    assert found.false_per_model_week == pytest.approx(1 / found.model_weeks)
    assert found.median_cycle_h is not None
    assert (found.true_findings, found.accuracy, found.median_lead_h) == (0, None, None)
    assert (hidden.alerts, hidden.cases_closed, hidden.model_weeks) == (0, 0, 0)


def test_a_true_finding_gives_the_lead_time_and_an_avoided_event(db: Database) -> None:  # noqa: F811
    alert_id = _raise_alert(db)
    case_id, ana = _monitored_case(db, alert_id)
    with db.session() as s:
        mode = _wear(s)
        raised = get_alerts(s, [alert_id])[0].raised_at
        closed_at = raised + timedelta(days=5)
        close_case(
            s,
            ana,
            case_id,
            Outcome.TRUE_FINDING,
            mode,
            now=closed_at,
            dcs_alarm_at=raised + timedelta(hours=52),
            avoided=True,
            value_estimate=40_000.0,
            value_basis="Two days of reduced load",
        )
        found = case_indicators(
            s, raised - timedelta(days=1), closed_at + timedelta(days=1), lambda _: True
        )
        window = (raised - timedelta(days=1), closed_at + timedelta(days=1), lambda _: True)
        (pump,) = breakdown(s, *window, Breakdown.TYPE)
        months = breakdown(s, *window, Breakdown.MONTH)
        assert repeated_findings(s, *window) == []  # once is not repeated
        s.execute(
            text(
                'INSERT INTO "case" (title, asset_id, status, priority, created_at, '
                "updated_at, closed_at, outcome, confirmed_mode_id, snapshot, "
                "functional_failure_at)"
                " SELECT title, asset_id, status, priority, created_at, updated_at, "
                "closed_at + interval '1 hour', outcome, confirmed_mode_id, snapshot, closed_at "
                'FROM "case" WHERE id = :id'
            ),
            {"id": case_id},
        )
        (again,) = repeated_findings(s, *window)
        assert repeated_findings(s, *window[:2], lambda _: False) == []
    assert (pump.indicators.true_findings, pump.indicators.alerts) == (1, 1)
    assert pump.indicators.model_weeks == pytest.approx(found.model_weeks)
    assert sum(m.indicators.true_findings for m in months) == 1
    assert (again.count, again.failures, again.asset_code) == (2, 1, "EQ-1")
    assert (found.true_findings, found.false_alerts, found.avoided) == (1, 0, 1)
    assert (found.value, found.valued) == (40_000.0, 1)
    assert found.median_lead_h == 52.0
    assert found.detected_late == 0
    assert set(found.failures.values()) == {0}  # the equipment did not fail
    assert found.accuracy is None  # the equipment had no failure modes ranked at the time


def _wear(s: Session) -> int:
    upsert_asset_type(s, ACTOR, code="pump", name="Pump")
    upsert_role(s, ACTOR, "pump", RoleSpec("brg_temp", "Bearing temperature", "°C"))
    give_type(s, "pump")
    symptom = Symptom("brg_temp", Direction.UP, 1.0)
    return save_mode(s, ACTOR, "pump", ModeSpec("wear", "Bearing wear", (symptom,))).id


def _everything(s: Session, start: datetime, end: datetime) -> Indicators:
    return case_indicators(s, start - timedelta(days=1), end + timedelta(days=1), lambda _: True)


def test_a_late_detection_has_a_negative_lead_time_and_avoids_nothing(db: Database) -> None:  # noqa: F811
    alert_id = _raise_alert(db)
    case_id, ana = _monitored_case(db, alert_id)
    with db.session() as s:
        mode = _wear(s)
        raised = get_alerts(s, [alert_id])[0].raised_at
        failed = raised - timedelta(hours=6)
        with pytest.raises(CaseError, match="failed, so the event was not avoided"):
            close_case(
                s, ana, case_id, Outcome.TRUE_FINDING, mode,
                now=NOW, functional_failure_at=failed, avoided=True,
            )  # fmt: skip
        closed = close_case(
            s, ana, case_id, Outcome.TRUE_FINDING, mode, now=NOW, functional_failure_at=failed
        )
        found = _everything(s, raised, NOW)
        evidence = mode_evidence(s, [mode])[mode]
        (review,) = list_reviews(s)
    assert found.median_lead_h == pytest.approx(-6, abs=0.01)
    assert (found.detected_late, found.avoided) == (1, 0)
    assert found.failures == {
        Announcement.ANNOUNCED: 0, Announcement.LATE: 1, Announcement.MISSED: 0
    }  # fmt: skip
    assert (evidence.before_failure, evidence.median_lead_h) == (0, found.median_lead_h)
    assert closed.review_requested
    assert "before the alert" in review.reason


def test_a_failure_nobody_announced_is_reported_and_counts_as_missed(db: Database) -> None:  # noqa: F811
    ana = actor(db, "ana")
    failed = NOW - timedelta(hours=3)
    with db.session() as s:
        mode = _wear(s)
        with pytest.raises(CaseError, match="in the future"):
            report_failure(s, ana, "EQ-1", NOW + timedelta(hours=1), now=NOW)
        case = report_failure(s, ana, "EQ-1", failed, now=NOW)
        assert (case.title, case.alert_ids, case.functional_failure_at) == (
            "EQ-1 failure", (), failed,
        )  # fmt: skip
        update_case(s, ana, case.id, assignee_id=ana.user_id, now=NOW)
        change_status(s, ana, case.id, CaseStatus.MONITORING, now=NOW)
        with pytest.raises(CaseError, match="closes as a true finding"):
            close_case(s, ana, case.id, Outcome.FALSE_ALERT, now=NOW)
        closed = close_case(s, ana, case.id, Outcome.TRUE_FINDING, mode, now=NOW)
        found = _everything(s, failed, NOW)
        (review,) = list_reviews(s)
    assert closed.functional_failure_at == failed  # kept from the report
    assert found.failures[Announcement.MISSED] == 1
    assert found.lead_times_h == ()  # nothing announced it, so there is no lead time
    assert "no alert announced" in review.reason
    with db.session() as s, pytest.raises(AccessDeniedError):
        report_failure(s, actor(db, "vic"), "EQ-1", failed, now=NOW)


def test_the_false_alert_rate_counts_only_judged_alerts(db: Database) -> None:  # noqa: F811
    """An alert that ended without a case waits for a judgement; until then it is in neither
    side of the rate. Warnings are counted apart."""
    alert_id = _raise_alert(db)
    ola = actor(db, "ola")
    ended = copy_alert(db, alert_id)
    other = copy_alert(db, alert_id)
    with db.session() as s:
        raised = get_alerts(s, [alert_id])[0].raised_at
        s.execute(text("UPDATE alert SET severity = 'Warning' WHERE id = :id"), {"id": alert_id})
        waiting, _ = search_alerts(s, AlertQuery(open_only=False, to_judge=True))
        none_judged = _everything(s, raised, NOW)
        judge(s, ola, [ended], NOW, Judgement.FALSE, "The gauge was being cleaned")
        judge(s, ola, [other], NOW, Judgement.REAL)
        both = _everything(s, raised, NOW)
        judge(s, ola, [ended], NOW, Judgement.OUTAGE)  # a later judgement replaces the first
        corrected = _everything(s, raised, NOW)
        left, _ = search_alerts(s, AlertQuery(open_only=False, to_judge=True))
        history = [(e.action, e.comment) for e in alert_history(s, ended)]
        with pytest.raises(AlertError, match="warning"):
            judge(s, ola, [alert_id], NOW, Judgement.FALSE)
    assert {a.id for a in waiting} == {ended, other}
    assert (none_judged.alerts, none_judged.warnings, none_judged.judged) == (2, 1, 0)
    assert none_judged.false_share is None
    assert none_judged.false_per_model_week is None
    assert (both.judged, both.false_alerts, both.false_share) == (2, 1, 0.5)
    assert (corrected.judged, corrected.false_alerts) == (2, 0)
    assert left == []
    assert history == [
        ("judge", "False alert. The gauge was being cleaned"),
        ("judge", "Stop, start or maintenance."),
    ]
    with db.session() as s, pytest.raises(AccessDeniedError):
        judge(s, actor(db, "vic"), [ended], NOW, Judgement.REAL)


def test_an_active_alert_cannot_be_judged(db: Database) -> None:  # noqa: F811
    alert_id = _raise_alert(db)
    with db.session() as s:
        s.execute(text("UPDATE alert SET condition_active = true WHERE id = :id"), {"id": alert_id})
        with pytest.raises(AlertError, match="still active"):
            judge(s, ACTOR, [alert_id], NOW, Judgement.REAL)


def test_a_finding_outside_the_library_asks_for_the_mode_and_a_new_baseline(
    db: Database,  # noqa: F811
) -> None:
    alert_id = _raise_alert(db)
    case_id, ana = _monitored_case(db, alert_id)
    with db.session() as s:
        with pytest.raises(CaseError, match="either a failure mode of the library"):
            close_case(
                s, ana, case_id, Outcome.TRUE_FINDING, _wear(s), now=NOW, mode_other="Seal leak"
            )
        closed = close_case(
            s,
            ana,
            case_id,
            Outcome.TRUE_FINDING,
            now=NOW,
            mode_other=" Mechanical seal leak ",
            baseline_changed=True,
        )
        reviews = {r.action: r.reason for r in list_reviews(s)}
        model_id = get_alerts(s, [alert_id])[0].model_id
        answered = resolve_on_deploy(s, ACTOR, model_id, 2, NOW)
        left = [r.action for r in list_reviews(s)]
        (judged,) = get_alerts(s, [alert_id])
        (work,) = list_maintenance(s, closed.asset_id)
    assert (closed.mode_other, closed.confirmed_mode_id) == ("Mechanical seal leak", None)
    assert set(reviews) == {ReviewAction.RETRAIN, ReviewAction.LIBRARY}
    assert "Mechanical seal leak" in reviews[ReviewAction.LIBRARY]
    assert (answered, left) == (1, [ReviewAction.LIBRARY])  # a new version adds no mode
    assert judged.judgement is Judgement.REAL
    # The time of the fault is on record, so that no model learns it as normal.
    assert (work.case_id, work.description, work.new_baseline) == (case_id, closed.title, True)
    assert work.fault_from is not None
    assert work.end_at is not None
    assert work.fault_from <= min(judged.raised_at, work.start_at) <= work.end_at <= NOW


def test_work_done_before_the_failure_did_not_repair_it(db: Database) -> None:  # noqa: F811
    """The repair was recorded as ended before the failure, which a model then learnt as normal."""
    alert_id = _raise_alert(db)
    case_id, ana = _monitored_case(db, alert_id)
    failed, closed = NOW + timedelta(days=2), NOW + timedelta(days=4)
    with db.session() as s:
        raised = get_alerts(s, [alert_id])[0].raised_at
        ordered = add_action(s, ana, case_id, "Order the bearing", now=NOW).actions[-1]
        complete_action(s, ana, case_id, ordered.id, now=NOW + timedelta(hours=2))
        case = close_case(
            s, ana, case_id, Outcome.TRUE_FINDING, _wear(s),
            now=closed, functional_failure_at=failed,
        )  # fmt: skip
        (work,) = list_maintenance(s, case.asset_id)
    assert (work.fault_from, work.start_at, work.end_at) == (raised, failed, closed)


def test_the_effect_of_the_work_compares_the_deviation_before_and_after(db: Database) -> None:  # noqa: F811
    alert_id = _raise_alert(db)
    with db.session() as s:
        case = create_case(s, ACTOR, [alert_id], now=NOW)
        before_any = work_effect(s, case.id, NOW)
        case = add_action(s, ACTOR, case.id, "Clean the cooler", now=NOW)
        done = LIVE + timedelta(minutes=2)
        complete_action(s, ACTOR, case.id, case.actions[0].id, now=done)
        found = work_effect(s, case.id, LIVE + timedelta(hours=1))
    assert (before_any.last_done, before_any.models[0].after) == (None, None)
    (model,) = found.models
    assert (found.first_done, found.last_done) == (done, done)
    assert model.before is not None
    assert model.before > 0
    assert found.active_alerts in ((), (alert_id,))
    assert model.running_h < found.watch_h
