"""Simulated centrifugal pumps and compressors with developing faults, one sample a minute.

SYNTHETIC DATA. It exists to build, test and compare models before machine tags are
available from a plant; it does not prove detection on real machines (AC-04).

The sensors of a machine are calculated from its operating point, so they belong together
the way measured ones do, and a fault acts on the physical quantity it changes:

    operation     demand, turndown, trips and duty/standby rotation; ambient temperature
                  with seasons, days and weather
    pump          head over flow, efficiency around the best point, shaft power, motor
                  current; cavitation when the suction pressure falls too low
    compressor    polytropic compression: the discharge temperature follows from the
                  pressure ratio and the efficiency
    temperatures  first-order lag, so bearings warm up over an hour and cool down slowly
    vibration     healthy level inside zone A or B, a fault of size 1 about at the C/D
                  boundary: ISO 10816-7 category I up to 200 kW (2.5, 4.0 and 6.6 mm/s RMS)
                  for the pumps, ISO 7919-3 (4800, 9000 and 13200 / sqrt(rpm) µm) for shafts

Each machine is healthy for the first part of the period, long enough to train on. A fault
then grows until the machine trips, and it runs healthy again after the repair. Instrument
faults (drift, frozen, spikes, signal lost) come and go on their own.

The same seed, start and end give the same data.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from functools import cached_property
from typing import Any

import numpy as np
import pandas as pd

from pmp.demo.events import Event
from pmp.demo.model import (
    DAY,
    FloatArray,
    drifting,
    follow,
    load_profile,
    minute_grid,
    stable_hash,
)
from pmp.demo.model import ambient as climate

PUMP_ZONES = (2.5, 4.0, 6.6)  # mm/s RMS
COMPRESSOR_RPM = 9500.0
SHAFT_ZONES = tuple(k / math.sqrt(COMPRESSOR_RPM) for k in (4800.0, 9000.0, 13200.0))  # µm
REPAIR = timedelta(days=2)
BAD_RATE = 0.0005
G = 9.81


class Kind(StrEnum):
    PUMP = "centrifugal_pump"
    COMPRESSOR = "centrifugal_compressor"


class MachineFault(StrEnum):
    BEARING = "bearing"
    CAVITATION = "cavitation"
    IMPELLER = "impeller"
    MISALIGNMENT = "misalignment"
    FOULING = "fouling"
    THRUST = "thrust"
    IMBALANCE = "imbalance"
    OIL_COOLER = "oil_cooler"


class InstrumentFault(StrEnum):
    DRIFT = "drift"
    FROZEN = "frozen"
    SPIKES = "spikes"
    LOST = "lost"


FAULTS_OF = {
    Kind.PUMP: (
        MachineFault.BEARING,
        MachineFault.CAVITATION,
        MachineFault.IMPELLER,
        MachineFault.MISALIGNMENT,
    ),
    Kind.COMPRESSOR: (
        MachineFault.FOULING,
        MachineFault.THRUST,
        MachineFault.IMBALANCE,
        MachineFault.OIL_COOLER,
    ),
}
CAUSE = {
    MachineFault.BEARING: "Drive-end bearing wear: vibration, then temperature rise",
    MachineFault.CAVITATION: "Suction strainer blocks: suction pressure falls until it cavitates",
    MachineFault.IMPELLER: "Impeller and wear-ring erosion: head and efficiency are lost",
    MachineFault.MISALIGNMENT: "Shaft misalignment: vibration at both bearings",
    MachineFault.FOULING: "Fouled gas path: efficiency falls, discharge temperature rises",
    MachineFault.THRUST: "Thrust bearing wear: axial displacement and pad temperature rise",
    MachineFault.IMBALANCE: "Rotor imbalance from deposits: shaft vibration rises",
    MachineFault.OIL_COOLER: "Fouled lube oil cooler: oil and all bearings run warmer",
}
FAILURE_MODE = {  # codes of pmp/content/failure_modes.json
    MachineFault.BEARING: "de_bearing_wear",
    MachineFault.CAVITATION: "cavitation",
    MachineFault.IMPELLER: "impeller_wear",
    MachineFault.MISALIGNMENT: "misalignment",
    MachineFault.FOULING: "gas_path_fouling",
    MachineFault.THRUST: "thrust_bearing_degradation",
    MachineFault.IMBALANCE: "rotor_imbalance",
    MachineFault.OIL_COOLER: "lube_oil_cooler_fouling",
}
INSTRUMENT_CAUSE = {
    InstrumentFault.DRIFT: "slow drift",
    InstrumentFault.FROZEN: "frozen value",
    InstrumentFault.SPIKES: "spikes",
    InstrumentFault.LOST: "signal lost",
}


# ISA-5.1 letters: the gateway's group of the tag and its unit.
_LETTERS = {
    "II": ("Current", "A"),
    "PI": ("Pressure", "barg"),
    "TI": ("Temperature", "°C"),
    "FI": ("Flow", "m³/h"),
    "SI": ("Speed", "rpm"),
    "ZI": ("Vibration", "µm"),
    "VI": ("Vibration", "mm/s"),
}


@dataclass(frozen=True)
class Signal:
    """One sensor; its range starts at 0."""

    role: str
    letters: str
    loop: int  # added to the machine's number
    name: str
    hi: float
    noise: float  # standard deviation of the measurement, in the unit
    decimals: int = 2
    other_unit: str = ""

    @property
    def line(self) -> str:
        return _LETTERS[self.letters][0]

    @property
    def unit(self) -> str:
        return self.other_unit or _LETTERS[self.letters][1]


_DE, _NDE = "Drive-end", "Non-drive-end"
SIGNALS = {
    Kind.PUMP: (
        Signal("motor_current", "II", 1, "Motor current", 300, 0.4, 1),
        Signal("suction_pressure", "PI", 1, "Suction pressure", 6, 0.01, 3),
        Signal("discharge_pressure", "PI", 2, "Discharge pressure", 25, 0.03),
        Signal("flow", "FI", 1, "Flow", 350, 0.8, 1),
        Signal("de_bearing_temp", "TI", 1, f"{_DE} bearing temperature", 150, 0.1),
        Signal("nde_bearing_temp", "TI", 2, f"{_NDE} bearing temperature", 150, 0.1),
        Signal("de_vibration", "VI", 1, f"{_DE} bearing vibration", 25, 0.03),
        Signal("nde_vibration", "VI", 2, f"{_NDE} bearing vibration", 25, 0.03),
    ),
    Kind.COMPRESSOR: (
        Signal("motor_current", "II", 1, "Motor current", 500, 0.4, 1),
        Signal("suction_pressure", "PI", 1, "Suction pressure", 10, 0.008, 3),
        Signal("discharge_pressure", "PI", 2, "Discharge pressure", 40, 0.03),
        Signal("suction_temp", "TI", 1, "Suction temperature", 100, 0.1),
        Signal("discharge_temp", "TI", 2, "Discharge temperature", 250, 0.2),
        Signal("suction_flow", "FI", 1, "Suction flow", 100, 0.25, 2, "kNm³/h"),
        Signal("speed", "SI", 1, "Shaft speed", 12000, 2.0, 0),
        Signal("de_bearing_temp", "TI", 3, f"{_DE} bearing temperature", 150, 0.1),
        Signal("nde_bearing_temp", "TI", 4, f"{_NDE} bearing temperature", 150, 0.1),
        Signal("thrust_pad_temp", "TI", 5, "Thrust pad temperature", 150, 0.1),
        Signal("axial_displacement", "ZI", 1, "Axial displacement", 1000, 1.5, 1),
        Signal("de_vibration_x", "VI", 1, f"{_DE} shaft vibration X", 200, 0.4, 1, "µm"),
        Signal("de_vibration_y", "VI", 2, f"{_DE} shaft vibration Y", 200, 0.4, 1, "µm"),
        Signal("nde_vibration_x", "VI", 3, f"{_NDE} shaft vibration X", 200, 0.4, 1, "µm"),
        Signal("nde_vibration_y", "VI", 4, f"{_NDE} shaft vibration Y", 200, 0.4, 1, "µm"),
        Signal("lube_oil_supply_temp", "TI", 6, "Lube oil supply temperature", 100, 0.1),
        Signal("lube_oil_pressure", "PI", 3, "Lube oil supply pressure", 4, 0.005, 3),
    ),
}


@dataclass(frozen=True)
class Defect:
    """An equipment fault. It begins at `start` and trips the machine at `trip` (fractions of
    the period) with `size` 1 at about the danger limit, growing with the given power."""

    kind: MachineFault
    start: float
    trip: float
    size: float = 1.0
    power: float = 2.0


@dataclass(frozen=True)
class Failing:
    """An instrument fault from `start`, for `hours`."""

    kind: InstrumentFault
    role: str
    start: float
    hours: float


@dataclass(frozen=True)
class TightBearing:
    """A drive-end bearing that is too tight while it is cold, from `start` on: after every
    start it warms up too fast and runs hot, until it has settled. A warm machine shows
    nothing. At `size` 1 it peaks some 35 °C over its usual temperature."""

    start: float
    size: float = 1.0


@dataclass(frozen=True)
class Machine:
    code: str
    number: int  # its tags are number + 1, 2, ...
    kind: Kind
    defect: Defect | None = None
    failing: Failing | None = None
    rotates: bool = False  # stands by one week in four
    tight: TightBearing | None = None  # shows only in the hours after a start

    @property
    def asset(self) -> str:
        return f"TEST-{self.code}"

    def device(self, signal: Signal) -> str:
        return f"{signal.letters}{self.number + signal.loop}"


_P, _K, _F, _I = Kind.PUMP, Kind.COMPRESSOR, MachineFault, InstrumentFault
FLEET = (
    Machine("P-11A", 1110, _P, Defect(_F.BEARING, 0.62, 0.92), Failing(_I.DRIFT, "flow", 0.58, 90)),
    Machine("P-11B", 1120, _P, None, Failing(_I.FROZEN, "nde_bearing_temp", 0.75, 30), True),
    Machine("P-12", 1210, _P, Defect(_F.CAVITATION, 0.70, 0.90, 1.0, 1.0)),
    Machine("P-13", 1310, _P, Defect(_F.IMPELLER, 0.55, 0.95, 1.0, 1.0)),
    Machine("P-14", 1410, _P, Defect(_F.MISALIGNMENT, 0.75, 0.85, 0.7, 0.3)),
    Machine(
        "K-11",
        2110,
        _K,
        Defect(_F.FOULING, 0.55, 0.95, 1.0, 1.0),
        Failing(_I.LOST, "suction_temp", 0.65, 12),
    ),
    Machine("K-12", 2210, _K, Defect(_F.THRUST, 0.68, 0.93, 1.0, 3.0)),
    Machine("K-13", 2310, _K, Defect(_F.IMBALANCE, 0.72, 0.90)),
    Machine("K-14", 2410, _K, Defect(_F.OIL_COOLER, 0.60, 0.90, 1.0, 1.0)),
    Machine("K-15", 2510, _K, None, Failing(_I.SPIKES, "de_vibration_x", 0.80, 24)),
)


def blind_fleet(seed: int, pumps: int = 5, compressors: int = 5) -> tuple[Machine, ...]:
    """Machines whose faults only the seed and the event file tell: kind, time, speed, size
    and whether there is one at all. For testing a model by someone who did not build it."""
    rng = np.random.default_rng([seed, stable_hash("blind fleet")])
    fleet = []
    for i in range(pumps + compressors):
        kind = _P if i < pumps else _K
        n = i + 1 if kind is _P else i - pumps + 1
        defect = failing = None
        if rng.random() < 0.7:
            start = float(rng.uniform(0.55, 0.8))
            defect = Defect(
                FAULTS_OF[kind][rng.integers(len(FAULTS_OF[kind]))],
                start,
                start + float(rng.uniform(0.05, 0.18)),
                float(rng.uniform(0.6, 1.3)),
                float(rng.uniform(1.0, 3.0)),
            )
        if rng.random() < 0.5:
            failing = Failing(
                list(InstrumentFault)[rng.integers(len(InstrumentFault))],
                SIGNALS[kind][rng.integers(len(SIGNALS[kind]))].role,
                float(rng.uniform(0.55, 0.95)),
                float(rng.uniform(6, 96)),
            )
        letter, base = ("P", 5000) if kind is _P else ("K", 6000)
        fleet.append(
            Machine(
                f"{letter}-5{n}", base + 100 * n, kind, defect, failing, bool(rng.random() < 0.2)
            )
        )
    return tuple(fleet)


# ------------------------------------------------------------------ building blocks


def _lag(target: FloatArray, minutes: float) -> FloatArray:
    """First-order lag, settled at the first value."""
    keep = math.exp(-1 / minutes)
    return follow((1 - keep) * target, keep, float(target[0]) if len(target) else 0.0)


class MachineSimulator:
    """One machine over [start, end), a sample a minute."""

    def __init__(self, machine: Machine, start: datetime, end: datetime, seed: int) -> None:
        self.machine, self.start, self.end, self.seed = machine, start, end, seed
        self.t = minute_grid(start, end)
        # What makes this machine differ from its sisters stays the same in every period.
        unit = np.random.default_rng([seed, stable_hash(machine.code, "unit")])
        self._unit = {name: float(unit.uniform(-1, 1)) for name in ("rated", "eff", "vib", "temp")}

    def _rng(self, *what: object) -> np.random.Generator:
        code = "site" if what[0] == "weather" else self.machine.code
        return np.random.default_rng([self.seed, stable_hash(code, self.start.isoformat(), *what)])

    def _slow(self, name: str, size: float, hours: float) -> FloatArray:
        return drifting(self._rng("slow", name), len(self.t), size, hours)

    def at(self, fraction: float) -> datetime:
        return self.start + fraction * (self.end - self.start)

    # -------------------------------------------------------------- operation

    @cached_property
    def severity(self) -> FloatArray:
        d = self.machine.defect
        if d is None:
            return np.zeros_like(self.t)
        begin, trip = self.at(d.start).timestamp(), self.at(d.trip).timestamp()
        grown = np.clip((self.t - begin) / (trip - begin), 0, 1) ** d.power * d.size
        out: FloatArray = np.where(self.t < trip, grown, 0.0)
        return out

    def _severity(self, kind: MachineFault) -> FloatArray:
        d = self.machine.defect
        return self.severity if d is not None and d.kind is kind else np.zeros_like(self.t)

    @cached_property
    def load(self) -> FloatArray:
        """Share of the rated flow, 0 when stopped."""
        load = load_profile(self.seed, self.machine.asset, self.t, quiet_from=math.inf)
        if self.machine.rotates:
            week = np.floor((self.t - self.start.timestamp()) / (7 * DAY))
            load = np.where(week % 4 == 3, 0.0, load)
        if (d := self.machine.defect) is not None:
            trip = self.at(d.trip).timestamp()
            load = np.where((self.t >= trip) & (self.t < trip + REPAIR.total_seconds()), 0.0, load)
        varied: FloatArray = np.where(load > 0, load + self._slow("demand", 0.015, 2), 0.0)
        return np.clip(varied, 0.0, 1.1)

    @cached_property
    def _tight(self) -> FloatArray:
        """Extra heat of a tight drive-end bearing, as the temperature it would settle at."""
        fault, on = self.machine.tight, self.load > 0
        if fault is None:
            return np.zeros_like(self.t)
        index = np.arange(len(self.t))
        stopped = np.maximum.accumulate(np.where(on, -1, index))  # the last minute it stood
        heat = 80 * fault.size * np.exp(-(index - stopped) / 60)
        began = (stopped >= 0) & (self.t >= self.at(fault.start).timestamp())
        out: FloatArray = np.where(on & began, heat, 0.0)
        return out

    @cached_property
    def ambient(self) -> FloatArray:
        return climate(self.t) + drifting(self._rng("weather"), len(self.t), 3.0, 40)

    # -------------------------------------------------------------- physics

    def values(self) -> dict[str, FloatArray]:
        """Each role's true value before the instrument."""
        return self._pump() if self.machine.kind is Kind.PUMP else self._compressor()

    def _pump(self) -> dict[str, FloatArray]:
        q, on, u = self.load, self.load > 0, self._unit
        wear = self._severity(MachineFault.IMPELLER)
        rated_flow = 240 * (1 + 0.08 * u["rated"])
        strainer = self._severity(MachineFault.CAVITATION)
        suction = 3.0 + self._slow("suction", 0.08, 12) - (0.15 + 2.6 * strainer) * q**2
        # Vapour forms once the suction pressure falls below what the pump needs.
        cavitation = np.where(on, np.clip((1.4 - suction) / 1.2, 0, 1), 0.0)
        head = 120 * (1.22 - 0.22 * q**2) * (1 - 0.14 * wear) * (1 - 0.20 * cavitation)
        efficiency = (0.77 + 0.02 * u["eff"]) * (1 - 0.8 * (q - 0.95) ** 2) * (1 - 0.12 * wear)
        # Less head moves less liquid through the same pipework.
        flow = rated_flow * q * (1 - 0.07 * wear) * (1 - 0.25 * cavitation)
        shaft_kw = 1000 * G * flow / 3600 * head / efficiency / 1000
        active = shaft_kw * 1000 / (math.sqrt(3) * 400 * 0.90 * 0.95)
        current = np.where(on, np.hypot(active, 62), 0.0)

        bearing = self._severity(MachineFault.BEARING)
        shafts = self._severity(MachineFault.MISALIGNMENT)
        away = np.abs(q - 1)
        hydraulic = 1 + 2.5 * away**2  # recirculation away from the best point
        base = 1.45 * (1 + 0.15 * u["vib"]) * hydraulic * (1 + self._slow("vib", 0.05, 6))
        rough = 1 + 0.25 * cavitation * self._rng("rough").standard_normal(len(self.t))
        de = base + 5.2 * bearing + 4.8 * shafts + 3.2 * cavitation * rough
        nde = 0.85 * base + 1.1 * bearing + 3.4 * shafts + 2.6 * cavitation * rough

        room = self.ambient + 3
        warm = 1 + 0.08 * u["temp"]
        friction = bearing**1.5  # heat follows the vibration, later
        de_temp = room + np.where(on, warm * (24 + 9 * q) + 32 * friction + 6 * shafts, 0.0)
        de_temp = de_temp + self._tight
        nde_temp = room + np.where(on, warm * (21 + 6 * q) + 5 * friction + 4 * shafts, 0.0)
        return {
            "motor_current": current,
            "suction_pressure": suction,
            # Stopped, the check valve keeps most of the header pressure away.
            "discharge_pressure": np.where(on, suction + 1000 * G * head / 1e5, suction + 0.2),
            "flow": np.where(on, flow, 0.0),
            "de_bearing_temp": _lag(de_temp, 45),
            "nde_bearing_temp": _lag(nde_temp, 45),
            "de_vibration": np.where(on, de, 0.05),
            "nde_vibration": np.where(on, nde, 0.05),
        }

    def _compressor(self) -> dict[str, FloatArray]:
        q, on, u = self.load, self.load > 0, self._unit
        fouling = self._severity(MachineFault.FOULING)
        suction = 5.0 + self._slow("suction", 0.06, 10)
        suction_temp = 32 + 0.35 * (self.ambient - 15) + self._slow("gas", 0.5, 8)
        ratio = 3.6 * (1.12 - 0.12 * q**2) * (1 - 0.05 * fouling)
        efficiency = (0.79 + 0.012 * u["eff"]) * (1 - 0.35 * (q - 0.95) ** 2) - 0.085 * fouling
        k = 1.30
        rise = (suction_temp + 273.15) * (ratio ** ((k - 1) / (k * efficiency)) - 1)
        flow = 62 * (1 + 0.06 * u["rated"]) * q * (1 - 0.12 * fouling)
        mass = flow * 1000 / 22.414 * 18.0 / 3600  # kg/s of an 18 g/mol gas
        shaft_kw = mass * 2.05 * rise
        active = shaft_kw * 1000 / (math.sqrt(3) * 6600 * 0.90 * 0.96)
        current = np.where(on, np.hypot(active, 45), 0.0)
        discharge = (suction + 1.013) * ratio - 1.013
        push = np.where(on, (discharge - suction) / 16.0, 0.0)  # axial thrust, 1 at rating

        thrust = self._severity(MachineFault.THRUST)
        rotor = self._severity(MachineFault.IMBALANCE)
        cooler = self._severity(MachineFault.OIL_COOLER)
        oil = 45 + self._slow("oil", 0.3, 5) + cooler * (15 + 0.5 * (self.ambient - 15))
        oil = _lag(np.where(on, oil, 35.0), 30)
        warm = 1 + 0.06 * u["temp"]
        base = 24 * (1 + 0.15 * u["vib"]) * (1 + 0.6 * (q - 1) ** 2)
        # Thinner oil damps less.
        base = base * (1 + self._slow("vib", 0.04, 6)) * (1 + 0.006 * (oil - 45))
        room = self.ambient + 5

        def journal(rise_c: float, extra: FloatArray) -> FloatArray:
            return _lag(np.where(on, oil + warm * rise_c + extra, np.maximum(room, 30.0)), 25)

        axial = 260 + 70 * push + 1.2 * (oil - 45) + 260 * thrust + self._slow("axial", 3, 9)
        roles = {
            "motor_current": current,
            "suction_pressure": np.where(on, suction, 5.4),
            "discharge_pressure": np.where(on, discharge, 5.6),
            "suction_temp": _lag(np.where(on, suction_temp, room), 20),
            "discharge_temp": _lag(np.where(on, suction_temp + rise, room), 15),
            "suction_flow": np.where(on, flow, 0.0),
            "speed": np.where(on, COMPRESSOR_RPM - 25 * q, 0.0),
            "de_bearing_temp": journal(27, 9 * rotor + self._tight),
            "nde_bearing_temp": journal(24, 4 * rotor),
            "thrust_pad_temp": journal(22, 16 * push + 30 * thrust),
            "axial_displacement": np.where(on, axial, 200.0),
            "lube_oil_supply_temp": oil,
            "lube_oil_pressure": np.where(on, 2.1 - 0.012 * (oil - 45), 1.9),
        }
        for role, share, grows in (
            ("de_vibration_x", 1.0, 112.0),
            ("de_vibration_y", 0.92, 98.0),
            ("nde_vibration_x", 0.85, 45.0),
            ("nde_vibration_y", 0.80, 40.0),
        ):
            roles[role] = np.where(on, share * base + grows * rotor + 12 * thrust, 2.0)
        return roles

    # -------------------------------------------------------------- instruments

    def frame(self) -> pd.DataFrame:
        """What the gateway sends: ts, tag, value and quality, tag by tag."""
        true = self.values()
        times = pd.to_datetime(self.t, unit="s", utc=True)
        frames = []
        for signal in SIGNALS[self.machine.kind]:
            rng = self._rng("instrument", signal.role)
            shown = true[signal.role] + rng.normal(0, signal.noise, len(self.t))
            sent = np.ones(len(self.t), dtype=bool)
            if (f := self.machine.failing) is not None and f.role == signal.role:
                shown, sent = self._failing(f, signal, shown, rng)
            shown = np.round(np.clip(shown, 0.0, signal.hi), signal.decimals)
            bad = rng.random(len(self.t)) < BAD_RATE
            frames.append(
                pd.DataFrame(
                    {
                        "ts": times[sent],
                        "tag": f"{self.machine.device(signal)}.PV",
                        "value": shown[sent],
                        "quality": np.where(bad, "Bad", "Good")[sent],
                    }
                )
            )
        return pd.concat(frames, ignore_index=True)

    def _failing(
        self, fault: Failing, signal: Signal, shown: FloatArray, rng: np.random.Generator
    ) -> tuple[FloatArray, np.ndarray[Any, np.dtype[np.bool_]]]:
        begin, hours = self.at(fault.start).timestamp(), fault.hours * 3600
        during = (self.t >= begin) & (self.t < begin + hours)
        sent = np.ones(len(self.t), dtype=bool)
        if not during.any():
            return shown, sent
        out = shown.copy()
        span = signal.hi
        if fault.kind is InstrumentFault.DRIFT:
            out[during] += 0.12 * span * (self.t[during] - begin) / hours
        elif fault.kind is InstrumentFault.FROZEN:
            out[during] = out[during][0]
        elif fault.kind is InstrumentFault.SPIKES:
            out[during & (rng.random(len(self.t)) < 0.08)] += 0.35 * span
        else:
            sent = ~during
        return out, sent


# ------------------------------------------------------------------ what was wrong, and when


def machine_events(fleet: Sequence[Machine], start: datetime, end: datetime) -> Iterator[Event]:
    """Instrument faults are marked not detectable: data quality is to find them, and a
    model of the machine should not raise an alert for them."""
    for machine in fleet:
        period = end - start
        if (d := machine.defect) is not None:
            yield Event(
                machine.asset,
                start + d.start * period,
                start + d.trip * period,
                CAUSE[d.kind],
                failure_mode=FAILURE_MODE[d.kind],
            )
        if machine.tight is not None:
            yield Event(
                machine.asset,
                start + machine.tight.start * period,
                end,
                "Drive-end bearing too tight when cold: it warms up too fast after a start",
                failure_mode="de_bearing_wear",
            )
        if (f := machine.failing) is not None:
            signal = next(s for s in SIGNALS[machine.kind] if s.role == f.role)
            begin = start + f.start * period
            yield Event(
                machine.asset,
                begin,
                min(end, begin + timedelta(hours=f.hours)),
                f"Instrument {machine.device(signal)}: {INSTRUMENT_CAUSE[f.kind]}",
                detectable=False,
            )


def machine_frames(
    fleet: Sequence[Machine], start: datetime, end: datetime, seed: int
) -> Iterator[pd.DataFrame]:
    for machine in fleet:
        yield MachineSimulator(machine, start, end, seed).frame()
