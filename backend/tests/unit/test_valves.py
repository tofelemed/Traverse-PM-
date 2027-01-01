"""Simulated control valves: the faults act on the quantities they should, and only then."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import numpy as np
import numpy.typing as npt
import pytest

from pmp.content import MODES_FILE
from pmp.demo.valves import (
    ITEMS,
    MANUAL,
    RESULTS,
    LoopProblem,
    Problem,
    Valve,
    ValveFault,
    ValveSimulator,
    Wear,
    blind_valves,
    valve_events,
)

START = datetime(2026, 9, 1, tzinfo=UTC)
END = START + timedelta(days=10)
SEED = 20261201
Values = dict[str, npt.NDArray[np.float64]]


def _run(wear: Wear | None = None, problem: Problem | None = None) -> tuple[Values, Values]:
    """Items as hourly means, and the loop results, in the hours in automatic."""
    items, results = ValveSimulator(Valve(3110, "F", wear, problem), START, END, SEED).run()
    hourly = {name: x.reshape(-1, 60).mean(axis=1) for name, x in items.items()}
    automatic = hourly["MODE"] < MANUAL
    return (
        {name: x[automatic] for name, x in hourly.items()},
        {name: x[automatic] for name, x in results.items()},
    )


def _worn(kind: ValveFault) -> tuple[Values, Values]:
    # At its full size from the first hour until after the end.
    return _run(Wear(kind, -0.001, 1.1, power=0.0))


@pytest.fixture(scope="module")
def healthy() -> tuple[Values, Values]:
    return _run()


def test_a_healthy_valve_follows_its_demand_and_the_loop_holds_the_set_point(
    healthy: tuple[Values, Values],
) -> None:
    items, results = healthy
    assert np.abs(items["PV"] - items["SP"]).max() < 0.5
    assert np.abs(items["OP"] - items["VP"]).max() < 0.5
    assert results["RMSE"].mean() < 0.4
    assert results["REGULARITY"].mean() < 20


def test_stiction_makes_the_loop_cycle(healthy: tuple[Values, Values]) -> None:
    _, results = _worn(ValveFault.STICTION)
    assert results["RMSE"].mean() > 5 * healthy[1]["RMSE"].mean()
    assert results["REGULARITY"].mean() > 60
    assert results["STICTION"].mean() > 80  # a triangle
    assert 40 < healthy[1]["STICTION"].mean() < 60  # noise


def test_positioner_drift_shows_between_demand_and_travel(
    healthy: tuple[Values, Values],
) -> None:
    items, results = _worn(ValveFault.POSITIONER)
    assert (items["OP"] - items["VP"]).mean() == pytest.approx(10, abs=0.5)
    assert np.abs(items["PV"] - items["SP"]).max() < 0.5  # the controller hides it
    assert results["RMSE"].mean() < 1.5 * healthy[1]["RMSE"].mean()


def test_a_leaking_actuator_is_slow_and_does_not_deviate(healthy: tuple[Values, Values]) -> None:
    items, results = _worn(ValveFault.ACTUATOR)
    assert np.abs(items["OP"] - items["VP"]).mean() < 0.5
    assert results["REGULARITY"].mean() > healthy[1]["REGULARITY"].mean() + 20


@pytest.mark.parametrize(("kind", "sign"), [(ValveFault.PLUGGING, 1), (ValveFault.TRIM, -1)])
def test_lost_or_gained_capacity_moves_the_opening(
    healthy: tuple[Values, Values], kind: ValveFault, sign: int
) -> None:
    items, _ = _worn(kind)
    assert sign * (items["OP"] - healthy[0]["OP"]).mean() > 5
    assert (items["PV"] - healthy[0]["PV"]).mean() == pytest.approx(0, abs=0.2)


@pytest.mark.parametrize("kind", list(LoopProblem))
def test_loop_problems_cycle_with_a_healthy_valve(
    healthy: tuple[Values, Values], kind: LoopProblem
) -> None:
    items, results = _run(problem=Problem(kind, 0.0, 1.0))
    assert results["REGULARITY"].mean() > healthy[1]["REGULARITY"].mean() + 10
    assert np.abs(items["OP"] - items["VP"]).mean() < 0.5
    assert results["STICTION"].mean() < 60  # not the valve


def test_the_frame_holds_a_value_a_minute_and_results_at_the_end_of_each_hour() -> None:
    valve = Valve(3110)
    data = ValveSimulator(valve, START, START + timedelta(days=1), SEED).frame()
    again = ValveSimulator(valve, START, START + timedelta(days=1), SEED).frame()
    assert data.equals(again)
    counts = data.groupby("tag").size()
    assert {counts[valve.tag(x)] for x in ITEMS} == {24 * 60}
    assert {counts[valve.tag(x)] for x in RESULTS} == {23}  # the last hour ends with the period
    assert data[data["tag"] == valve.tag("RMSE")]["ts"].min() == START + timedelta(hours=1)
    assert data["value"].notna().all()


def test_blind_valves_come_from_the_seed_and_events_tell_faults_from_loop_problems() -> None:
    assert blind_valves(1) == blind_valves(1) != blind_valves(2)
    fleet = blind_valves(3, count=200)
    events = list(valve_events(fleet, START, END))
    assert {e.failure_mode for e in events if e.detectable} == {
        "valve_stiction",
        "positioner_deviation",
        "actuator_leak",
        "trim_plugging",
        "trim_erosion",
    }
    assert {e.failure_mode for e in events if not e.detectable} == {
        "loop_tuning",
        "external_disturbance",
    }
    library = json.loads(MODES_FILE.read_text(encoding="utf-8"))
    known = {m["code"] for m in library["modes"] if m["asset_type"] == "control_valve"}
    # the simulator has no positioner that leaves the stem too far open
    assert known - {e.failure_mode for e in events} == {"positioner_deviation_open"}
    assert {e.failure_mode for e in events} <= known
    assert all(START <= e.start < e.end <= END for e in events)
