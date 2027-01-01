"""The plant-wide role catalogue, units of measure and ISO 14224 codes (data governance
G1, G4, G5, G6): one code means one measurement in one quantity on every type."""

from __future__ import annotations

import pytest

from pmp.core import Actor, Database
from pmp.diagnostics import Direction, LibraryError, ModeSpec, Symptom, save_mode
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    RegistryError,
    RoleSpec,
    TagSpec,
    create_role,
    find_tag,
    get_asset_type,
    get_role,
    list_asset_types,
    list_roles,
    upsert_asset,
    upsert_asset_type,
    upsert_role,
    upsert_tag,
)
from tests.integration.conftest import statements

pytestmark = pytest.mark.integration
ACTOR = Actor.system()


def _bearing(db: Database) -> None:
    with db.session() as s:
        create_role(
            s,
            ACTOR,
            code="main_bearing_temp",
            name="Main bearing temperature",
            quantity="temperature",
            unit="°C",
        )


def test_a_role_is_defined_once_and_shared_by_types(clean_registry: Database) -> None:
    _bearing(clean_registry)
    with clean_registry.session() as s:
        for code in ("pump", "fan"):
            upsert_asset_type(s, ACTOR, code=code, name=code.title(), iso_class="PU")
            upsert_role(s, ACTOR, code, RoleSpec("main_bearing_temp", ""))
    with clean_registry.session() as s:
        role = get_role(s, "main_bearing_temp")
        assert role.types == ("fan", "pump")
        assert (role.quantity, role.unit) == ("temperature", "°C")
        assert [r.code for r in list_roles(s)] == ["main_bearing_temp"]
        assert get_asset_type(s, "pump").roles[0].quantity == "temperature"


def test_types_and_roles_are_read_in_two_statements(equipment_library: Database) -> None:
    """Not in one for each of them: every page reads the types, and some have 30 roles."""
    with equipment_library.session() as s:
        with statements(equipment_library) as sent:
            types = list_asset_types(s)
        assert len(sent) == 2
        with statements(equipment_library) as sent:
            roles = list_roles(s)
        assert len(sent) == 2
        assert types == [get_asset_type(s, t.code) for t in types]
        assert roles == [get_role(s, r.code) for r in roles]
    assert max(len(t.roles) for t in types) >= 30
    assert {(t.code, r.code) for t in types for r in t.roles} == {
        (code, r.code) for r in roles for code in r.types
    }


def test_a_new_role_needs_a_unit_of_its_quantity_and_a_free_code(clean_registry: Database) -> None:
    _bearing(clean_registry)
    with clean_registry.session() as s, pytest.raises(RegistryError, match="does not measure"):
        create_role(s, ACTOR, code="p_dis", name="Discharge", quantity="temperature", unit="barg")
    with clean_registry.session() as s, pytest.raises(RegistryError, match="not a known unit"):
        create_role(s, ACTOR, code="p_dis", name="Discharge", quantity="pressure_gauge", unit="x")
    with clean_registry.session() as s, pytest.raises(RegistryError, match="already"):
        create_role(
            s, ACTOR, code="main_bearing_temp", name="Again", quantity="temperature", unit="°F"
        )


def test_one_code_cannot_take_a_second_quantity(clean_registry: Database) -> None:
    """The suction_flow case: kNm³/h on one type and t/h on another are two measurements."""
    with clean_registry.session() as s:
        upsert_asset_type(s, ACTOR, code="centrifugal", name="Centrifugal", iso_class="CO")
        upsert_asset_type(s, ACTOR, code="recip", name="Reciprocating", iso_class="CO")
        upsert_role(s, ACTOR, "centrifugal", RoleSpec("suction_flow", "Suction flow", "kNm³/h"))
    with clean_registry.session() as s, pytest.raises(RegistryError, match="another role code"):
        upsert_role(s, ACTOR, "recip", RoleSpec("suction_flow", "Suction flow", "t/h"))


def test_a_tag_uses_a_unit_of_its_roles_quantity(clean_registry: Database) -> None:
    _bearing(clean_registry)
    with clean_registry.session() as s:
        upsert_asset_type(s, ACTOR, code="pump", name="Pump", iso_class="PU")
        upsert_role(s, ACTOR, "pump", RoleSpec("main_bearing_temp", ""))
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        upsert_asset(
            s,
            ACTOR,
            AssetSpec("P-1", "Pump 1", AssetLevel.EQUIPMENT, "SITE", Criticality.B, "pump"),
        )
    spec = TagSpec("gw", "P1.TI1", "P-1", "mm/s", 0.0, 150.0, 60)
    with clean_registry.session() as s, pytest.raises(RegistryError, match="measures temperature"):
        upsert_tag(s, ACTOR, spec, role_code="main_bearing_temp")
    with clean_registry.session() as s:
        upsert_tag(s, ACTOR, TagSpec("gw", "P1.TI1", "P-1", "degF", 0, 300, 60), role_code=None)
        tag = find_tag(s, "gw", "P1.TI1")
        assert tag is not None
        assert tag.unit == "°F"  # written as the list's symbol
    with clean_registry.session() as s, pytest.raises(RegistryError, match="not a known unit"):
        upsert_tag(s, ACTOR, TagSpec("gw", "P1.TI2", "P-1", "degrees", 0, 150, 60))


def test_iso_codes_come_from_the_reference_list(clean_registry: Database) -> None:
    with clean_registry.session() as s, pytest.raises(RegistryError, match="ISO 14224"):
        upsert_asset_type(s, ACTOR, code="pump", name="Pump", iso_class="PUMP")
    with clean_registry.session() as s:
        upsert_asset_type(s, ACTOR, code="pump", name="Pump", iso_class="pu")
        assert get_asset_type(s, "pump").iso_class == "PU"
        upsert_role(s, ACTOR, "pump", RoleSpec("flow", "Flow", "m³/h"))
    symptom = Symptom("flow", Direction.DOWN, 1.0)
    with clean_registry.session() as s, pytest.raises(LibraryError, match="ISO 14224"):
        save_mode(s, ACTOR, "pump", ModeSpec("wear", "Wear", (symptom,), iso_code="WEAR"))
    with clean_registry.session() as s:
        view = save_mode(s, ACTOR, "pump", ModeSpec("wear", "Wear", (symptom,), iso_code="brd"))
        assert view.spec.iso_code == "BRD"
