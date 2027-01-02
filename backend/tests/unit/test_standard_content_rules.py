"""What the standard content must hold to: checked on the files themselves, without a database."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import pmp.content
import pmp.registry
from pmp.content import MODES_FILE
from pmp.diagnostics import (
    Detection,
    Need,
    Reading,
    coverage,
    likely_cause,
    match_mode,
    mode_from_dict,
    rank,
)
from pmp.registry import ANGLE

MODES: list[dict[str, Any]] = json.loads(MODES_FILE.read_text(encoding="utf-8"))["modes"]
TEMPLATES: list[dict[str, Any]] = json.loads(
    (Path(pmp.content.__file__).parent / "templates.json").read_text(encoding="utf-8")
)["templates"]
REFERENCE = Path(pmp.registry.__file__).parent / "reference"
LIBRARY = json.loads((REFERENCE / "library.json").read_text(encoding="utf-8"))
ROLES_OF = {t["code"]: set(t["roles"]) for t in LIBRARY["types"]}


def test_every_symptom_and_template_sensor_is_a_role_of_its_type() -> None:
    for mode in MODES:
        assert {s["role"] for s in mode["symptoms"]} <= ROLES_OF[mode["asset_type"]], mode["code"]
    for template in TEMPLATES:
        assert {s["role"] for s in template["sensors"]} <= ROLES_OF[template["asset_type"]]


def test_every_failure_mode_has_an_iso_14224_code() -> None:
    iso = json.loads((REFERENCE / "iso14224.json").read_text(encoding="utf-8"))
    known = {m["code"] for m in iso["failure_modes"]}
    assert {m["iso_code"] for m in MODES} <= known


def test_no_standard_duty_sensor_is_moved_by_a_fault() -> None:
    """A fault that moves a duty sensor would stop the scoring that should report it."""
    moved: dict[str, set[str]] = defaultdict(set)
    for mode in MODES:
        moved[mode["asset_type"]] |= {s["role"] for s in mode["symptoms"]}
    for template in TEMPLATES:
        duty = set(template["params"].get("duty_sensors", ()))
        assert not duty & moved[template["asset_type"]], template["asset_type"]


def test_no_two_modes_of_a_type_have_the_same_signature() -> None:
    """Nothing measured could tell them apart."""
    seen: dict[tuple[str, frozenset[tuple[str, str, int]]], str] = {}
    for mode in MODES:
        signature = frozenset((s["role"], s["direction"], s["weight"]) for s in mode["symptoms"])
        key = (mode["asset_type"], signature)
        assert key not in seen, (mode["code"], seen.get(key))
        seen[key] = mode["code"]


SPECS = [mode_from_dict(m) for m in MODES]
MORE_SENSORS = {  # what this library can use and a usual plant does not have
    role["code"]
    for role in LIBRARY["roles"]
    if re.search(r"_(1x|2x)$|band$|axial_vibration|seal_|strainer|motor_(?!current)", role["code"])
}


def test_a_plant_without_the_vibration_bands_is_judged_as_before() -> None:
    """The bands sharpen modes that were there already: without them nothing may change."""
    sharpened = 0
    for _, spec in SPECS:
        extra = {s.role for s in spec.symptoms if s.need is Need.EXTRA}
        if not extra or any(s.need is Need.KEY for s in spec.symptoms):
            continue
        sharpened += 1
        before = replace(spec, symptoms=tuple(s for s in spec.symptoms if s.role not in extra))
        readings = {s.role: Reading(4.0, True) for s in before.symptoms}
        assert replace(match_mode(spec, readings), spec=before) == match_mode(before, readings)
    assert sharpened >= 8


@pytest.mark.parametrize("kind", ["centrifugal_pump", "centrifugal_compressor"])
def test_modes_that_need_a_new_sensor_stay_out_of_the_ranking_without_it(kind: str) -> None:
    """Imbalance of a pump looks like misalignment as long as only the overall is measured."""
    specs = [spec for asset_type, spec in SPECS if asset_type == kind]
    usual = ROLES_OF[kind] - MORE_SENSORS
    readings = {role: Reading(5.0, True) for role in usual}
    judged = {s.code for s in specs if match_mode(s, readings).score is not None}
    unjudged = {s.code for s in specs} - judged
    assert {"motor_winding_overheating", "motor_bearing_wear"} <= unjudged
    if kind == "centrifugal_pump":
        assert {"rotor_imbalance", "blocked_strainer", "mechanical_seal_leak"} <= unjudged


@pytest.mark.parametrize(
    ("kind", "readings", "named"),
    [
        # a pump without pressures and flow: nothing that tells cavitation was measured
        (
            "centrifugal_pump",
            {"de_vibration": 6, "nde_vibration": 5, "de_bearing_temp": 0.3},
            "misalignment",
        ),
        (
            "centrifugal_pump",
            {
                "de_vibration": 6,
                "nde_vibration": 2,
                "de_bearing_temp": 1,
                "de_bearing_band": 8,
                "nde_bearing_band": 2,
            },
            "de_bearing_wear",
        ),
        (
            "centrifugal_pump",
            {"suction_pressure": -6, "flow": -2, "de_vibration": 3, "nde_vibration": 3},
            "cavitation",
        ),
        # fouling as the calculated heat transfer shows it first
        (
            "waste_heat_boiler",
            {"heat_transfer": -6, "gas_outlet_temp": 2.6, "steam_flow": -2, "tube_metal_temp": -1},
            "tube_fouling",
        ),
        (
            "waste_heat_boiler",
            {"heat_transfer": -6, "gas_outlet_temp": 2.6, "steam_flow": -2, "tube_metal_temp": 4},
            "water_side_deposits",
        ),
    ],
)
def test_the_library_names_the_fault_that_the_readings_show(
    kind: str, readings: dict[str, float], named: str
) -> None:
    specs = [spec for asset_type, spec in SPECS if asset_type == kind]
    usual = {"motor_current": 0.2, "nde_bearing_temp": 0.2} if kind == "centrifugal_pump" else {}
    seen = {role: Reading(z, True) for role, z in {**usual, **readings}.items()}
    cause = likely_cause(rank([match_mode(s, seen) for s in specs]), None)
    assert cause is not None
    assert cause.match.spec.code == named


@pytest.mark.parametrize(
    ("kind", "mode", "sensor"),
    [
        ("centrifugal_pump", "rotor_imbalance", "de_vibration_1x"),
        ("centrifugal_pump", "blocked_strainer", "suction_strainer_dp"),
        ("centrifugal_pump", "mechanical_seal_leak", "seal_pot_level"),
        ("centrifugal_pump", "motor_winding_overheating", "motor_winding_temp"),
        ("centrifugal_pump", "motor_bearing_wear", "motor_vibration"),
        ("centrifugal_compressor", "recycle_valve_leak", "recycle_valve_outlet_temp"),
        ("centrifugal_compressor", "motor_winding_overheating", "motor_winding_temp"),
        ("centrifugal_compressor", "motor_bearing_wear", "motor_vibration"),
        ("reciprocating_compressor", "rod_packing_leak", "packing_vent_flow"),
        ("plunger_pump", "packing_leak", "packing_leak_flow"),
        ("waste_heat_boiler", "water_side_deposits", "tube_metal_temp"),
        ("waste_heat_boiler", "tube_leak", "water_steam_difference"),
    ],
)
def test_coverage_names_the_sensor_a_mode_lacks_first(kind: str, mode: str, sensor: str) -> None:
    """With every other sensor of the type in the model."""
    specs = [spec for asset_type, spec in SPECS if asset_type == kind]
    nothing = {c.spec.code: c for c in coverage(specs, set())}[mode]
    assert nothing.not_measured[0] == sensor
    without = {c.spec.code: c for c in coverage(specs, ROLES_OF[kind] - {sensor})}[mode]
    assert sensor in without.not_measured
    complete = {c.spec.code: c for c in coverage(specs, ROLES_OF[kind])}[mode]
    assert (complete.detection, complete.not_measured) == (Detection.CONFIRMED, ())


def test_no_mode_or_template_reads_an_angle() -> None:
    angles = {r["code"] for r in LIBRARY["roles"] if r["quantity"] == ANGLE}
    assert angles
    for content in (*MODES, *TEMPLATES):
        named = {s["role"] for s in content.get("symptoms") or content["sensors"]}
        assert not named & angles
