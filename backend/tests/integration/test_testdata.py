"""The test equipment registers and its simulated history loads through the history import."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pmp.core import Actor, Database
from pmp.demo import (
    FLEET,
    demo_tags,
    load_loops,
    load_machines,
    register_machines,
    register_test_equipment,
)
from pmp.demo.loops import ITEMS, LOOPS
from pmp.demo.machines import SIGNALS
from pmp.demo.testdata import RIG_TAGS
from pmp.ingestion import count_samples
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
    assert roles["FIC1002.PV"] is None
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
