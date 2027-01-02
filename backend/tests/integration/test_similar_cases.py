"""Past cases with the same failure mode (FR-DIA-05, FR-CAS-04) against PostgreSQL."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, text

from pmp.alerting import AlertRuleSpec, RuleKind
from pmp.cases import get_case, similar_to_case, similar_to_equipment
from pmp.cases.models import CaseRow
from pmp.core import Actor, Database
from pmp.diagnostics import Direction, ModeSpec, ModeView, Symptom, save_mode
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    TagSpec,
    assets_within,
    find_asset,
    get_asset,
    sync_library,
    upsert_asset,
    upsert_tag,
)
from tests.integration.stored import give_type
from tests.integration.test_alerts import DRIFTING, _rules, _run, _scheduler
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    LIVE,
    _write,
    deployed,
)

pytestmark = pytest.mark.integration
ACTOR = Actor.system()
DAY = datetime(2026, 5, 1, tzinfo=UTC)
PUMP = "centrifugal_pump"


def _asset(db: Database, code: str, site: str, kind: str = PUMP) -> int:
    with db.session() as s:
        upsert_asset(s, ACTOR, AssetSpec(site, site, AssetLevel.SITE))
        spec = AssetSpec(code, code, AssetLevel.EQUIPMENT, site, Criticality.B, kind)
        upsert_asset(s, ACTOR, spec)
        asset = find_asset(s, code)
        assert asset is not None
        return asset.id


def _mode(db: Database, code: str, role: str = "de_bearing_temp") -> ModeView:
    with db.session() as s:
        return save_mode(
            s, ACTOR, PUMP, ModeSpec(code, code.capitalize(), (Symptom(role, Direction.UP, 1),))
        )


def _case(
    db: Database, asset_id: int, mode_id: int | None, day: int, outcome: str = "true_finding"
) -> int:
    with db.session() as s:
        row = CaseRow(
            title="Past", status="Closed", priority="P2", asset_id=asset_id, outcome=outcome,
            confirmed_mode_id=mode_id, mode_other=None if mode_id else "Another",
            lessons=f"Lesson {day}", snapshot={}, closed_at=DAY + timedelta(days=day),
        )  # fmt: skip
        s.add(row)
        s.flush()
        return row.id


def _open_case(db: Database, asset_id: int, *likely: int) -> int:
    diagnosis = [{"mode_id": m, "score": 90.0, "supported": True} for m in likely]
    with db.session() as s:
        row = CaseRow(
            title="Now", status="Open", priority="P2", asset_id=asset_id,
            snapshot={"models": [{"diagnosis": diagnosis}]},
        )  # fmt: skip
        s.add(row)
        s.flush()
        return row.id


@pytest.fixture
def db(equipment_library: Database) -> Database:
    with equipment_library.session() as s:
        s.execute(text('TRUNCATE "case", failure_mode RESTART IDENTITY CASCADE'))
    return equipment_library


def test_this_equipment_comes_first_then_others_of_its_type_the_latest_first(db: Database) -> None:
    here, there, hidden = (
        _asset(db, "P-1", "SITE-A"), _asset(db, "P-2", "SITE-A"), _asset(db, "P-3", "SITE-B")
    )  # fmt: skip
    wear, leak = _mode(db, "wear").id, _mode(db, "leak").id
    old, new = _case(db, here, wear, 1), _case(db, here, wear, 2)
    other = [_case(db, there, wear, day) for day in (9, 8)]
    elsewhere = _case(db, hidden, wear, 7)
    _case(db, here, leak, 3)  # another mode
    _case(db, here, wear, 4, outcome="false_alert")
    _case(db, here, None, 5)
    now = _open_case(db, here, wear, leak)  # the first is the one the page names

    def found(case_id: int, *site: str) -> list[int]:
        with db.session() as s:
            scopes = [a.id for c in site if (a := find_asset(s, c))] if site else None
            rows = similar_to_case(s, get_case(s, case_id), assets_within(scopes), 50)
            assert {r.found for r in rows} <= {"Wear"}
            return [r.id for r in rows]

    assert found(now) == [new, old, *other, elsewhere]
    assert found(now, "SITE-A") == [new, old, *other]  # only what the user may see
    assert found(new) == [old, *other, elsewhere]  # a closed case: by the mode it confirmed
    assert found(_open_case(db, here)) == []  # nothing named: nothing to compare with


def test_one_query_for_all_the_rows(db: Database) -> None:
    here, wear = _asset(db, "P-1", "SITE-A"), _mode(db, "wear").id
    now = _open_case(db, here, wear)

    def queries() -> int:
        seen: list[str] = []
        count: Callable[..., None] = lambda _c, _cur, statement, *_: seen.append(statement)  # noqa: E731
        with db.session() as s:
            case = get_case(s, now)
            event.listen(db.engine, "before_cursor_execute", count)
            similar_to_case(s, case, assets_within(None), 50)
            event.remove(db.engine, "before_cursor_execute", count)
        return len(seen)

    _case(db, here, wear, 1)
    one = queries()
    for day in range(2, 7):
        _case(db, _asset(db, f"P-{day}", "SITE-A"), wear, day)
    assert queries() == one


def worn_pump(db: Database) -> ModeView:
    """EQ-1 becomes a pump whose readings name "wear" once `alert_on_wear` is called."""
    with db.session() as s:
        sync_library(s)
        s.execute(text('TRUNCATE "case", failure_mode RESTART IDENTITY CASCADE'))
        give_type(s, PUMP)
        s.execute(text("UPDATE tag SET unit = '°C' WHERE source_name = 'EQ1.T1'"))
        tag = TagSpec("gw-1", "EQ1.T1", "EQ-1", "°C", 0.0, 400.0, 60)
        upsert_tag(s, ACTOR, tag, role_code="de_bearing_temp")
    return _mode(db, "wear")


def alert_on_wear(db: Database) -> None:
    _rules(db, AlertRuleSpec(RuleKind.DI, 50, 80))
    drift = {name: (lambda i: 100.0 + 3.0 * (i + 1)) for name in DRIFTING}
    _write(db, LIVE + timedelta(minutes=60), 20, **drift)
    assert _run(_scheduler(db, minutes=55), 25)


def test_equipment_shows_them_while_an_alert_names_the_cause(
    deployed: Database,  # noqa: F811
) -> None:
    wear = worn_pump(deployed).id
    with deployed.session() as s:
        eq1 = get_asset(s, "EQ-1")
    past = _case(deployed, eq1.id, wear, 1)

    def found() -> list[int]:
        with deployed.session() as s:
            asset = find_asset(s, "EQ-1")
            assert asset is not None
            return [c.id for c in similar_to_equipment(s, asset, assets_within(None), 50)]

    assert found() == []  # no alert
    alert_on_wear(deployed)
    assert found() == [past]
    with deployed.session() as s:
        s.execute(text("UPDATE alert SET condition_active = false"))
    assert found() == []  # back to normal
