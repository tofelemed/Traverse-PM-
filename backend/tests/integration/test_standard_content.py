"""Standard content: a release offers, the plant decides (ADR-0002)."""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, text

from pmp.content import (
    ContentError,
    ItemKey,
    Kind,
    State,
    keep_own,
    list_standard,
    prepare_content,
    service,
    standard_content,
    take_over,
)
from pmp.core import AccessDeniedError, Actor, AuditLog, Database, Principal, Role, RoleAssignment
from pmp.diagnostics import (
    Doer,
    MachineState,
    Task,
    WorkDetails,
    list_modes,
    retire_mode,
    save_mode,
)
from pmp.modelling import delete_template, list_templates, save_template

pytestmark = pytest.mark.integration
SYSTEM = Actor.system()
WEAR = ItemKey(Kind.FAILURE_MODE, "centrifugal_pump", "de_bearing_wear")
CAVITATION = ItemKey(Kind.FAILURE_MODE, "centrifugal_pump", "cavitation")
PUMP = ItemKey(Kind.TEMPLATE, "centrifugal_pump", "PMP standard")
VALVE = ItemKey(Kind.TEMPLATE, "control_valve", "PMP standard")


@pytest.fixture
def db(equipment_library: Database) -> Iterator[Database]:
    def empty() -> None:
        with equipment_library.session() as s:
            s.execute(text("TRUNCATE standard_content, failure_mode, model_template CASCADE"))

    empty()
    yield equipment_library
    empty()


def _states(database: Database) -> dict[ItemKey, State]:
    with database.session() as s:
        return {i.key: i.state for i in list_standard(s)}


def _next_release(monkeypatch: pytest.MonkeyPatch, *keys: ItemKey) -> None:
    """These items are described differently from now on."""
    changed: dict[ItemKey, dict[str, Any]] = copy.deepcopy(dict(standard_content()))
    for key in keys:
        changed[key]["description"] = "Better described"
    monkeypatch.setattr(service, "standard_content", lambda: changed)


def test_a_new_installation_starts_with_the_standard(db: Database) -> None:
    with db.session() as s:
        assert prepare_content(s) == []
        assert len(list_modes(s)) + len(list_templates(s)) == len(standard_content())
    assert set(_states(db).values()) == {State.CURRENT}


def test_a_changed_standard_is_offered_and_never_applied_by_itself(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.session() as s:
        prepare_content(s)
        mode = next(m for m in list_modes(s, "centrifugal_pump") if m.spec.code == WEAR.code)
        save_mode(s, SYSTEM, "centrifugal_pump", replace(mode.spec, name="Wear, our words"))
    _next_release(monkeypatch, WEAR, CAVITATION, PUMP)
    with db.session() as s:
        waiting = {i.key: i.state for i in prepare_content(s)}
        assert waiting == {
            WEAR: State.CHANGED,
            CAVITATION: State.UPDATE,
            PUMP: State.UPDATE,
        }
        assert all("Better" not in m.spec.description for m in list_modes(s))

        take_over(s, SYSTEM, [CAVITATION, PUMP])
        keep_own(s, SYSTEM, [WEAR])
    states = _states(db)
    assert (states[WEAR], states[CAVITATION], states[PUMP]) == (
        State.OWN,
        State.CURRENT,
        State.CURRENT,
    )
    with db.session() as s:
        modes = {m.spec.code: m for m in list_modes(s, "centrifugal_pump")}
        assert modes["cavitation"].version == 2
        assert modes["cavitation"].comment.startswith("Standard of release")
        assert modes["de_bearing_wear"].spec.name == "Wear, our words"
        kept = select(AuditLog.entity_id).where(AuditLog.entity == "standard_content")
        assert "failure_mode/centrifugal_pump/de_bearing_wear" in s.scalars(kept).all()


# What the release before did not have: a mode or a template sensor by role.
NEW_MODES = {
    "rotor_imbalance",
    "mechanical_seal_leak",
    "blocked_strainer",
    "motor_winding_overheating",
    "motor_bearing_wear",
}
MORE = re.compile(r"_1x$|_2x$|_band$|axial_vibration|^seal_|strainer|^motor_(?!current)")


def _release_before() -> dict[ItemKey, dict[str, Any]]:
    """The pump's content without the modes and sensors that came with the vibration bands."""
    content: dict[ItemKey, dict[str, Any]] = copy.deepcopy(dict(standard_content()))
    for key in [k for k in content if k.asset_type == "centrifugal_pump"]:
        if key.code in NEW_MODES:
            del content[key]
        elif key.kind is Kind.FAILURE_MODE:
            kept = [s for s in content[key]["symptoms"] if s.get("need") != "extra"]
            content[key]["symptoms"] = kept
        else:
            definition = content[key]["definition"]
            definition["sensors"] = [s for s in definition["sensors"] if not MORE.search(s["role"])]
    return content


def test_new_modes_and_the_bands_are_offered_and_an_own_version_is_left_alone(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "standard_content", _release_before)
    with db.session() as s:
        prepare_content(s)
        modes = list_modes(s, "centrifugal_pump")
        shafts = next(m for m in modes if m.spec.code == "misalignment")
        own = replace(shafts.spec, symptoms=shafts.spec.symptoms[:2])
        save_mode(s, SYSTEM, "centrifugal_pump", own, "ours")
    monkeypatch.undo()

    with db.session() as s:
        before = {m.spec.code: m for m in list_modes(s, "centrifugal_pump")}
        sensors = next(t for t in list_templates(s, "centrifugal_pump")).definition["sensors"]
        waiting = {i.key: i.state for i in prepare_content(s)}
        assert {m.spec.code: m for m in list_modes(s, "centrifugal_pump")} == before
        assert list_templates(s, "centrifugal_pump")[0].definition["sensors"] == sensors
    assert {k.code for k, state in waiting.items() if state is State.NEW} == NEW_MODES
    assert waiting[replace(WEAR, code="misalignment")] is State.CHANGED
    assert waiting[PUMP] is State.UPDATE
    assert waiting[WEAR] is State.UPDATE  # the bearing band
    assert {k.asset_type for k in waiting} == {"centrifugal_pump"}

    with db.session() as s:
        others = [k for k in waiting if k.code != "misalignment"]
        take_over(s, SYSTEM, others)
        keep_own(s, SYSTEM, [replace(WEAR, code="misalignment")])
    with db.session() as s:
        assert prepare_content(s) == []
        now = {m.spec.code: m.spec for m in list_modes(s, "centrifugal_pump")}
    assert now.keys() == before.keys() | NEW_MODES
    assert now["misalignment"] == own


def test_an_installation_from_before_keeps_what_it_has(db: Database) -> None:
    """It has two items as they are shipped, one of its own words, and lacks the others."""
    with db.session() as s:
        take_over(s, SYSTEM, [WEAR, CAVITATION])
        s.execute(text("TRUNCATE standard_content"))
        definition = standard_content()[PUMP]["definition"]
        save_template(s, SYSTEM, PUMP.asset_type, PUMP.code, definition, description="Ours")
    with db.session() as s:
        waiting = {i.key: i.state for i in prepare_content(s)}
    assert WEAR not in waiting
    assert waiting[PUMP] is State.CHANGED
    assert waiting[VALVE] is State.NEW
    with db.session() as s:
        assert [t.description for t in list_templates(s)] == ["Ours"]


def test_task_details_are_offered_to_a_plant_that_has_its_tasks_as_texts(db: Database) -> None:
    """An installation from before tasks had details: its rows hold plain texts."""
    with db.session() as s:
        prepare_content(s)
        for table, column in (("failure_mode_version", "tasks"), ("standard_content", "content")):
            tasks = f"{column} -> 'tasks'" if column == "content" else column
            texts = f"(SELECT jsonb_agg(t -> 'description') FROM jsonb_array_elements({tasks}) t)"
            new = f"jsonb_set(content, '{{tasks}}', {texts})" if column == "content" else texts
            only = "WHERE kind = 'failure_mode'" if column == "content" else ""
            s.execute(text(f"UPDATE {table} SET {column} = {new} {only}"))
    with db.session() as s:
        modes = {m.spec.code: m for m in list_modes(s, "centrifugal_pump")}
        before = modes[WEAR.code].spec
        assert before.tasks[0] == Task("Check bearing lubrication (grease quantity and condition)")
        same = save_mode(s, SYSTEM, "centrifugal_pump", before)
        assert same.version == 1  # the same tasks in the other form are no change
        own = replace(before, tasks=(*before.tasks, Task("Call the vendor")))
        save_mode(s, SYSTEM, "centrifugal_pump", own)
    with db.session() as s:
        waiting = {i.key: i.state for i in prepare_content(s)}
        assert {k.kind for k in waiting} == {Kind.FAILURE_MODE}
        assert waiting.pop(WEAR) is State.CHANGED
        assert set(waiting.values()) == {State.UPDATE}
        take_over(s, SYSTEM, [CAVITATION])
    with db.session() as s:
        modes = {m.spec.code: m for m in list_modes(s, "centrifugal_pump")}
        assert modes[WEAR.code].spec.tasks == own.tasks
        taken = modes["cavitation"].spec.tasks[0]
        assert taken.details == WorkDetails(Doer.OPERATOR, MachineState.RUNNING)


def test_what_the_plant_took_out_does_not_come_back(db: Database) -> None:
    with db.session() as s:
        prepare_content(s)
        mode = next(m for m in list_modes(s, "centrifugal_pump") if m.spec.code == WEAR.code)
        retire_mode(s, SYSTEM, mode.id, datetime.now(UTC))
        delete_template(s, SYSTEM, next(t.id for t in list_templates(s, "control_valve")))
    with db.session() as s:
        assert prepare_content(s) == []
    states = _states(db)
    assert (states[WEAR], states[VALVE]) == (State.OWN, State.OWN)


def test_only_a_model_engineer_decides_and_only_on_known_items(db: Database) -> None:
    analyst = Actor.user(Principal(7, "ana", (RoleAssignment(Role.ANALYST),)))
    with db.session() as s:
        for decide in (take_over, keep_own):
            for key in (WEAR, PUMP):
                with pytest.raises(AccessDeniedError):
                    decide(s, analyst, [key])
            with pytest.raises(ContentError, match="nothing"):
                decide(s, SYSTEM, [replace(WEAR, code="nothing")])
