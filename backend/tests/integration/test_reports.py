"""Case-history performance indicators (PHI-001 §13.2)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import text

from pmp.alerting import get_alerts
from pmp.cases import Outcome, close_case
from pmp.core import Database
from pmp.diagnostics import Direction, ModeSpec, Symptom, save_mode
from pmp.registry import RoleSpec, upsert_asset_type, upsert_role
from pmp.reporting import Breakdown, breakdown, case_indicators, repeated_findings
from tests.integration.test_alerts import _raise_one
from tests.integration.test_cases import db  # noqa: F401  (db is a fixture)
from tests.integration.test_model_reviews import NOW, _monitored_case
from tests.integration.test_scoring_cycle import ACTOR, deployed  # noqa: F401  (a fixture)

pytestmark = pytest.mark.integration


def test_a_false_alert_counts_against_the_model_weeks_scored(db: Database) -> None:  # noqa: F811
    alert_id = _raise_one(db)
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
    assert (found.alerts, found.false_alerts, found.cases_closed) == (1, 1, 1)
    assert found.false_share == 1.0
    assert found.model_weeks > 0  # the cycles the model was scored normally
    assert found.false_per_model_week == pytest.approx(1 / found.model_weeks)
    assert found.median_cycle_h is not None
    assert (found.true_findings, found.accuracy, found.median_lead_h) == (0, None, None)
    assert (hidden.alerts, hidden.cases_closed, hidden.model_weeks) == (0, 0, 0)


def test_a_true_finding_gives_the_lead_time_and_an_avoided_event(db: Database) -> None:  # noqa: F811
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
        closed_at = raised + timedelta(days=5)
        close_case(
            s,
            ana,
            case_id,
            Outcome.TRUE_FINDING,
            mode.id,
            now=closed_at,
            dcs_alarm_at=raised + timedelta(hours=52),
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
    assert found.median_lead_h == 52.0
    assert found.accuracy is None  # the equipment had no failure modes ranked at the time
