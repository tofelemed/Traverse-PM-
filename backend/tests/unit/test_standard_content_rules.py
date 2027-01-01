"""What the standard content must hold to: checked on the files themselves, without a database."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pmp.content
import pmp.registry
from pmp.content import MODES_FILE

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
