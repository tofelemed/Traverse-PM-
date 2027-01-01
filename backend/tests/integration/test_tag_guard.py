"""Registry changes that would break models in service (PHI-001 §5.3, §7).

EQ-1 / main is the scoring tests' deployed model; its tags are TAGS on gw-1.
"""

from __future__ import annotations

import pytest

from pmp.core import Database
from pmp.modelling import Action, change_status, get_model, list_reviews
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    RegistryError,
    RoleSpec,
    TagSpec,
    list_tags,
    upsert_asset,
    upsert_asset_type,
    upsert_role,
    upsert_tag,
)
from tests.integration.stored import forget_samples
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    TAGS,
    deployed,
)

pytestmark = pytest.mark.integration


def _spec(name: str, asset: str = "EQ-1", unit: str = "count", **alarms: float | None) -> TagSpec:
    return TagSpec("gw-1", name, asset, unit, 0.0, 400.0, 60, **alarms)  # type: ignore[arg-type]


def _clear_history(db: Database, name: str) -> None:
    """A tag's unit can change only before it has history (data governance G15)."""
    with db.session() as s:
        (tag_id,) = (t.id for t in list_tags(s) if t.source_name == name)
    forget_samples(db, tag_id)


def _other_pump(db: Database) -> None:
    with db.session() as s:
        upsert_asset(
            s, ACTOR, AssetSpec("EQ-2", "Pump 2", AssetLevel.EQUIPMENT, "SITE-A", Criticality.B)
        )


def test_a_tag_used_by_a_model_in_service_does_not_move(deployed: Database) -> None:  # noqa: F811
    _other_pump(deployed)
    with deployed.session() as s, pytest.raises(RegistryError, match="EQ-1 / main v1"):
        upsert_tag(s, ACTOR, _spec(TAGS[0], "EQ-2"))
    with deployed.session() as s:
        change_status(s, ACTOR, "EQ-1", "main", Action.RETIRE)
    with deployed.session() as s:
        upsert_tag(s, ACTOR, _spec(TAGS[0], "EQ-2"))  # nothing in service reads it now
        assert {t.source_name for t in list_tags(s, "EQ-2")} == {TAGS[0]}


def test_a_tag_with_history_keeps_its_unit(deployed: Database) -> None:  # noqa: F811
    for confirm in (False, True):
        with deployed.session() as s, pytest.raises(RegistryError, match="has history stored in"):
            upsert_tag(s, ACTOR, _spec(TAGS[0], unit="%"), confirm_unit_change=confirm)
    with deployed.session() as s:
        tag = next(t for t in list_tags(s, "EQ-1") if t.source_name == TAGS[0])
    assert tag.unit == "count"


def test_a_unit_change_needs_confirmation_and_asks_for_a_retrain(
    deployed: Database,  # noqa: F811
) -> None:
    _clear_history(deployed, TAGS[0])
    with deployed.session() as s:
        upsert_tag(s, ACTOR, _spec(TAGS[0], alarm_hi=300.0))
    with deployed.session() as s, pytest.raises(RegistryError, match="needs confirmation"):
        upsert_tag(s, ACTOR, _spec(TAGS[0], unit="%", alarm_hi=300.0))
    with deployed.session() as s:
        upsert_tag(s, ACTOR, _spec(TAGS[0], unit="%", alarm_hi=300.0), confirm_unit_change=True)
    with deployed.session() as s:
        tag = next(t for t in list_tags(s, "EQ-1") if t.source_name == TAGS[0])
        assert (tag.unit, tag.alarm_hi) == ("%", None)  # written in the old unit
        model = get_model(s, "EQ-1", "main")
        reasons = [r.reason for r in list_reviews(s, model_id=model.id)]
    assert len(reasons) == 1
    assert "from count to %" in reasons[0]


def test_alarm_limits_given_with_a_unit_change_are_kept(deployed: Database) -> None:  # noqa: F811
    _clear_history(deployed, TAGS[0])
    with deployed.session() as s:
        upsert_tag(s, ACTOR, _spec(TAGS[0], alarm_hi=300.0))
        upsert_tag(s, ACTOR, _spec(TAGS[0], unit="%", alarm_hi=250.0), confirm_unit_change=True)
        tag = next(t for t in list_tags(s, "EQ-1") if t.source_name == TAGS[0])
    assert tag.alarm_hi == 250.0


def test_alarm_limits_are_checked(deployed: Database) -> None:  # noqa: F811
    with deployed.session() as s:
        with pytest.raises(RegistryError, match="outside the instrument range"):
            upsert_tag(s, ACTOR, _spec(TAGS[1], alarm_hi=500.0))
        with pytest.raises(RegistryError, match="must be below alarm high"):
            upsert_tag(s, ACTOR, _spec(TAGS[1], alarm_lo=200.0, alarm_hi=100.0))
        upsert_tag(s, ACTOR, _spec(TAGS[1], alarm_lo=10.0, alarm_hi=390.0))
        tag = next(t for t in list_tags(s, "EQ-1") if t.source_name == TAGS[1])
    assert (tag.alarm_lo, tag.alarm_hi) == (10.0, 390.0)
    with deployed.session() as s:
        with pytest.raises(RegistryError, match=r"alarm high \(390\) must be below trip high"):
            upsert_tag(s, ACTOR, _spec(TAGS[1], alarm_hi=390.0, trip_hi=380.0))
        with pytest.raises(RegistryError, match=r"trip low \(20\) must be below alarm low"):
            upsert_tag(s, ACTOR, _spec(TAGS[1], trip_lo=20.0, alarm_lo=10.0))
        upsert_tag(s, ACTOR, _spec(TAGS[1], trip_lo=5.0, alarm_hi=380.0, trip_hi=390.0))
        tag = next(t for t in list_tags(s, "EQ-1") if t.source_name == TAGS[1])
    assert (tag.trip_lo, tag.alarm_lo, tag.trip_hi) == (5.0, None, 390.0)


def test_equipment_with_mapped_tags_keeps_its_type(deployed: Database) -> None:  # noqa: F811
    _clear_history(deployed, TAGS[2])
    with deployed.session() as s:
        for code in ("pump", "fan"):
            upsert_asset_type(s, ACTOR, code=code, name=code.title())
        upsert_role(s, ACTOR, "pump", RoleSpec("flow", "Flow", "m³/h"))
        typed = AssetSpec(
            "EQ-1", "Pump", AssetLevel.EQUIPMENT, "SITE-A", Criticality.A, asset_type_code="pump"
        )
        upsert_asset(s, ACTOR, typed)
        flow = _spec(TAGS[2], unit="m³/h")
        upsert_tag(s, ACTOR, flow, role_code="flow", confirm_unit_change=True)
    with deployed.session() as s, pytest.raises(RegistryError, match="remove those mappings"):
        upsert_asset(
            s,
            ACTOR,
            AssetSpec(
                "EQ-1", "Pump", AssetLevel.EQUIPMENT, "SITE-A", Criticality.A, asset_type_code="fan"
            ),
        )
