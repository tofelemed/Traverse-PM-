"""Model review requests (UC-13 2a, UC-09 3a): raised by a false-alert closure, a shelve
for an operating condition outside training, or by hand; closed by a deployment or a note."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import text

from pmp.alerting import get_alerts, shelve
from pmp.cases import (
    CaseError,
    ModeEvidence,
    Outcome,
    add_action,
    close_case,
    complete_action,
    create_case,
    mode_evidence,
    update_case,
)
from pmp.core import AccessDeniedError, Actor, Database
from pmp.dataquality import RuleScope, save_rule_set
from pmp.diagnostics import Direction, ModeSpec, Symptom, save_mode
from pmp.modelling import (
    Action,
    ModelError,
    ReviewAction,
    ReviewSource,
    get_model,
    list_reviews,
    open_review_counts,
    request_review,
    resolve_review,
)
from pmp.modelling import (
    change_status as change_model_status,
)
from pmp.registry import RoleSpec, upsert_asset_type, upsert_role
from tests.integration.test_alerts import _raise_one
from tests.integration.test_cases import actor, db  # noqa: F401  (db is a fixture)
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration
NOW = LIVE + timedelta(minutes=5)


def test_a_false_alert_closure_asks_for_a_review_of_the_model(db: Database) -> None:  # noqa: F811
    alert_id = _raise_one(db)
    ana = actor(db, "ana")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, ana, case.id, assignee_id=ana.user_id, now=NOW)  # assigning starts it
        acting = add_action(
            s, ana, case.id, "Check the operating mode", owner_id=ana.user_id, now=NOW
        )
        complete_action(s, ana, case.id, acting.actions[0].id, now=NOW)  # now Monitoring
        closed = close_case(s, ana, case.id, Outcome.FALSE_ALERT, now=NOW)
        model_id = get_model(s, "EQ-1", "main").id
        (review,) = list_reviews(s, model_id=model_id)
    assert closed.review_requested
    assert review.source is ReviewSource.CASE
    assert review.case_id == case.id
    assert review.reason.startswith(f"Case C-{case.id:04d}")
    assert review.requested_by == ana.user_id
    assert review.open


def test_a_shelve_for_an_unseen_operating_condition_can_ask_for_a_retrain(
    db: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(db)
    ana = actor(db, "ana")
    with db.session() as s:
        shelve(s, ana, [alert_id], NOW, reason="Turndown", duration=timedelta(hours=8))
        model_id = get_model(s, "EQ-1", "main").id
        reason = f"Alert A-{alert_id} shelved: turndown not in training"
        first = request_review(
            s, ana, model_id, reason, now=NOW, source=ReviewSource.ALERT, alert_id=alert_id
        )
        again = request_review(
            s, ana, model_id, reason, now=NOW, source=ReviewSource.ALERT, alert_id=alert_id
        )
        assert again.id == first.id  # one open request per alert
        assert open_review_counts(s) == {model_id: 1}


def test_a_model_engineer_closes_a_request_and_a_deployment_closes_the_rest(
    db: Database,  # noqa: F811
) -> None:
    ana = actor(db, "ana")
    with db.session() as s:
        model = get_model(s, "EQ-1", "main")
        by_hand = request_review(s, ana, model.id, "Limits too tight at night", now=NOW)
        other = request_review(s, ana, model.id, "Retrain after the overhaul", now=NOW)
        with pytest.raises(AccessDeniedError):
            resolve_review(s, ana, by_hand.id, "Done", now=NOW)  # analysts cannot
        with pytest.raises(ModelError, match="note"):
            resolve_review(s, ACTOR, by_hand.id, "  ", now=NOW)
        done = resolve_review(s, ACTOR, by_hand.id, "Warning raised to 18 %", now=NOW)
        assert done.resolution == "Warning raised to 18 %"
        assert not done.open
        with pytest.raises(ModelError, match="already closed"):
            resolve_review(s, ACTOR, by_hand.id, "Again", now=NOW)
        # Pausing and resuming is no answer: the request stays open.
        change_model_status(s, ACTOR, "EQ-1", "main", Action.PAUSE)
        change_model_status(s, ACTOR, "EQ-1", "main", Action.RESUME)
        assert [r.id for r in list_reviews(s, model_id=model.id)] == [other.id]
        # A version deployed answers it (the version is put back to Validated to redeploy).
        s.execute(
            text("UPDATE model_version SET status = 'Validated' WHERE id = :v"),
            {"v": model.latest.id},
        )
        change_model_status(s, ACTOR, "EQ-1", "main", Action.DEPLOY)
        assert list_reviews(s, model_id=model.id) == []
        (answered,) = [
            r for r in list_reviews(s, model_id=model.id, open_only=False) if r.id == other.id
        ]
        assert answered.resolution == f"Version {model.latest.version} deployed"


def test_viewers_cannot_ask_for_a_review(db: Database) -> None:  # noqa: F811
    vic = actor(db, "vic")
    with db.session() as s:
        model_id = get_model(s, "EQ-1", "main").id
        with pytest.raises(AccessDeniedError):
            request_review(s, vic, model_id, "Please retrain", now=NOW)


def _monitored_case(db: Database, alert_id: int) -> tuple[int, Actor]:  # noqa: F811
    """A case on the alert, worked through to Monitoring by the analyst."""
    ana = actor(db, "ana")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, ana, case.id, assignee_id=ana.user_id, now=NOW)
        acting = add_action(s, ana, case.id, "Inspect", owner_id=ana.user_id, now=NOW)
        complete_action(s, ana, case.id, acting.actions[0].id, now=NOW)
    return case.id, ana


def test_a_known_condition_asks_for_a_retrain(db: Database) -> None:  # noqa: F811
    """PHI-001 §13.2: add the condition to training or the operating mode; retrain."""
    case_id, ana = _monitored_case(db, _raise_one(db))
    with db.session() as s:
        close_case(s, ana, case_id, Outcome.KNOWN_CONDITION, now=NOW)
        (review,) = list_reviews(s, model_id=get_model(s, "EQ-1", "main").id)
    assert review.action is ReviewAction.RETRAIN
    assert review.reason.endswith("and retrain.")


def test_a_sensor_issue_asks_for_the_sensor_rules_and_a_rule_set_answers_it(
    db: Database,  # noqa: F811
) -> None:
    case_id, ana = _monitored_case(db, _raise_one(db))  # a DI alert: the sensor is chosen
    with db.session() as s:
        tag_id = get_model(s, "EQ-1", "main").latest.sensors[1].tag_id
        with pytest.raises(CaseError, match="Choose the sensor"):
            close_case(s, ana, case_id, Outcome.SENSOR_ISSUE, now=NOW)
    with db.session() as s, pytest.raises(CaseError, match="not a sensor"):
        close_case(s, ana, case_id, Outcome.SENSOR_ISSUE, now=NOW, sensor_ids=[999_999])
    with db.session() as s:
        closed = close_case(s, ana, case_id, Outcome.SENSOR_ISSUE, now=NOW, sensor_ids=[tag_id])
        (review,) = list_reviews(s, sensors_only=True)
    assert closed.review_requested
    assert (review.action, review.tag_id, review.model_id) == (ReviewAction.DQ_RULES, tag_id, None)
    with db.session() as s:
        save_rule_set(s, ACTOR, RuleScope.tag(tag_id), {"spike_pct": 30})
        assert list_reviews(s, sensors_only=True) == []
        (done,) = list_reviews(s, sensors_only=True, open_only=False)
    assert done.resolution is not None
    assert done.resolution.startswith("Data-quality rules saved")


def test_a_true_finding_records_the_dcs_alarm_and_feeds_the_library(
    db: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(db)
    case_id, ana = _monitored_case(db, alert_id)
    with db.session() as s:
        upsert_asset_type(s, ACTOR, code="pump", name="Pump")
        upsert_role(s, ACTOR, "pump", RoleSpec("brg_temp", "Bearing temperature", "°C"))
        mode = save_mode(
            s,
            ACTOR,
            "pump",
            ModeSpec("wear", "Bearing wear", (Symptom("brg_temp", Direction.UP, 1.0),)),
        )
        raised = get_alerts(s, [alert_id])[0].raised_at
        with pytest.raises(CaseError, match="before the case's first alert"):
            close_case(
                s,
                ana,
                case_id,
                Outcome.TRUE_FINDING,
                mode.id,
                now=raised + timedelta(days=5),
                dcs_alarm_at=raised - timedelta(hours=1),
            )
    with db.session() as s:
        closed = close_case(
            s,
            ana,
            case_id,
            Outcome.TRUE_FINDING,
            mode.id,
            now=raised + timedelta(days=5),
            dcs_alarm_at=raised + timedelta(hours=52),
        )
        evidence = mode_evidence(s, [mode.id])[mode.id]
    assert closed.dcs_alarm_at == raised + timedelta(hours=52)
    assert not closed.review_requested
    assert evidence == ModeEvidence(confirmed=1, before_failure=1, median_lead_h=52.0)
