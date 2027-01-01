"""Open risk against PostgreSQL: the equipment with an active alert, by criticality and time."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import text

from pmp.cases import create_case, update_case
from pmp.core import Database
from pmp.prognostics import Urgency
from pmp.reporting import open_risks
from tests.integration.test_alerts import _raise_one
from tests.integration.test_cases import NOW, actor, db  # noqa: F401  (db is a fixture)
from tests.integration.test_latest_date import _forecast
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration


def test_an_equipment_with_an_active_alert_is_an_open_risk(db: Database) -> None:  # noqa: F811
    alert_id = _raise_one(db)
    with db.session() as s:
        assert open_risks(s, lambda _: True) == []  # a warning is no risk to report
        s.execute(text("UPDATE alert SET severity = 'Alert' WHERE id = :i"), {"i": alert_id})
    with db.session() as s:
        (risk,) = open_risks(s, lambda _: True)
        assert (risk.asset_code, risk.alert_id, risk.case) == ("EQ-1", alert_id, None)
        assert (risk.urgency, risk.limit_at) == (None, None)
        assert open_risks(s, lambda _: False) == []  # outside the caller's part of the plant

    _forecast(db, alert_id, 240)
    ana = actor(db, "ana")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, ana, case.id, lead_days=6, now=NOW)
    with db.session() as s:
        (risk,) = open_risks(s, lambda _: True)
    limit = LIVE + timedelta(hours=240)
    assert (risk.urgency, risk.limit_at) == (Urgency.MEDIUM, limit)
    assert risk.case is not None
    assert risk.case.id == case.id
    assert risk.act_by == (limit - timedelta(days=6)).date()

    with db.session() as s:
        s.execute(text("UPDATE alert SET condition_active = false WHERE id = :i"), {"i": alert_id})
        assert open_risks(s, lambda _: True) == []  # back to normal
