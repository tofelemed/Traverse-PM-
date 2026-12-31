"""Simulated control valves in their loops, with faults that develop over weeks.

SYNTHETIC DATA. It exists to build, test and compare models; it does not prove detection on
real valves (AC-04).

pmp.demo.loops gives a day of nine loops at a second's resolution, for stiction detection.
Models of the valve's normal behaviour need months instead, so this module keeps the same
one-second physics but simulates every hour of the period side by side, each after a warm-up,
and passes on what a plant would keep: a value a minute, and once an hour the loop results a
control performance application works out from the one-second values.

    valve        equal-percentage trim; flow with the square root of the pressure drop
                 (IEC 60534-2-1); the supply pressure and the set point vary over the day
    process      first order plus dead time; PI controller with the SIMC rules
    stiction     two-parameter model of He, Wang, Pottmann and Qin (2007)
    loop results RMS control error, demand travel and reversals per hour, and the regularity
                 of the oscillation: the first peak of the autocorrelation (Thornhill, Huang
                 and Zhang, J. Process Control 13, 2003); and the stiction index, whether the
                 demand's half cycles look like a triangle or like a sine (He et al., 2007)

Three things that are not valve faults are there to mislead a model: a controller tuned too
tightly, an external disturbance, and periods in manual.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

import numpy as np
import numpy.typing as npt
import pandas as pd

from pmp.demo.events import Event
from pmp.demo.model import FloatArray, drifting, minute_grid, stable_hash

AUTO, MANUAL = 1.0, 2.0
HOUR = 3600
WARM_UP_S = 900
RANGEABILITY = 30.0
FRICTION = 0.4  # % of travel: the static band of a healthy valve
REVERSAL_PCT = 0.5  # a smaller movement back is noise, not a reversal
REPAIR = timedelta(hours=12)  # the loop is in manual while the valve is repaired
BAD_RATE = 0.0005

ITEMS = ("PV", "SP", "OP", "MODE", "VP", "PS")  # a value a minute; PS: supply pressure
RESULTS = ("RMSE", "TRAVEL", "REVERSALS", "REGULARITY", "STICTION")  # a value an hour
UNITS: dict[str, tuple[str, float, float, str]] = {
    "PV": ("%", 0, 100, "process value"),
    "SP": ("%", 0, 100, "set point"),
    "OP": ("%", 0, 100, "controller output"),
    "MODE": ("count", 0, 10, "controller mode"),
    "VP": ("%", 0, 100, "valve travel"),
    "PS": ("barg", 0, 25, "supply pressure"),
    "RMSE": ("%", 0, 20, "RMS control error in the last hour"),
    "TRAVEL": ("%", 0, 5000, "demand travel in the last hour"),
    "REVERSALS": ("count", 0, 1000, "demand reversals in the last hour"),
    "REGULARITY": ("%", 0, 100, "regularity of the oscillation in the last hour"),
    "STICTION": ("%", 0, 100, "stiction index of the last hour"),
}


class ValveFault(StrEnum):
    STICTION = "stiction"
    POSITIONER = "positioner"
    ACTUATOR = "actuator"
    PLUGGING = "plugging"
    TRIM = "trim"


class LoopProblem(StrEnum):
    TUNING = "tuning"
    DISTURBANCE = "disturbance"


CAUSE = {
    ValveFault.STICTION: "Valve stiction: the stem sticks and slips, the loop cycles",
    ValveFault.POSITIONER: "Positioner drift: the stem stands lower than demanded",
    ValveFault.ACTUATOR: "Actuator air leak: the stem follows the demand slowly",
    ValveFault.PLUGGING: "Plugged trim: the valve opens further for the same flow",
    ValveFault.TRIM: "Trim erosion: the valve closes further for the same flow",
}
FAILURE_MODE = {  # codes of pmp/content/failure_modes.json
    ValveFault.STICTION: "valve_stiction",
    ValveFault.POSITIONER: "positioner_deviation",
    ValveFault.ACTUATOR: "actuator_leak",
    ValveFault.PLUGGING: "trim_plugging",
    ValveFault.TRIM: "trim_erosion",
}
PROBLEM_MODE = {LoopProblem.TUNING: "loop_tuning", LoopProblem.DISTURBANCE: "external_disturbance"}
PROBLEM_CAUSE = {
    LoopProblem.TUNING: "Controller tuned too tightly: the loop cycles, the valve is healthy",
    LoopProblem.DISTURBANCE: "External disturbance: the loop cycles, the valve is healthy",
}


@dataclass(frozen=True)
class Wear:
    """A valve fault. It begins at `start` and is repaired at `repaired` (fractions of the
    period). Size 1 is a valve that needs repair: a 6 % static band, 10 % travel deviation,
    a 25 s stem lag, 35 % less or 40 % more capacity."""

    kind: ValveFault
    start: float
    repaired: float
    size: float = 1.0
    power: float = 1.5


@dataclass(frozen=True)
class Problem:
    """A loop problem that is not the valve's, from `start` to `end`."""

    kind: LoopProblem
    start: float
    end: float


@dataclass(frozen=True)
class Valve:
    number: int
    letter: str = "F"  # F, P or T: how fast the loop is
    wear: Wear | None = None
    problem: Problem | None = None

    @property
    def asset(self) -> str:
        return f"TEST-{self.letter}V-{self.number}"  # ISA-5.1

    @property
    def device(self) -> str:
        return f"{self.letter}IC{self.number}"

    def tag(self, item: str) -> str:
        return f"{self.device}.{item}"


DYNAMICS = {"F": (6.0, 2), "P": (25.0, 3), "T": (90.0, 10)}  # time constant and dead time, s

_V, _L = ValveFault, LoopProblem
VALVES = (
    Valve(3110, "F", Wear(_V.STICTION, 0.58, 0.90)),
    Valve(3120, "P", Wear(_V.STICTION, 0.65, 0.95, 0.7)),
    Valve(3130, "F", Wear(_V.POSITIONER, 0.60, 0.92)),
    Valve(3140, "T", Wear(_V.POSITIONER, 0.55, 0.80, 0.8, 1.0)),
    Valve(3150, "F", Wear(_V.ACTUATOR, 0.62, 0.88)),
    Valve(3160, "P", Wear(_V.PLUGGING, 0.56, 0.94, 1.0, 1.0)),
    Valve(3170, "F", Wear(_V.TRIM, 0.55, 0.96, 1.0, 1.0)),
    Valve(3180, "F", None, Problem(_L.TUNING, 0.70, 0.80)),
    Valve(3190, "T", None, Problem(_L.DISTURBANCE, 0.75, 0.85)),
    Valve(3200, "P"),
)


def blind_valves(seed: int, count: int = 10) -> tuple[Valve, ...]:
    """Valves whose faults only the seed and the event file tell (see machines.blind_fleet)."""
    rng = np.random.default_rng([seed, stable_hash("blind valves")])
    fleet = []
    for i in range(count):
        wear = problem = None
        if rng.random() < 0.7:
            start = float(rng.uniform(0.55, 0.75))
            wear = Wear(
                list(ValveFault)[rng.integers(len(ValveFault))],
                start,
                start + float(rng.uniform(0.10, 0.22)),
                float(rng.uniform(0.6, 1.2)),
                float(rng.uniform(1.0, 2.5)),
            )
        elif rng.random() < 0.6:
            start = float(rng.uniform(0.55, 0.8))
            kind = list(LoopProblem)[rng.integers(len(LoopProblem))]
            problem = Problem(kind, start, start + float(rng.uniform(0.03, 0.12)))
        letter = "FPT"[rng.integers(3)]
        fleet.append(Valve(7010 + 10 * i, letter, wear, problem))
    return tuple(fleet)


class ValveSimulator:
    """One valve over [start, end)."""

    def __init__(self, valve: Valve, start: datetime, end: datetime, seed: int) -> None:
        self.valve, self.start, self.end, self.seed = valve, start, end, seed
        first = math.ceil(start.timestamp() / HOUR) * HOUR
        self.hours = np.arange(first, math.floor(end.timestamp() / HOUR) * HOUR, HOUR, dtype=float)
        self.t = minute_grid(start, end)
        self.t = self.t[(self.t >= first) & (self.t < first + HOUR * len(self.hours))]
        unit = np.random.default_rng([seed, stable_hash(valve.device, "unit")])
        self.opening = float(unit.uniform(48, 65))  # travel at the nominal point
        self.nominal = float(unit.uniform(50, 65))  # process value there
        self.supply = float(unit.uniform(9, 14))
        self.back = 0.55 * self.supply  # behind the valve

    def _rng(self, *what: object) -> np.random.Generator:
        parts = (self.valve.device, self.start.isoformat(), *what)
        return np.random.default_rng([self.seed, stable_hash(*parts)])

    def at(self, fraction: float) -> float:
        return (self.start + fraction * (self.end - self.start)).timestamp()

    def wear_of(self, kind: ValveFault) -> FloatArray:
        """The fault's size in each hour."""
        w = self.valve.wear
        if w is None or w.kind is not kind:
            return np.zeros_like(self.hours)
        begin, end = self.at(w.start), self.at(w.repaired)
        grown = np.clip((self.hours - begin) / (end - begin), 0, 1) ** w.power * w.size
        return np.where(self.hours < end, grown, 0.0)

    def has(self, kind: LoopProblem) -> npt.NDArray[np.bool_]:
        p = self.valve.problem
        if p is None or p.kind is not kind:
            return np.zeros(len(self.hours), dtype=bool)
        return (self.hours >= self.at(p.start)) & (self.hours < self.at(p.end))

    def manual(self) -> npt.NDArray[np.bool_]:
        """About one shift in thirty, and while the valve is repaired."""
        shift = self.hours // (8 * HOUR)
        _, which = np.unique(shift, return_inverse=True)
        manual = (self._rng("manual").random(which.max() + 1) < 1 / 30)[which]
        if (w := self.valve.wear) is not None:
            repaired = self.at(w.repaired)
            manual |= (self.hours >= repaired) & (self.hours < repaired + REPAIR.total_seconds())
        return np.asarray(manual, dtype=bool)

    def run(self) -> tuple[dict[str, FloatArray], dict[str, FloatArray]]:
        """The items per minute and the loop results per hour, without instrument noise on
        what is not measured in the loop itself."""
        count, noise = len(self.hours), self._rng("noise")
        minutes = count * 60
        daily = 3 * np.sin(2 * math.pi * (self.t / 86400 - 0.3))
        sp = self.nominal + daily + drifting(self._rng("sp"), minutes, 5.0, 10)
        sp = np.clip(sp, 30, 85)
        ps = self.supply + drifting(self._rng("ps"), minutes, 0.35, 14)
        # Not measured: what the model has to live with.
        behind = self.back + drifting(self._rng("back"), minutes, 0.15, 20)[::60]
        ps_hour, sp_hour = (np.append(x, x[-1]) for x in (ps, sp))

        tau, dead = DYNAMICS[self.valve.letter]
        gain = self.nominal * math.log(RANGEABILITY) / 100
        closed = max(dead, tau / 3)
        ti = min(tau, 4 * (closed + dead))
        kc = tau / (gain * (closed + dead)) * np.where(self.has(LoopProblem.TUNING), 2.4, 1.0)
        band = FRICTION + 6.0 * self.wear_of(ValveFault.STICTION)
        deviation = 10.0 * self.wear_of(ValveFault.POSITIONER)
        lag = 1.0 + 25.0 * self.wear_of(ValveFault.ACTUATOR)
        capacity = (1 - 0.35 * self.wear_of(ValveFault.PLUGGING)) * (
            1 + 0.40 * self.wear_of(ValveFault.TRIM)
        )
        disturbed = np.where(self.has(LoopProblem.DISTURBANCE), 5.0, 0.0)
        period = 12 * (tau / 3 + dead)
        automatic = ~self.manual()
        drop = self.supply - self.back
        at_hour = np.arange(count) * 60

        def flow(travel: FloatArray, pressure: FloatArray) -> FloatArray:
            trim = RANGEABILITY ** ((travel - self.opening) / 100)
            out: FloatArray = self.nominal * capacity * trim * np.sqrt((pressure - behind) / drop)
            return out

        # Every hour starts settled at its own operating point.
        wanted = sp_hour[at_hour] / (capacity * np.sqrt((ps_hour[at_hour] - behind) / drop))
        settled = self.opening + 100 * np.log(wanted / self.nominal) / math.log(RANGEABILITY)
        travel = np.clip(settled, 0, 100)
        demand = np.clip(travel + deviation, 0, 100)
        process = flow(travel, ps_hour[at_hour])
        pipe = [travel.copy() for _ in range(dead)]
        error = np.zeros(count)
        stuck, ripple, stem = np.zeros(count), np.zeros(count), demand.copy()

        kept: dict[str, list[FloatArray]] = {x: [] for x in ("PV", "SP", "OP", "VP", "PS")}
        errors = np.empty((HOUR, count), dtype=np.float32)
        demands = np.empty((HOUR, count), dtype=np.float32)
        moved, reversals = np.zeros(count), np.zeros(count)
        extreme, direction = demand.copy(), np.zeros(count)
        for second in range(-WARM_UP_S, HOUR):
            minute, part = divmod(max(second, 0), 60)
            here = at_hour + minute
            set_point = sp_hour[here] + part / 60 * (sp_hour[here + 1] - sp_hour[here])
            pressure = ps_hour[here] + part / 60 * (ps_hour[here + 1] - ps_hour[here])
            ripple += -ripple / 60 + noise.normal(0, 0.06, count)
            process += (flow(pipe[second % dead], pressure) + ripple - process) / tau
            outside = disturbed * np.sin(2 * math.pi * (self.hours + second) / period)
            measured = np.clip(process + outside + noise.normal(0, 0.12, count), 0, 100)

            before, error = error, set_point - measured
            change = np.where(automatic, kc * (error - before + error / ti), 0.0)
            last, demand = demand, np.clip(demand + change, 0, 100)

            # He et al.: the stem moves only after more than the static band, and then slips
            stuck += demand - last
            slips = np.abs(stuck) > band
            rest = np.where(slips, np.copysign(0.3 * band, stuck), stuck)
            stem += stuck - rest
            stuck = rest
            travel = np.clip(travel + (stem - deviation - travel) / lag, 0, 100)
            pipe[second % dead] = travel

            if second < 0:
                extreme = demand.copy()
                continue
            errors[second], demands[second] = error, demand
            moved += np.abs(demand - last)
            back = np.where(
                direction == 0, np.abs(demand - extreme), direction * (extreme - demand)
            )
            turned = back > REVERSAL_PCT
            reversals += turned & (direction != 0)
            direction = np.where(
                turned, np.where(direction == 0, np.sign(demand - extreme), -direction), direction
            )
            further = direction * (demand - extreme) > 0
            extreme = np.where(turned | further, demand, extreme)
            if part == 0:
                for name, value in (
                    ("PV", measured),
                    ("SP", set_point),
                    ("OP", demand),
                    ("VP", travel),
                    ("PS", pressure),
                ):
                    kept[name].append(value.copy())

        items = {name: np.stack(rows, axis=1).ravel() for name, rows in kept.items()}
        items["MODE"] = np.repeat(np.where(automatic, AUTO, MANUAL), 60)
        results = {
            "RMSE": np.sqrt((errors.astype(np.float64) ** 2).mean(axis=0)),
            "TRAVEL": moved,
            "REVERSALS": reversals,
            "REGULARITY": 100 * _regularity(errors),
            "STICTION": 100 * _stiction_index(demands),
        }
        return items, results

    def frame(self) -> pd.DataFrame:
        """What reaches the historian: ts, tag, value and quality, tag by tag."""
        items, results = self.run()
        frames = []
        for name in (*ITEMS, *RESULTS):
            rng = self._rng("instrument", name)
            hourly = name in results
            values = results[name] if hourly else items[name]
            # An hour's results are known at its end.
            seconds = self.hours + HOUR if hourly else self.t
            values = values + rng.normal(0, {"VP": 0.15, "PS": 0.01}.get(name, 0.0), len(values))
            if name == "VP":  # the travel transmitter wanders with temperature
                values = values + drifting(rng, len(values), 0.2, 100)
            _, lo, hi, _ = UNITS[name]
            bad = (rng.random(len(values)) < BAD_RATE) & (not hourly)
            frames.append(
                pd.DataFrame(
                    {
                        "ts": pd.to_datetime(seconds, unit="s", utc=True),
                        "tag": self.valve.tag(name),
                        "value": np.round(np.clip(values, lo, hi), 3),
                        "quality": np.where(bad, "Bad", "Good"),
                    }
                )
            )
        data = pd.concat(frames, ignore_index=True)
        return data[data["ts"] < pd.Timestamp(self.end)]


def _regularity(errors: npt.NDArray[np.float32]) -> FloatArray:
    """The highest autocorrelation of the control error after it first turns negative: near
    1 for a steady cycle, near 0 for noise. One value per column."""
    x = errors - errors.mean(axis=0)
    size = 2 * len(x)
    spectrum = np.fft.rfft(x, n=size, axis=0)
    acf = np.fft.irfft(np.abs(spectrum) ** 2, n=size, axis=0)[: len(x) // 2]
    acf = acf / np.maximum(acf[0], 1e-12)
    after = np.maximum.accumulate(acf < 0, axis=0)
    peak: FloatArray = np.where(after, acf, 0.0).max(axis=0).astype(np.float64)
    return peak


SHORTEST = 8  # samples in a half cycle


def _stiction_index(demands: npt.NDArray[np.float32]) -> FloatArray:
    """Per column, how much better a triangle fits the demand's half cycles than a sine: a
    sticking valve gives a square flow, which the controller integrates to a triangle (near
    1); other causes give a sine (near 0). Noise gives values in between."""
    index = np.full(demands.shape[1], 0.5)
    for column in range(demands.shape[1]):
        y = demands[:, column].astype(np.float64)
        trend = np.convolve(np.pad(y, 300, mode="edge"), np.ones(601) / 601, mode="valid")
        y = y - trend
        turns = np.flatnonzero(np.diff(np.signbit(y).astype(np.int8)))
        sine = triangle = 0.0
        for a, b in zip(turns[:-1] + 1, turns[1:] + 1, strict=True):
            if b - a < SHORTEST:
                continue
            half, x = np.abs(y[a:b]), (np.arange(b - a) + 0.5) / (b - a)
            sine += _misfit(half, np.sin(math.pi * x))
            # The peak of a sticking valve's triangle need not be in the middle.
            peak = min(max(x[int(np.argmax(half))], 0.2), 0.8)
            triangle += _misfit(half, np.where(x < peak, x / peak, (1 - x) / (1 - peak)))
        if sine + triangle > 0:
            index[column] = sine / (sine + triangle)
    return index


def _misfit(values: FloatArray, shape: FloatArray) -> float:
    """Squared error of the best multiple of the shape."""
    scale = float(values @ shape) / float(shape @ shape)
    return float(((values - scale * shape) ** 2).sum())


def valve_events(fleet: Sequence[Valve], start: datetime, end: datetime) -> Iterator[Event]:
    """Loop problems are marked not detectable: a model of the valve should not raise an
    alert for them. If it does, they tell what the diagnosis should name."""
    period = end - start
    for valve in fleet:
        if (w := valve.wear) is not None:
            yield Event(
                valve.asset,
                start + w.start * period,
                start + w.repaired * period,
                CAUSE[w.kind],
                failure_mode=FAILURE_MODE[w.kind],
            )
        if (p := valve.problem) is not None:
            yield Event(
                valve.asset,
                start + p.start * period,
                start + p.end * period,
                PROBLEM_CAUSE[p.kind],
                detectable=False,
                failure_mode=PROBLEM_MODE[p.kind],
            )


def valve_frames(
    fleet: Sequence[Valve], start: datetime, end: datetime, seed: int
) -> Iterator[pd.DataFrame]:
    for valve in fleet:
        yield ValveSimulator(valve, start, end, seed).frame()
