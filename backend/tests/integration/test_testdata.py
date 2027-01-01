"""The test equipment registers and its simulated history loads through the history import."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pmp.core import Actor, Database
from pmp.dataquality import effective_params
from pmp.demo import (
    FLEET,
    VALVES,
    demo_tags,
    draft_machine_models,
    draft_valve_models,
    load_loops,
    load_machines,
    load_valves,
    monitored_fleet,
    register_machines,
    register_test_equipment,
    register_valves,
)
from pmp.demo.loops import ITEMS, LOOPS
from pmp.demo.machines import SIGNALS, Kind
from pmp.demo.testdata import MAY_JUMP, RIG_TAGS
from pmp.ingestion import count_samples
from pmp.modelling import get_model
from pmp.registry import list_tags, sync_library

pytestmark = pytest.mark.integration


def test_test_equipment_registers_once_and_takes_data(clean_ingestion: Database) -> None:
    db = clean_ingestion
    with db.session() as s:
        sync_library(s)
    for _ in range(2):
        with db.session() as s:
            register_test_equipment(s, Actor.system())
    with db.session() as s:
        assert len(list_tags(s)) == len(LOOPS) * len(ITEMS) + len(RIG_TAGS)
        assert demo_tags(s) == []  # the demo generator leaves them alone
        roles = {t.source_name: t.role_code for t in list_tags(s, "TEST-FV-1002")}
    assert roles["FIC1002.VP"] == "valve_travel"
    assert roles["FIC1002.PV"] == "process_value"  # a flow here, a level or pressure elsewhere
    loaded = load_loops(db, datetime(2026, 9, 1, tzinfo=UTC), days=1 / 288, seed=1)
    assert loaded.report.reconciles
    assert loaded.report.rejected == 0
    with db.session() as s:
        assert count_samples(s) == loaded.report.loaded > 5000


def test_simulated_machines_register_with_their_roles_and_take_data(
    clean_ingestion: Database,
) -> None:
    db = clean_ingestion
    fleet = (FLEET[0], FLEET[5])  # a pump and a compressor
    with db.session() as s:
        sync_library(s)
    for _ in range(2):
        with db.session() as s:
            register_machines(s, Actor.system(), fleet)
    with db.session() as s:
        for machine in fleet:
            roles = {t.role_code for t in list_tags(s, machine.asset)}
            assert roles == {x.role for x in SIGNALS[machine.kind]}
        assert demo_tags(s) == []
    loaded = load_machines(db, fleet, datetime(2026, 9, 1, tzinfo=UTC), days=1, seed=1)
    assert loaded.report.reconciles
    assert loaded.report.rejected == 0
    assert [e.asset for e in loaded.events] == [
        "TEST-P-11A",
        "TEST-P-11A",
        "TEST-K-11",
        "TEST-K-11",
    ]
    with db.session() as s:
        assert count_samples(s) == loaded.report.loaded > 25 * 1440 - 800


def test_monitored_machines_get_a_model_with_and_one_without_their_additional_sensors(
    clean_ingestion: Database,
) -> None:
    db, end = clean_ingestion, datetime(2026, 9, 1, tzinfo=UTC)
    fleet = [next(m for m in monitored_fleet(1) if m.kind is kind) for kind in Kind]
    with db.session() as s:
        sync_library(s)
    with db.session() as s:
        register_machines(s, Actor.system(), fleet)
        draft_machine_models(s, Actor.system(), fleet, end, days=1)
    loaded = load_machines(db, fleet, end, days=1, seed=1)
    assert loaded.report.reconciles
    assert loaded.report.rejected == 0
    with db.session() as s:
        for machine in fleet:
            role_of = {t.source_name: t.role_code for t in list_tags(s, machine.asset)}
            assert set(role_of.values()) == {x.role for x in machine.signals}
            for name, signals in (("main", machine.signals), ("basic", SIGNALS[machine.kind])):
                chosen = get_model(s, machine.asset, name).latest.sensors
                assert {role_of[x.source_name] for x in chosen} == {x.role for x in signals}


def test_simulated_valves_register_with_their_roles_and_get_draft_models(
    clean_ingestion: Database,
) -> None:
    db, end = clean_ingestion, datetime(2026, 9, 1, tzinfo=UTC)
    fleet = (VALVES[0], VALVES[7])  # a sticking valve and a healthy one in a badly tuned loop
    with db.session() as s:
        sync_library(s)
    for _ in range(2):
        with db.session() as s:
            register_valves(s, Actor.system(), fleet)
    with db.session() as s:
        tags = {t.source_name: t for t in list_tags(s, "TEST-FV-3110")}
        assert tags["FIC3110.VP"].role_code == "valve_travel"
        assert tags["FIC3110.STICTION"].role_code == "stiction_index"
        assert tags["FIC3110.PV"].role_code == "process_value"
        # A result may jump from one hour to the next; a measured value may not.
        assert effective_params(s, tags["FIC3110.RMSE"].id).spike_pct == MAY_JUMP
        assert effective_params(s, tags["FIC3110.OP"].id).spike_pct == 25
    loaded = load_valves(db, fleet, end, days=1, seed=1)
    assert loaded.report.reconciles
    assert loaded.report.rejected == 0
    assert [(e.asset, e.detectable) for e in loaded.events] == [
        ("TEST-FV-3110", True),
        ("TEST-FV-3180", False),
    ]
    with db.session() as s:
        draft_valve_models(s, Actor.system(), fleet, end, days=1)
    with db.session() as s:
        for name, sensors in (("loop", 4), ("travel", 5), ("results", 9), ("main", 10)):
            (version,) = get_model(s, "TEST-FV-3110", name).versions
            assert len(version.sensors) == sensors
            assert version.algorithm == "pca"  # the default for control valves
        # "main" is the standard template: only what the process sets describes the duty.
        by_role = {t.role_code: t.source_name for t in list_tags(s, "TEST-FV-3110")}
        assert version.params["duty_sensors"] == [by_role["set_point"], by_role["supply_pressure"]]
