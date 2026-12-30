"""Simulated pumps and compressors: plausible when healthy, telling when not."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from pmp.demo import write_events
from pmp.demo.machines import (
    FLEET,
    PUMP_ZONES,
    SHAFT_ZONES,
    SIGNALS,
    Defect,
    Failing,
    InstrumentFault,
    Kind,
    Machine,
    MachineFault,
    MachineSimulator,
    blind_fleet,
    machine_events,
)
from pmp.demo.testdata import MACHINE_SOURCE, _machine_ticks
from pmp.evaluation import read_events
from pmp.ingestion.gateway import Point, parse_point

START = datetime(2026, 9, 1, tzinfo=UTC)
END = START + timedelta(days=60)


@cache
def _sim(machine: Machine) -> MachineSimulator:
    return MachineSimulator(machine, START, END, seed=42)


@cache
def _values(machine: Machine) -> dict[str, np.ndarray]:
    return _sim(machine).values()


DEMO_DATA = Path(__file__).parents[3] / "data" / "demo"


def _phases(machine: Machine) -> tuple[np.ndarray, np.ndarray]:
    """Running and warm: before the fault, and in its last day."""
    sim = _sim(machine)
    running = sim.load > 0.5
    warm = np.convolve(running, np.ones(240), "full")[: len(running)] == 240
    assert machine.defect is not None
    healthy = sim.t < sim.at(machine.defect.start).timestamp()
    trip = sim.at(machine.defect.trip).timestamp()
    last = (sim.t >= trip - 86400) & (sim.t < trip)
    return warm & healthy, warm & last


def _faulty(kind: MachineFault) -> Machine:
    return next(m for m in FLEET if m.defect is not None and m.defect.kind is kind)


@pytest.mark.parametrize("machine", FLEET, ids=lambda m: m.code)
def test_healthy_running_stays_inside_zone_b_and_the_ranges(machine: Machine) -> None:
    sim, values = _sim(machine), _values(machine)
    healthy = (sim.load > 0.5) & (sim.severity == 0)
    limit = PUMP_ZONES[1] if machine.kind is Kind.PUMP else SHAFT_ZONES[1]
    for signal in SIGNALS[machine.kind]:
        value = values[signal.role][healthy]
        assert value.min() > 0
        assert value.max() < 0.95 * signal.hi, signal.role
        if "vibration" in signal.role:
            assert value.max() < limit


# What a fault changes, and by how much at least: a share of the healthy value.
@pytest.mark.parametrize(
    ("kind", "moves"),
    [
        (MachineFault.BEARING, {"de_vibration": 3.0, "de_bearing_temp": 0.3}),
        (MachineFault.CAVITATION, {"suction_pressure": -0.5, "de_vibration": 0.5}),
        (MachineFault.IMPELLER, {"discharge_pressure": -0.08}),
        (MachineFault.MISALIGNMENT, {"de_vibration": 1.5, "nde_vibration": 1.2}),
        (MachineFault.FOULING, {"discharge_temp": 0.04, "discharge_pressure": -0.03}),
        (MachineFault.THRUST, {"axial_displacement": 0.5, "thrust_pad_temp": 0.25}),
        (MachineFault.IMBALANCE, {"de_vibration_x": 3.0, "nde_vibration_x": 1.0}),
        (MachineFault.OIL_COOLER, {"lube_oil_supply_temp": 0.2, "de_bearing_temp": 0.1}),
    ],
)
def test_each_fault_shows_where_it_should(kind: MachineFault, moves: dict[str, float]) -> None:
    machine = _faulty(kind)
    healthy, last = _phases(machine)
    for role, share in moves.items():
        value = _values(machine)[role]
        change = np.median(value[last]) / np.median(value[healthy]) - 1
        assert change / share > 1, (role, change)


def test_a_fault_of_full_size_reaches_the_danger_limit_and_trips_the_machine() -> None:
    machine = _faulty(MachineFault.BEARING)
    sim, vibration = _sim(machine), _values(machine)["de_vibration"]
    assert machine.defect is not None
    trip = sim.at(machine.defect.trip).timestamp()
    before = vibration[(sim.t >= trip - 3600) & (sim.t < trip)]
    assert before.max() > 0.95 * PUMP_ZONES[2]
    stopped = (sim.t >= trip) & (sim.t < trip + 86400)
    assert sim.load[stopped].max() == 0
    repaired = (sim.t > trip + 3 * 86400) & (sim.load > 0.5)
    assert vibration[repaired].max() < PUMP_ZONES[1]


def test_a_stopped_machine_cools_down_and_warms_up_slowly() -> None:
    machine = next(m for m in FLEET if m.rotates)
    sim, values = _sim(machine), _values(machine)
    week = sim.t[0] + 21 * 86400
    standby = (sim.t > week + 6 * 3600) & (sim.t < week + 7 * 86400)
    assert values["motor_current"][standby].max() == 0
    assert np.abs(values["de_bearing_temp"][standby] - sim.ambient[standby] - 3).max() < 2
    restart = int(np.flatnonzero(sim.t >= week + 7 * 86400)[0])
    temp = values["de_bearing_temp"]
    assert temp[restart + 10] < temp[restart + 60] - 5 < temp[restart + 300]


def test_the_same_seed_gives_the_same_machine() -> None:
    machine = FLEET[0]
    end = START + timedelta(days=2)
    first, again, other = (MachineSimulator(machine, START, end, s).frame() for s in (1, 1, 2))
    assert first.equals(again)
    assert not first["value"].equals(other["value"])


@pytest.mark.parametrize("kind", InstrumentFault)
def test_instrument_faults_change_one_tag_for_their_time_only(kind: InstrumentFault) -> None:
    healthy = Machine("P-1", 100, Kind.PUMP)
    failing = Machine("P-1", 100, Kind.PUMP, None, Failing(kind, "flow", 0.5, 10))
    end = START + timedelta(days=2)
    a, b = (
        MachineSimulator(m, START, end, 1).frame().set_index(["tag", "ts"])["value"]
        for m in (healthy, failing)
    )
    joined = a.to_frame("a").join(b.rename("b"))
    changed = joined[joined["a"] != joined["b"]].reset_index()
    assert set(changed["tag"]) == {"FI101.PV"}
    middle = START + timedelta(days=1)
    assert changed["ts"].min() >= middle
    assert changed["ts"].max() < middle + timedelta(hours=10)
    assert bool(changed["b"].isna().all()) is (kind is InstrumentFault.LOST)


def test_the_events_tell_equipment_from_instruments(tmp_path: Path) -> None:
    events = list(machine_events(FLEET, START, END))
    write_events(events, tmp_path / "events.csv")
    read = read_events(tmp_path / "events.csv", END)
    assert [(e.asset, e.start, e.end) for e in read] == [(e.asset, e.start, e.end) for e in events]
    assert sum(e.detectable for e in read) == sum(m.defect is not None for m in FLEET) == 8
    assert all(e.description.startswith("Instrument") for e in read if not e.detectable)
    library = json.loads((DEMO_DATA / "library.json").read_text(encoding="utf-8"))
    known = {m["code"] for m in library["modes"]}
    assert all(e.failure_mode in known for e in read if e.detectable)
    assert min(e.start for e in read) > START + 0.5 * (END - START)  # healthy to train on


def test_a_blind_fleet_is_told_by_its_seed_alone() -> None:
    fleet = blind_fleet(7)
    assert fleet == blind_fleet(7) != blind_fleet(8)
    assert not {m.asset for m in fleet} & {m.asset for m in FLEET}
    many = [m for seed in range(40) for m in blind_fleet(seed)]
    defects: list[Defect | None] = [m.defect for m in many]
    assert {d.kind for d in defects if d} == set(MachineFault)
    assert 0.2 < sum(d is None for d in defects) / len(defects) < 0.4
    assert all(0.55 <= d.start < d.trip < 1 for d in defects if d)


def test_tag_names_are_unique() -> None:
    names = [m.device(s) for m in (*FLEET, *blind_fleet(1)) for s in SIGNALS[m.kind]]
    assert len(names) == len(set(names))


def test_live_values_arrive_in_the_gateway_format() -> None:
    start = datetime(2026, 12, 1, 10, 30, tzinfo=UTC)
    now, messages = next(_machine_ticks(start, 1))
    assert now == start
    expected = sum(len(SIGNALS[m.kind]) for m in FLEET)
    assert expected - 2 <= len(messages) <= expected  # a lost signal sends nothing
    points = [parse_point(topic, payload, frozenset()) for topic, payload in messages]
    assert all(isinstance(p, Point) for p in points)
    assert MACHINE_SOURCE in messages[0][0]
