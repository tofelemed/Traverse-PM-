"""Open risk against PostgreSQL: the equipment with an active alert, by criticality and time."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import text

from pmp.cases import create_case, update_case
from pmp.core import Database
from pmp.diagnostics import set_lead_days
from pmp.prognostics import Urgency
from pmp.reporting import open_risks
from tests.integration.test_alerts import _raise_one
from tests.integration.test_cases import NOW, actor, db  # noqa: F401  (db is a fixture)
from tests.integration.test_latest_date import _forecast
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)
from tests.integration.test_similar_cases import alert_on_wear, worn_pump

pytestmark = pytest.mark.integration


def test_an_equipment_with_an_active_alert_is_an_open_risk(db: Database) -> None:  # noqa: F811
    alert_id = _raise_one(db)
    with db.session() as s:
        assert open_risks(s, lambda _: True, NOW) == []  # a warning is no risk to report
        s.execute(text("UPDATE alert SET severity = 'Alert' WHERE id = :i"), {"i": alert_id})
    with db.session() as s:
        (risk,) = open_risks(s, lambda _: True, NOW)
        assert (risk.asset_code, risk.alert_id, risk.case) == ("EQ-1", alert_id, None)
        assert (risk.forecast_at, risk.urgency, risk.limit_at) == (None, None, None)
        assert open_risks(s, lambda _: False) == []  # outside the caller's part of the plant

    _forecast(db, alert_id, 240)
    ana = actor(db, "ana")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, ana, case.id, lead_days=6, now=NOW)
    with db.session() as s:
        (risk,) = open_risks(s, lambda _: True, NOW)
    limit = LIVE + timedelta(hours=240)
    assert (risk.urgency, risk.limit_at) == (Urgency.MEDIUM, limit)
    assert risk.case is not None
    assert risk.case.id == case.id
    assert risk.act_by == (limit - timedelta(days=6)).date()

    # The urgency is that of now, not of the time of the forecast.
    with db.session() as s:
        (later,) = open_risks(s, lambda _: True, limit - timedelta(hours=5))
        assert (later.urgency, later.limit_at) == (Urgency.IMMEDIATE, limit)
        (earlier,) = open_risks(s, lambda _: True, limit - timedelta(hours=721))
        assert (earlier.forecast_at, earlier.urgency, earlier.limit_at) == (LIVE, None, None)

    with db.session() as s:
        s.execute(text("UPDATE alert SET condition_active = false WHERE id = :i"), {"i": alert_id})
        assert open_risks(s, lambda _: True, NOW) == []  # back to normal


def test_the_case_and_the_date_are_those_of_the_alert_with_the_nearest_limit(
    deployed: Database,  # noqa: F811
) -> None:
    """A limit 30 hours ahead showed the case and the date of another alert, 17 days later."""
    with deployed.session() as s:
        set_lead_days(s, ACTOR, worn_pump(deployed).id, 1)
    alert_on_wear(deployed)
    with deployed.session() as s:
        (held,) = s.scalars(text("SELECT id FROM alert")).all()
        near = s.scalars(
            text(
                "INSERT INTO alert (model_id, kind, tag_id, state, severity, priority,"
                " condition_active, raised_at, version_id, trace) SELECT model_id, 'sensor',"
                " (SELECT min(id) FROM tag), state, severity, priority, true, raised_at,"
                " version_id, trace FROM alert RETURNING id"
            )
        ).one()
    _forecast(deployed, held, 480)
    _forecast(deployed, near, 30)
    with deployed.session() as s:
        case = create_case(s, ACTOR, [held], now=NOW)
        update_case(s, ACTOR, case.id, lead_days=2, now=NOW)
    with deployed.session() as s:
        (risk,) = open_risks(s, lambda _: True, NOW)
    limit = LIVE + timedelta(hours=30)
    assert (risk.alert_id, risk.limit_at, risk.case) == (near, limit, None)
    assert risk.other_case is not None
    assert risk.other_case.id == case.id
    # By the days of the likely cause, as on the page of the equipment.
    assert (risk.lead_days, risk.act_by) == (1, limit.date() - timedelta(days=1))
