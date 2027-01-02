"""The usual course of a start, learnt from earlier ones (pmp.modelling.startup)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast

import numpy as np
import numpy.typing as npt
import pytest

from pmp.alerting import AlertRuleSpec, RuleKind
from pmp.alerting.engine import RuleMemory, step_level
from pmp.demo.machines import SIGNALS, Kind, Machine, MachineSimulator, TightBearing
from pmp.modelling import LoadedModel, Settling
from pmp.modelling.startup import MIN_STARTS, StartupBand, grid_step, learn_band, starts_in
from pmp.scoring.fixed_limits import Watched, limit_checks

MINUTE = 60_000_000_000
START = datetime(2026, 1, 1, tzinfo=UTC)


def _starts(runs: list[int], settle_min: int = 30) -> list[int]:
    """Starts of a machine seen each minute: minutes off, on, off, on ... in turn."""
    on = np.concatenate([np.full(n, bool(i % 2)) for i, n in enumerate(runs)])
    return starts_in(np.arange(len(on), dtype=np.int64) * MINUTE, ~on, on, settle_min * 60)


def test_a_start_follows_a_standstill_of_an_hour_and_lasts() -> None:
    assert _starts([60, 100]) == [60]
    assert _starts([59, 100]) == []  # the minutes before are not known to be a standstill
    assert _starts([60, 100, 20, 100]) == [60]  # still warm
    assert _starts([60, 20, 90, 100]) == [170]  # the first one ran for 20 minutes only
    assert _starts([60, 100, 90, 5]) == [60, 250]  # the one under way
    assert _starts([60, 2, 2, 100]) == [64]  # the filter flickers: from the last crossing


def test_a_point_with_too_few_starts_is_left_open() -> None:
    rows = np.array([[10.0, 20.0, 30.0]]) + np.linspace(0.0, 4.0, MIN_STARTS)[:, None]
    rows[0, 1] = np.nan
    band = learn_band(300, [START] * MIN_STARTS, {"A": rows, "B": rows[:4]}, {"A": 0.1})
    assert set(band.sensors) == {"A"}
    assert band.usual("A", 300) is None
    assert band.usual("A", 0) == pytest.approx((10.2, 13.8))
    assert band.usual("A", 601) is None
    again = StartupBand.from_dict(band.as_dict())
    assert again.starts == band.starts
    assert again.usual("A", 600) == pytest.approx(band.usual("A", 600))


def test_between_two_points_both_count() -> None:
    rows = np.tile([10.0, 50.0], (MIN_STARTS, 1))
    band = learn_band(300, [START] * MIN_STARTS, {"A": rows}, {"A": 1.0})
    assert band.usual("A", 100) == (10.0, 50.0)
    assert band.limits("A", 100, None) == (7.0, 53.0)  # widened by the sensor's own scatter
    assert band.limits("A", 100, 15.0) == (7.0, 58.0)  # 5 above at the start already


# ------------------------------------------------------------------ on simulated machines

SETTLE_MIN = 240
type _Values = dict[str, npt.NDArray[np.float64]]


def _machine(kind: Kind, seed: int, tight: TightBearing | None) -> tuple[_Values, list[int]]:
    machine = Machine("X", 100, kind, rotates=True, tight=tight)
    sim = MachineSimulator(machine, START, START + timedelta(days=240), seed)
    values = sim.values()
    for signal in SIGNALS[kind]:
        noise = sim._rng("instrument", signal.role).normal(0, signal.noise, len(sim.t))
        values[signal.role] = values[signal.role] + noise
    on = sim.load > 0
    return values, starts_in((sim.t * 1e9).astype(np.int64), ~on, on, SETTLE_MIN * 60)


def _warned(model: LoadedModel, values: _Values, start: int) -> dict[str, int]:
    """The sensors a start warns of and after how many minutes, as scoring counts them."""
    names, began = list(model.tag_ids), START + timedelta(minutes=start)
    settling = Settling(began, began + timedelta(minutes=SETTLE_MIN), from_standstill=True)
    first = {i: float(values[n][start]) for n, i in model.tag_ids.items()}
    memory = {n: RuleMemory() for n in names}
    warned: dict[str, int] = {}
    for minute in range(SETTLE_MIN):
        at = began + timedelta(minutes=minute)
        now = {i: float(values[n][start + minute]) for n, i in model.tag_ids.items()}
        for check in limit_checks(model, Watched(), now, {}, at, settling, first):
            name = names[check.tag_id]
            if check.level is None or name in warned:
                continue
            spec = AlertRuleSpec(RuleKind.SENSOR, 3, 5, tag_id=1, on_delay_s=check.on_delay_s)
            result = step_level(spec, memory[name], check.level, check.clear, at, None)
            memory[name] = result.memory
            if result.raise_to is not None:
                warned[name] = minute
    return warned


@pytest.mark.parametrize(
    ("kind", "seed"), [(Kind.PUMP, 1), (Kind.PUMP, 2), (Kind.COMPRESSOR, 3), (Kind.COMPRESSOR, 4)]
)
def test_a_bearing_that_warms_up_too_fast_is_found(kind: Kind, seed: int) -> None:
    healthy, starts = _machine(kind, seed, None)
    end = len(healthy["motor_current"])
    learnt = [s for s in starts if s + SETTLE_MIN <= end * 0.6]
    later = [s for s in starts if end * 0.6 < s < end - SETTLE_MIN]
    assert len(learnt) >= MIN_STARTS
    assert len(later) >= 4
    points = np.arange(0, SETTLE_MIN + 1, grid_step(60) // 60)
    curves = {role: np.stack([v[s + points] for s in learnt]) for role, v in healthy.items()}
    model = cast(
        LoadedModel,
        SimpleNamespace(
            tag_ids={role: i for i, role in enumerate(healthy)},
            startup=learn_band(grid_step(60), [START] * len(learnt), curves, {}),
            duty={"flow": None, "suction_flow": None},
        ),
    )
    assert [_warned(model, healthy, s) for s in later] == [{}] * len(later)

    faulty, _ = _machine(kind, seed, TightBearing(0.6))
    found = [_warned(model, faulty, s).get("de_bearing_temp") for s in later]
    assert all(minutes is not None and minutes < 60 for minutes in found)
