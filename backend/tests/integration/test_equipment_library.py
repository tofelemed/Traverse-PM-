"""The equipment library (data governance G14): the types and roles PMP ships, copied into
the database by `pmp migrate` and changed only by a new release."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from sqlalchemy import func, select

from pmp.core import Actor, AuditLog, Database
from pmp.registry import (
    LIBRARY_FILE,
    InUseError,
    RegistryError,
    equipment_library,
    get_asset_type,
    list_asset_types,
    list_roles,
    parse_library,
    sync_library,
    upsert_asset_type,
)

pytestmark = pytest.mark.integration


def _raw() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
    return data


def _audits(db: Database) -> int:
    with db.session() as s:
        return int(s.scalar(select(func.count()).select_from(AuditLog)) or 0)


def test_the_shipped_library_is_whole() -> None:
    library = equipment_library()
    assert library.types
    assert library.roles
    assert all(t.iso_class for t in library.types)
    used = {r for t in library.types for r in t.roles}
    assert used == {r.code for r in library.roles}  # every role belongs to a type


def test_migrate_copies_the_library_once(clean_registry: Database) -> None:
    library = equipment_library()
    with clean_registry.session() as s:
        report = sync_library(s)
    assert (report.types_added, report.roles_added) == (len(library.types), len(library.roles))
    with clean_registry.session() as s:
        assert {t.code for t in list_asset_types(s)} == {t.code for t in library.types}
        assert {r.code for r in list_roles(s)} == {r.code for r in library.roles}
        pump = get_asset_type(s, "centrifugal_pump")
        shipped = library.type("centrifugal_pump")
        assert shipped is not None
        assert sorted(r.code for r in pump.roles) == sorted(shipped.roles)
    audits = _audits(clean_registry)
    with clean_registry.session() as s:
        again = sync_library(s)
    assert (again.types_added, again.roles_added, again.type_roles_added) == (0, 0, 0)
    assert _audits(clean_registry) == audits  # nothing changed, nothing audited


def test_a_release_renames_and_adds_through_the_library(clean_registry: Database) -> None:
    with clean_registry.session() as s:
        sync_library(s)
    raw = copy.deepcopy(_raw())
    raw["release"] = "next"
    raw["roles"].append(
        {
            "code": "seal_leak_rate",
            "name": "Seal leakage",
            "quantity": "volume_flow",
            "unit": "m³/h",
        }
    )
    fan = next(t for t in raw["types"] if t["code"] == "fan")
    fan["name"] = "Fan, gear-driven"
    fan["roles"].append("seal_leak_rate")
    with clean_registry.session() as s:
        report = sync_library(s, parse_library(raw))
        assert (report.roles_added, report.type_roles_added) == (1, 1)
        fan_view = get_asset_type(s, "fan")
    assert fan_view.name == "Fan, gear-driven"
    assert "seal_leak_rate" in [r.code for r in fan_view.roles]


def test_nothing_outside_the_library_may_exist(clean_registry: Database) -> None:
    with clean_registry.session() as s:
        upsert_asset_type(s, Actor.system(), code="screw_compressor", name="Screw", iso_class="CO")
    audits = _audits(clean_registry)
    with clean_registry.session() as s, pytest.raises(RegistryError) as refused:
        sync_library(s)
    assert "type screw_compressor" in str(refused.value)
    assert _audits(clean_registry) == audits  # checked before anything is written


def test_a_release_cannot_change_what_a_role_in_use_measures(clean_registry: Database) -> None:
    with clean_registry.session() as s:
        sync_library(s)
    raw = copy.deepcopy(_raw())
    flow = next(r for r in raw["roles"] if r["code"] == "flow")
    flow.update(quantity="mass_flow", unit="t/h")
    with clean_registry.session() as s, pytest.raises(InUseError):
        sync_library(s, parse_library(raw))


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda raw: raw["roles"][0].update(unit="furlongs"), "is not a unit of"),
        (lambda raw: raw["types"][0]["roles"].append("no_such_role"), "undefined roles"),
        (lambda raw: raw["types"][0].update(iso_class=""), "ISO 14224"),
        (lambda raw: raw["roles"].append(dict(raw["roles"][0])), "code twice"),
        (
            lambda raw: raw["roles"].append(
                {
                    "code": "motor_amps",
                    "name": "Motor amps",
                    "quantity": "current",
                    "unit": "A",
                }
            ),
            "looks like",
        ),
        (lambda raw: raw.update(kind="pmp.equipment-pack"), "Not an equipment library"),
    ],
)
def test_a_library_file_is_checked_whole(change: Any, problem: str) -> None:
    raw = copy.deepcopy(_raw())
    change(raw)
    with pytest.raises(RegistryError, match=problem):
        parse_library(raw)
