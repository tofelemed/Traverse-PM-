"""The latest date to act against PostgreSQL: the earliest end of the forecast, less the days
for parts and crew (on-condition maintenance must fit in the P-F interval)."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from pmp.cases import (
    CaseError,
    CaseStatus,
    Outcome,
    add_action,
    add_mode_tasks,
    close_case,
    complete_action,
    create_case,
    deadlines,
    get_case,
    mode_evidence,
    update_case,
)
from pmp.content import MODES_FILE
from pmp.core import Database
from pmp.diagnostics import import_library, list_modes, set_lead_days
from pmp.registry import sync_library
from tests.integration.test_alerts import _raise_one
from tests.integration.test_cases import NOW, actor, db  # noqa: F401  (db is a fixture)
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration


def _forecast(db: Database, alert_id: int, lower_h: float) -> None:  # noqa: F811
    with db.session() as s:
        s.execute(
            text(
                "INSERT INTO forecast (model_id, version_id, alert_id, target, threshold_kind, "
                "threshold, direction, window_days, at, params, points, valid, lower_h, "
                "median_h, upper_h, urgency, series) SELECT model_id, version_id, id, 'di', "
                "'custom', 300, 1, 7, :at, '{}', 100, true, :h, :h + 24, :h + 48, 'Medium', "
                "'{}' FROM alert WHERE id = :id"
            ),
            {"id": alert_id, "h": lower_h, "at": LIVE},
        )


def _act_by(db: Database, case_id: int) -> date | None:  # noqa: F811
    with db.session() as s:
        found = deadlines(s, [get_case(s, case_id)])
    return found[case_id].act_by if found else None


def test_the_work_starts_the_days_for_parts_and_crew_before_the_limit(
    db: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(db)
    ana = actor(db, "ana")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
    assert _act_by(db, case.id) is None  # nothing forecast yet
    _forecast(db, alert_id, 240)
    limit = (LIVE + timedelta(hours=240)).date()
    assert _act_by(db, case.id) == limit
    with db.session() as s:
        changed = update_case(s, ana, case.id, lead_days=6, now=NOW)
    assert changed.activities[-1].body == "Days for parts and crew 6"
    assert _act_by(db, case.id) == limit - timedelta(days=6)
    with db.session() as s, pytest.raises(CaseError, match="from 0 to 365"):
        update_case(s, ana, case.id, lead_days=400, now=NOW)

    _forecast(db, alert_id, 24 * 31)
    assert _act_by(db, case.id) is None  # not within the horizon


def test_no_date_once_the_alert_has_returned_or_the_work_is_done(
    db: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(db)
    ana = actor(db, "ana")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, ana, case.id, assignee_id=ana.user_id, now=NOW)
        acting = add_action(s, ana, case.id, "Replace the bearing", now=NOW)
    _forecast(db, alert_id, 240)
    with db.session() as s:
        s.execute(text("UPDATE alert SET condition_active = false WHERE id = :i"), {"i": alert_id})
    assert _act_by(db, case.id) is None
    with db.session() as s:
        s.execute(text("UPDATE alert SET condition_active = true WHERE id = :i"), {"i": alert_id})
    assert _act_by(db, case.id) is not None
    with db.session() as s:
        done = complete_action(s, ana, case.id, acting.actions[0].id, now=NOW)
    assert done.status is CaseStatus.MONITORING
    assert _act_by(db, case.id) is None


def test_a_case_takes_the_days_of_its_failure_mode_which_learns_the_pf_interval(
    db: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(db)
    ana = actor(db, "ana")
    with db.session() as s:
        sync_library(s)
        s.execute(text("TRUNCATE failure_mode RESTART IDENTITY CASCADE"))
        import_library(s, ACTOR, json.loads(MODES_FILE.read_text(encoding="utf-8")))
        mode = next(m for m in list_modes(s) if m.spec.tasks)
        assert mode.lead_days is None
        assert set_lead_days(s, ACTOR, mode.id, 12).lead_days == 12
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, ana, case.id, assignee_id=ana.user_id, now=NOW)
        assert add_mode_tasks(s, ana, case.id, mode.id, now=NOW).lead_days == 12
        update_case(s, ana, case.id, lead_days=3, now=NOW)
        kept = add_mode_tasks(s, ana, case.id, mode.id, now=NOW)
        assert kept.lead_days == 3  # its own days stay
        for a in kept.actions:
            complete_action(s, ana, case.id, a.id, now=NOW)
        raised = s.execute(
            text("SELECT raised_at FROM alert WHERE id = :i"), {"i": alert_id}
        ).scalar_one()
        failed = raised + timedelta(hours=3)
        close_case(
            s, ana, case.id, Outcome.TRUE_FINDING, mode.id, functional_failure_at=failed,
            now=failed + timedelta(hours=1),
        )  # fmt: skip
    with db.session() as s:
        assert mode_evidence(s, [mode.id])[mode.id].pf_h == (3.0,)
