"""Retiring (data governance G8) and the database's own protection of history (G9).
Types and roles come from the equipment library (G14) and are not edited or deleted in a
running system; a plant retires what it does not use."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from pmp.core import Actor, Database
from pmp.diagnostics import Direction, ModeSpec, Symptom, save_mode
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    InUseError,
    RegistryError,
    RoleSpec,
    TagSpec,
    create_role,
    delete_source,
    find_tag,
    get_asset_type,
    list_roles,
    register_source,
    set_role_retired,
    set_type_retired,
    update_role,
    update_source,
    upsert_asset,
    upsert_asset_type,
    upsert_role,
    upsert_tag,
)

pytestmark = pytest.mark.integration
ACTOR = Actor.system()


def _pump_with_flow(db: Database) -> None:
    with db.session() as s:
        upsert_asset_type(s, ACTOR, code="pump", name="Centrifugal pump", iso_class="PU")
        upsert_role(s, ACTOR, "pump", RoleSpec("flow", "Flow", "m³/h"))
        upsert_role(s, ACTOR, "pump", RoleSpec("current", "Motor current", "A"))
        upsert_role(s, ACTOR, "pump", RoleSpec("p_dis", "Discharge pressure", "barg"))


def test_a_role_no_type_uses_can_change_code_and_quantity(clean_registry: Database) -> None:
    with clean_registry.session() as s:
        create_role(s, ACTOR, code="spare", name="Spare", quantity="temperature", unit="°C")
        view = update_role(
            s, ACTOR, "spare", new_code="seal_temp", name="Seal temperature", unit="°F"
        )
        assert (view.code, view.name, view.unit) == ("seal_temp", "Seal temperature", "°F")
        with pytest.raises(RegistryError, match="does not measure"):
            update_role(s, ACTOR, "seal_temp", unit="barg")
        with pytest.raises(RegistryError, match="needs a default unit"):
            update_role(s, ACTOR, "seal_temp", quantity="pressure_gauge")
        view = update_role(s, ACTOR, "seal_temp", quantity="pressure_gauge", unit="barg")
        assert (view.quantity, view.unit) == ("pressure_gauge", "barg")


def test_a_role_in_use_keeps_its_code_and_quantity(clean_registry: Database) -> None:
    _pump_with_flow(clean_registry)
    with clean_registry.session() as s:
        view = update_role(s, ACTOR, "flow", name="Process flow", unit="L/s")
        assert (view.name, view.unit) == ("Process flow", "L/s")  # name and unit still change
        with pytest.raises(InUseError) as refused:
            update_role(s, ACTOR, "flow", new_code="process_flow")
        assert refused.value.uses == ["equipment type pump"]
        with pytest.raises(InUseError):
            update_role(s, ACTOR, "flow", quantity="mass_flow", unit="t/h")


def test_a_retired_role_keeps_its_tags_but_takes_no_more(clean_registry: Database) -> None:
    _pump_with_flow(clean_registry)
    with clean_registry.session() as s:
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        for code in ("P-1", "P-2"):
            upsert_asset(
                s,
                ACTOR,
                AssetSpec(code, code, AssetLevel.EQUIPMENT, "SITE", Criticality.B, "pump"),
            )
        mapped = TagSpec("gw", "P1.FI1", "P-1", "m³/h", 0, 400, 60)
        upsert_tag(s, ACTOR, mapped, role_code="flow")
        assert set_role_retired(s, ACTOR, "flow", True).retired
        assert "flow" in {r.code for r in get_asset_type(s, "pump").roles}
        assert "flow" not in {r.code for r in list_roles(s)}
        assert "flow" in {r.code for r in list_roles(s, include_retired=True)}
        upsert_tag(s, ACTOR, mapped, role_code="flow")  # an existing mapping is kept
        new = TagSpec("gw", "P2.FI1", "P-2", "m³/h", 0, 400, 60)
        with pytest.raises(RegistryError, match="retired"):
            upsert_tag(s, ACTOR, new, role_code="flow")
    with clean_registry.session() as s:
        assert not set_role_retired(s, ACTOR, "flow", False).retired
        upsert_tag(s, ACTOR, new, role_code="flow")
        tag = find_tag(s, "gw", "P2.FI1")
        assert tag is not None
        assert tag.role_code == "flow"


def test_a_retired_type_keeps_its_equipment_but_takes_no_more(clean_registry: Database) -> None:
    _pump_with_flow(clean_registry)
    with clean_registry.session() as s:
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        upsert_asset(
            s,
            ACTOR,
            AssetSpec("P-1", "Pump 1", AssetLevel.EQUIPMENT, "SITE", Criticality.B, "pump"),
        )
    with clean_registry.session() as s:
        assert set_type_retired(s, ACTOR, "pump", True).retired
        # equipment already of the type keeps it; new equipment cannot take it
        upsert_asset(
            s,
            ACTOR,
            AssetSpec("P-1", "Pump one", AssetLevel.EQUIPMENT, "SITE", Criticality.B, "pump"),
        )
        new = AssetSpec("P-2", "Pump 2", AssetLevel.EQUIPMENT, "SITE", Criticality.B, "pump")
        with pytest.raises(RegistryError, match="retired"):
            upsert_asset(s, ACTOR, new)
    with clean_registry.session() as s:
        set_type_retired(s, ACTOR, "pump", False)
        upsert_asset(s, ACTOR, new)


def test_a_source_is_renamed_freely_and_deleted_only_when_empty(
    clean_registry: Database,
) -> None:
    with clean_registry.session() as s:
        register_source(s, ACTOR, code="gw-7", name="Gateway 7")
        view = update_source(s, ACTOR, "GW-7", name="Compressor house", description="spare")
        assert (view.code, view.name, view.tags) == ("gw-7", "Compressor house", 0)
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        upsert_tag(s, ACTOR, TagSpec("gw-7", "X.PV", "SITE", "°C", 0, 100, 60))
    with clean_registry.session() as s, pytest.raises(RegistryError, match="carries 1 tags"):
        delete_source(s, ACTOR, "gw-7")
    with clean_registry.session() as s:
        register_source(s, ACTOR, code="gw-8", name="Gateway 8")
        delete_source(s, ACTOR, "gw-8")


def test_the_database_keeps_library_history_and_mappings(clean_registry: Database) -> None:
    """Data governance G9: deleting a type around the service cannot take its failure modes
    with it, and a role on a type cannot be dropped while a tag is mapped to it."""
    _pump_with_flow(clean_registry)
    with clean_registry.session() as s:
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        upsert_asset(
            s,
            ACTOR,
            AssetSpec("P-1", "Pump 1", AssetLevel.EQUIPMENT, "SITE", Criticality.B, "pump"),
        )
        upsert_tag(s, ACTOR, TagSpec("gw", "P1.FI1", "P-1", "m³/h", 0, 400, 60), role_code="flow")
        save_mode(
            s,
            ACTOR,
            "pump",
            ModeSpec("wear", "Impeller wear", (Symptom("current", Direction.UP, 1.0),)),
        )
    for change, refused_by in (
        ("DELETE FROM failure_mode", "fk_failure_mode_version_failure_mode_id"),
        (
            "DELETE FROM type_role WHERE role_id = (SELECT id FROM role WHERE code = 'flow')",
            "fk_tag_role_map_type_role_id",
        ),
        (
            "DELETE FROM tag_role_map; UPDATE asset SET asset_type_id = NULL; "
            "DELETE FROM asset_type WHERE code = 'pump'",
            "fk_failure_mode_asset_type_id",
        ),
    ):
        with clean_registry.session() as s, pytest.raises(DBAPIError, match=refused_by):
            s.execute(text(change))
