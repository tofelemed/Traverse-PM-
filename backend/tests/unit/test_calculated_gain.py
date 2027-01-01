"""What a calculated efficiency adds on the simulated machines: how far a fault moves it
against its own scatter, beside a measured signal. Each is judged at the same flow, so a
change of load is no fault. It is not the clearest signal of all: the head at a given flow
shows a worn impeller as well, and the current at a given flow a fouled compressor."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import numpy.typing as npt
import pytest

from pmp.calculated import FORMULAS
from pmp.calculated.domain import calculate
from pmp.demo.machines import FLEET, SIGNALS, Kind, MachineFault, MachineSimulator

type Array = npt.NDArray[np.float64]
START = datetime(2026, 1, 1, tzinfo=UTC)
HALF = 0.5  # of the size at which the machine trips
OWN = {  # constants of the two formulas, as the simulator has them
    "pump_efficiency": {"motor_efficiency": 95.0, "running_above": 30.0},
    "compressor_efficiency": {
        "heat_capacity_ratio": 1.30,
        "atmospheric_pressure": 1.013,
        "running_above": 90.0,
    },
}
UNITS = {"flow": "m³/h", "power": "kW", "running": "A", "suction_temp": "°C"}
UNITS |= {"suction_pressure": "barg", "discharge_pressure": "barg", "discharge_temp": "°C"}


def _clearness(fault: MachineFault, seed: int) -> dict[str, float]:
    """Per signal: its shift at half the final size, in standard deviations of the healthy
    signal at the same flow."""
    machine = next(m for m in FLEET if m.defect is not None and m.defect.kind is fault)
    machine = replace(machine, failing=None)
    sim = MachineSimulator(machine, START, START + timedelta(days=80), seed)
    true = sim.values()
    rng = np.random.default_rng([seed, 7])
    shown = {
        s.role: true[s.role] + rng.normal(0, s.noise, len(sim.t)) for s in SIGNALS[machine.kind]
    }
    given = {k: shown[k] for k in ("suction_pressure", "discharge_pressure")}
    if machine.kind is Kind.PUMP:
        active = np.sqrt(np.clip(true["motor_current"] ** 2 - 62**2, 0, None))
        power = math.sqrt(3) * 0.4 * 0.90 * active + rng.normal(0, 0.4, len(sim.t))
        given |= {"flow": shown["flow"], "power": power}
        code, load = "pump_efficiency", "flow"
    else:
        given |= {k: shown[k] for k in ("suction_temp", "discharge_temp")}
        given |= {"running": shown["motor_current"]}
        code, load = "compressor_efficiency", "suction_flow"
    formula = next(f for f in FORMULAS if f.code == code)
    units = {key: UNITS[key] for key in given}
    shown["efficiency"] = calculate(formula, units, OWN[code], given)

    running = np.isfinite(shown["efficiency"]) & (sim.load > 0)
    healthy = running & (sim.severity == 0) & (sim.t < sim.at(0.5).timestamp())
    worn = running & (np.abs(sim.severity - HALF) < 0.05)

    def shift(values: Array) -> float:
        expected = np.polynomial.Polynomial.fit(shown[load][healthy], values[healthy], 2)
        rest = values - expected(shown[load])
        return float(abs(np.mean(rest[worn])) / np.std(rest[healthy]))

    return {name: shift(values) for name, values in shown.items() if name != load}


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_fouling_moves_the_efficiency_more_than_the_discharge_temperature(seed: int) -> None:
    """The temperature is what a fouled gas path is otherwise seen by."""
    found = _clearness(MachineFault.FOULING, seed)
    assert found["efficiency"] > 1.5 * found["discharge_temp"]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_impeller_wear_moves_the_efficiency_more_than_the_motor_current(seed: int) -> None:
    found = _clearness(MachineFault.IMPELLER, seed)
    assert found["efficiency"] > 1.2 * found["motor_current"]
