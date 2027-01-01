"""Simulated machines with developing faults, one sample a minute: centrifugal pumps and
compressors, and for their own failure modes a reciprocating compressor, a plunger pump and a
waste heat boiler.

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
    bands         what a vibration monitoring system adds: imbalance is a force once a turn
                  (1x), misalignment a mix of 1x and 2x that differs from machine to machine,
                  a damaged rolling bearing rings at high frequency long before it shakes
    monitored     machines with these and other sensors a plant may add later: seal pot,
                  strainer, motor, shaft position, recycle valve, packing, feedwater balance

Each machine is healthy for the first part of the period, long enough to train on. A fault
then grows until the machine trips, and it runs healthy again after the repair. Instrument
faults (drift, frozen, spikes, signal lost) come and go on their own.

The same seed, start and end give the same data, whether or not a machine is monitored.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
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

BoolArray = np.ndarray[Any, np.dtype[np.bool_]]
PUMP_ZONES = (2.5, 4.0, 6.6)  # mm/s RMS
COMPRESSOR_RPM = 9500.0
SHAFT_ZONES = tuple(k / math.sqrt(COMPRESSOR_RPM) for k in (4800.0, 9000.0, 13200.0))  # µm
SURGE_LINE, CONTROL_LINE = 0.50, 0.55  # of the rated flow; the recycle valve opens at the second
REPAIR = timedelta(days=2)
BAD_RATE = 0.0005
G = 9.81


class Kind(StrEnum):
    PUMP = "centrifugal_pump"
    COMPRESSOR = "centrifugal_compressor"
    RECIPROCATING = "reciprocating_compressor"
    PLUNGER = "plunger_pump"
    BOILER = "waste_heat_boiler"


class MachineFault(StrEnum):
    BEARING = "bearing"
    CAVITATION = "cavitation"
    IMPELLER = "impeller"
    MISALIGNMENT = "misalignment"
    FOULING = "fouling"
    THRUST = "thrust"
    IMBALANCE = "imbalance"
    OIL_COOLER = "oil_cooler"
    SEAL = "seal"
    STRAINER = "strainer"
    MOTOR_WINDING = "motor_winding"
    MOTOR_BEARING = "motor_bearing"
    JOURNAL = "journal"
    RECYCLE_VALVE = "recycle_valve"
    COMPRESSOR_VALVE = "compressor_valve"
    PISTON_RINGS = "piston_rings"
    ROD_PACKING = "rod_packing"
    PUMP_VALVES = "pump_valves"
    PLUNGER_PACKING = "plunger_packing"
    TUBE_FOULING = "tube_fouling"
    WATER_SIDE = "water_side"
    TUBE_LEAK = "tube_leak"


class InstrumentFault(StrEnum):
    DRIFT = "drift"
    FROZEN = "frozen"
    SPIKES = "spikes"
    LOST = "lost"


FAULTS_OF = {  # what a blind fleet draws from: a longer list would change every such fleet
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
_F = MachineFault
MONITORED_FAULTS = {  # one machine each in a monitored fleet
    Kind.PUMP: (
        *FAULTS_OF[Kind.PUMP],
        _F.IMBALANCE,
        _F.SEAL,
        _F.STRAINER,
        _F.MOTOR_WINDING,
        _F.MOTOR_BEARING,
    ),
    Kind.COMPRESSOR: (
        *FAULTS_OF[Kind.COMPRESSOR],
        _F.MISALIGNMENT,
        _F.JOURNAL,
        _F.RECYCLE_VALVE,
        _F.MOTOR_WINDING,
        _F.MOTOR_BEARING,
    ),
    Kind.RECIPROCATING: (_F.COMPRESSOR_VALVE, _F.PISTON_RINGS, _F.ROD_PACKING),
    Kind.PLUNGER: (_F.PUMP_VALVES, _F.PLUNGER_PACKING),
    Kind.BOILER: (_F.TUBE_FOULING, _F.WATER_SIDE, _F.TUBE_LEAK),
}
CAUSE = {
    MachineFault.BEARING: "Drive-end bearing wear: vibration, then temperature rise",
    MachineFault.CAVITATION: "Restricted suction line: suction pressure falls until it cavitates",
    MachineFault.IMPELLER: "Impeller and wear-ring erosion: head and efficiency are lost",
    MachineFault.MISALIGNMENT: "Shaft misalignment: vibration at both bearings",
    MachineFault.FOULING: "Fouled gas path: efficiency falls, discharge temperature rises",
    MachineFault.THRUST: "Thrust bearing wear: axial displacement and pad temperature rise",
    MachineFault.IMBALANCE: "Rotor imbalance from deposits: shaft vibration rises",
    MachineFault.OIL_COOLER: "Fouled lube oil cooler: oil and all bearings run warmer",
    MachineFault.SEAL: "Mechanical seal leaks: seal pot level or pressure changes",
    MachineFault.STRAINER: "Suction strainer blocks: its pressure difference rises",
    MachineFault.MOTOR_WINDING: "Blocked motor cooling: the winding runs hotter at the same load",
    MachineFault.MOTOR_BEARING: "Motor bearing wear: motor vibration, then temperature rise",
    MachineFault.JOURNAL: "Drive-end journal bearing wear: bearing heats, shaft sinks",
    MachineFault.RECYCLE_VALVE: "Recycle valve leaks while closed: warm gas returns to suction",
    MachineFault.COMPRESSOR_VALVE: "Leaking compressor valve: hot gas returns, one cover heats",
    MachineFault.PISTON_RINGS: "Piston ring wear: hot gas passes the piston",
    MachineFault.ROD_PACKING: "Rod packing wear: more gas to the vent",
    MachineFault.PUMP_VALVES: "Pump valve wear: less flow at the same speed",
    MachineFault.PLUNGER_PACKING: "Plunger packing wear: more leak-off",
    MachineFault.TUBE_FOULING: "Gas-side fouling: less heat reaches the tubes",
    MachineFault.WATER_SIDE: "Scale in the tubes: the metal runs hotter",
    MachineFault.TUBE_LEAK: "Tube leak: more feedwater than steam and blowdown",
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
    MachineFault.SEAL: "mechanical_seal_leak",
    MachineFault.STRAINER: "blocked_strainer",
    MachineFault.MOTOR_WINDING: "motor_winding_overheating",
    MachineFault.MOTOR_BEARING: "motor_bearing_wear",
    MachineFault.JOURNAL: "de_journal_bearing_wear",
    MachineFault.RECYCLE_VALVE: "recycle_valve_leak",
    MachineFault.COMPRESSOR_VALVE: "valve_failure",
    MachineFault.PISTON_RINGS: "piston_ring_wear",
    MachineFault.ROD_PACKING: "rod_packing_leak",
    MachineFault.PUMP_VALVES: "pump_valve_wear",
    MachineFault.PLUNGER_PACKING: "packing_leak",
    MachineFault.TUBE_FOULING: "tube_fouling",
    MachineFault.WATER_SIDE: "water_side_deposits",
    MachineFault.TUBE_LEAK: "tube_leak",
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
    "LI": ("Level", "%"),
    "PDI": ("Pressure", "bar"),
    "UI": ("Calculated", "%"),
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
    Kind.RECIPROCATING: (
        Signal("motor_current", "II", 1, "Motor current", 400, 0.5, 1),
        Signal("suction_pressure", "PI", 1, "Suction pressure", 10, 0.01, 3),
        Signal("discharge_pressure", "PI", 2, "Discharge pressure", 40, 0.03),
        Signal("suction_mass_flow", "FI", 1, "Suction mass flow", 30, 0.05, 2, "t/h"),
        Signal("discharge_temp", "TI", 1, "Discharge temperature", 250, 0.2),
        Signal("crosshead_vibration", "VI", 1, "Crosshead vibration", 25, 0.05),
        Signal("rod_drop", "ZI", 1, "Rod drop", 1000, 2.0, 1),
        Signal("main_bearing_temp", "TI", 2, "Main bearing temperature", 150, 0.1),
    ),
    Kind.PLUNGER: (
        Signal("motor_current", "II", 1, "Motor current", 400, 0.5, 1),
        Signal("suction_pressure", "PI", 1, "Suction pressure", 16, 0.02, 3),
        Signal("discharge_pressure", "PI", 2, "Discharge pressure", 250, 0.4, 1),
        Signal("flow", "FI", 1, "Flow", 60, 0.1),
        Signal("crankcase_temp", "TI", 1, "Crankcase oil temperature", 120, 0.1),
        Signal("frame_vibration", "VI", 1, "Frame vibration", 25, 0.05),
    ),
    Kind.BOILER: (
        Signal("gas_inlet_temp", "TI", 1, "Flue gas inlet temperature", 1200, 1.5, 1),
        Signal("gas_outlet_temp", "TI", 2, "Flue gas outlet temperature", 600, 0.5, 1),
        Signal("steam_pressure", "PI", 1, "Steam drum pressure", 60, 0.05),
        Signal("steam_flow", "FI", 1, "Steam flow", 100, 0.2, 2, "t/h"),
        Signal("drum_level", "LI", 1, "Steam drum level", 100, 0.3),
    ),
}
_MOTOR = (
    Signal("motor_winding_temp", "TI", 21, "Motor winding temperature", 200, 0.2),
    Signal("motor_bearing_temp", "TI", 22, "Motor bearing temperature", 150, 0.1),
    Signal("motor_vibration", "VI", 21, "Motor bearing vibration", 25, 0.03),
)
MORE_SIGNALS = {  # of a monitored machine, beside the above
    Kind.PUMP: (
        Signal("de_vibration_1x", "VI", 11, f"{_DE} vibration 1x", 25, 0.02),
        Signal("de_vibration_2x", "VI", 12, f"{_DE} vibration 2x", 25, 0.02),
        Signal("nde_vibration_1x", "VI", 13, f"{_NDE} vibration 1x", 25, 0.02),
        Signal("nde_vibration_2x", "VI", 14, f"{_NDE} vibration 2x", 25, 0.02),
        Signal("de_axial_vibration", "VI", 15, f"{_DE} axial vibration", 25, 0.03),
        Signal("de_bearing_band", "VI", 16, f"{_DE} bearing band", 20, 0.03, 2, "g"),
        Signal("nde_bearing_band", "VI", 17, f"{_NDE} bearing band", 20, 0.03, 2, "g"),
        Signal("seal_pot_level", "LI", 11, "Seal pot level", 100, 0.2),
        Signal("seal_pot_pressure", "PI", 11, "Seal pot pressure", 16, 0.01, 3),
        Signal("seal_flush_temp", "TI", 11, "Seal flush temperature", 150, 0.1),
        Signal("suction_strainer_dp", "PDI", 11, "Suction strainer pressure drop", 4, 0.004, 3),
        *_MOTOR,
    ),
    Kind.COMPRESSOR: (
        Signal("de_vibration_1x", "VI", 11, f"{_DE} vibration 1x", 200, 0.3, 1, "µm"),
        Signal("de_vibration_2x", "VI", 12, f"{_DE} vibration 2x", 200, 0.3, 1, "µm"),
        Signal("nde_vibration_1x", "VI", 13, f"{_NDE} vibration 1x", 200, 0.3, 1, "µm"),
        Signal("nde_vibration_2x", "VI", 14, f"{_NDE} vibration 2x", 200, 0.3, 1, "µm"),
        Signal("de_shaft_position", "ZI", 11, f"{_DE} shaft position", 400, 1.0, 1),
        Signal("nde_shaft_position", "ZI", 12, f"{_NDE} shaft position", 400, 1.0, 1),
        Signal("recycle_valve_position", "ZI", 13, "Recycle valve position", 100, 0.1, 1, "%"),
        Signal("recycle_valve_outlet_temp", "TI", 11, "Recycle valve outlet", 250, 0.2),
        Signal("surge_margin", "UI", 11, "Surge margin", 200, 0.8, 1),
        *_MOTOR,
    ),
    Kind.RECIPROCATING: (
        Signal("valve_cover_temp_spread", "TI", 11, "Valve cover temperature spread", 100, 0.2),
        Signal("packing_vent_flow", "FI", 11, "Packing vent flow", 60, 0.05, 2, "Nm³/h"),
        Signal("packing_temp", "TI", 12, "Packing temperature", 150, 0.1),
    ),
    Kind.PLUNGER: (
        Signal("packing_leak_flow", "FI", 11, "Packing leak-off flow", 30, 0.02, 2, "L/min"),
        Signal("packing_temp", "TI", 11, "Packing temperature", 150, 0.1),
    ),
    Kind.BOILER: (
        Signal("feedwater_flow", "FI", 11, "Feedwater flow", 100, 0.2, 2, "t/h"),
        Signal(
            "water_steam_difference", "FI", 12, "Feedwater less steam, blowdown", 20, 0.1, 2, "t/h"
        ),
        Signal("tube_metal_temp", "TI", 11, "Tube metal temperature", 600, 0.4, 1),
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
    monitored: bool = False  # has MORE_SIGNALS
    tight: TightBearing | None = None  # shows only in the hours after a start

    @property
    def signals(self) -> tuple[Signal, ...]:
        return SIGNALS[self.kind] + (MORE_SIGNALS[self.kind] if self.monitored else ())

    @property
    def asset(self) -> str:
        return f"TEST-{self.code}"

    def device(self, signal: Signal) -> str:
        return f"{signal.letters}{self.number + signal.loop}"


_P, _K, _I = Kind.PUMP, Kind.COMPRESSOR, InstrumentFault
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


MONITORED_CODES = {  # letter of the code and number of the first machine of a kind, less 100
    Kind.PUMP: ("P-7", 7000),
    Kind.COMPRESSOR: ("K-8", 8000),
    Kind.RECIPROCATING: ("C-9", 9000),
    Kind.PLUNGER: ("G-9", 9300),
    Kind.BOILER: ("B-9", 9500),
}


def monitored_fleet(
    seed: int, faults: Mapping[Kind, Sequence[MachineFault]] = MONITORED_FAULTS
) -> tuple[Machine, ...]:
    """A machine with more sensors for each fault. The seed draws when the fault begins, how
    fast it grows and how large it gets, as in a blind fleet."""
    fleet = []
    for kind, kinds in faults.items():
        code, base = MONITORED_CODES[kind]
        for i, fault in enumerate(MONITORED_FAULTS[kind], start=1):
            if fault not in kinds:
                continue
            rng = np.random.default_rng([seed, stable_hash("monitored fleet", kind, fault)])
            start = float(rng.uniform(0.55, 0.7))
            defect = Defect(
                fault,
                start,
                start + float(rng.uniform(0.12, 0.25)),
                float(rng.uniform(0.7, 1.2)),
                float(rng.uniform(1.0, 2.5)),
            )
            fleet.append(Machine(f"{code}{i}", base + 100 * i, kind, defect, monitored=True))
    return tuple(fleet)


# ------------------------------------------------------------------ building blocks


def _lag(target: FloatArray, minutes: float) -> FloatArray:
    """First-order lag, settled at the first value."""
    keep = math.exp(-1 / minutes)
    return follow((1 - keep) * target, keep, float(target[0]) if len(target) else 0.0)


TRAITS = ("rated", "eff", "vib", "temp", "shaft", "axial", "seal", "refill", "recycle")


class MachineSimulator:
    """One machine over [start, end), a sample a minute."""

    def __init__(self, machine: Machine, start: datetime, end: datetime, seed: int) -> None:
        self.machine, self.start, self.end, self.seed = machine, start, end, seed
        self.t = minute_grid(start, end)
        # What makes this machine differ from its sisters stays the same in every period.
        # New traits go to the end of the list: the others keep their values.
        unit = np.random.default_rng([seed, stable_hash(machine.code, "unit")])
        self._unit = {name: float(unit.uniform(-1, 1)) for name in TRAITS}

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
        return {
            Kind.PUMP: self._pump,
            Kind.COMPRESSOR: self._compressor,
            Kind.RECIPROCATING: self._reciprocating,
            Kind.PLUNGER: self._plunger,
            Kind.BOILER: self._boiler,
        }[self.machine.kind]()

    def _misaligned(self) -> tuple[float, float]:
        """The shares of the vibration of this machine's misalignment at 1x and 2x. Their
        squares add up to 1, as the overall value is a sum of squares. On some machines most
        of it is at 1x, where it looks like imbalance."""
        twice = 0.7 + 0.25 * self._unit["shaft"]
        return math.sqrt(1 - twice**2), twice

    def _pump(self) -> dict[str, FloatArray]:
        q, on, u = self.load, self.load > 0, self._unit
        wear = self._severity(MachineFault.IMPELLER)
        rated_flow = 240 * (1 + 0.08 * u["rated"])
        # Ahead of the strainer: the strainer itself does not show it.
        restricted = self._severity(MachineFault.CAVITATION)
        blocked = self._severity(MachineFault.STRAINER)
        loss = 0.15 + 2.6 * restricted + 1.3 * blocked
        suction = 3.0 + self._slow("suction", 0.08, 12) - loss * q**2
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
        rotor = self._severity(MachineFault.IMBALANCE)
        away = np.abs(q - 1)
        hydraulic = 1 + 2.5 * away**2  # recirculation away from the best point
        base = 1.45 * (1 + 0.15 * u["vib"]) * hydraulic * (1 + self._slow("vib", 0.05, 6))
        rough = 1 + 0.25 * cavitation * self._rng("rough").standard_normal(len(self.t))
        de = base + 5.2 * bearing + 4.8 * shafts + 3.2 * cavitation * rough + 4.6 * rotor
        nde = 0.85 * base + 1.1 * bearing + 3.4 * shafts + 2.6 * cavitation * rough + 3.7 * rotor

        room = self.ambient + 3
        warm = 1 + 0.08 * u["temp"]
        friction = bearing**1.5  # heat follows the vibration, later
        de_heat = warm * (24 + 9 * q) + 32 * friction + 6 * shafts + 3 * rotor
        nde_heat = warm * (21 + 6 * q) + 5 * friction + 4 * shafts + 2 * rotor
        de_temp = room + np.where(on, de_heat, 0.0) + self._tight
        nde_temp = room + np.where(on, nde_heat, 0.0)
        roles = {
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
        if not self.machine.monitored:
            return roles
        once, twice = self._misaligned()
        rings = np.sqrt(bearing)  # the first pits ring; the shaking comes later
        flow_noise = (0.45 + 0.9 * away**2) * (1 + self._slow("band", 0.06, 5))
        bands = {
            "de_vibration_1x": 0.55 * base + 4.5 * rotor + 4.8 * once * shafts + 0.9 * bearing,
            "de_vibration_2x": 0.22 * base + 0.3 * rotor + 4.8 * twice * shafts + 0.5 * bearing,
            "nde_vibration_1x": 0.47 * base + 3.6 * rotor + 3.4 * once * shafts + 0.2 * bearing,
            "nde_vibration_2x": 0.19 * base + 0.2 * rotor + 3.4 * twice * shafts + 0.1 * bearing,
            "de_axial_vibration": 0.5 * base
            + (2.4 + u["axial"]) * shafts
            + 0.3 * rotor
            + 0.4 * bearing,
            "de_bearing_band": flow_noise + 3.5 * rings + 1.6 * cavitation * rough,
            "nde_bearing_band": 0.9 * flow_noise + 0.3 * rings + 1.3 * cavitation * rough,
        }
        roles |= {role: np.where(on, value, 0.02) for role, value in bands.items()}
        roles["suction_strainer_dp"] = (0.05 + 1.3 * blocked) * q**2
        return roles | self._seal_pot(room, on) | self._motor(current / 185, room, on)

    def _seal_pot(self, room: FloatArray, on: BoolArray) -> dict[str, FloatArray]:
        """A dual seal with its pot (API 682). On some pumps the pot has no pressure, so what
        leaks in raises its level, or its pressure if it evaporates; on others the pot has more
        pressure than the pump, and the barrier fluid leaks out of it."""
        leak, trait = self._severity(MachineFault.SEAL), self._unit["seal"]
        liquid, vapour, outward = trait < -0.33, abs(trait) <= 0.33, trait > 0.33
        days = self.t / DAY + 12 * self._unit["refill"]
        level = 74 - 8 * (days % 24) / 24 + self._slow("pot", 0.5, 8)  # refilled every 24 days
        level = level + (22 * liquid - 24 * outward) * leak
        pressure = (6.0 if outward else 0.3) + self._slow("pot pressure", 0.02, 9)
        pressure = pressure + (1.6 * vapour + 0.1 * liquid - 0.3 * outward) * leak
        flush = room + np.where(on, 24 + 7 * leak, 4.0)
        return {
            "seal_pot_level": np.clip(level, 0, 100),
            "seal_pot_pressure": np.clip(pressure, 0, None),
            "seal_flush_temp": _lag(flush, 20),
        }

    def _motor(self, load: FloatArray, room: FloatArray, on: BoolArray) -> dict[str, FloatArray]:
        """The drive motor: its winding heats with the square of the current, and worse when
        the cooling is blocked."""
        uncooled = self._severity(MachineFault.MOTOR_WINDING)
        bearing = self._severity(MachineFault.MOTOR_BEARING)
        heat = np.where(on, 58 * load**2 * (1 + 0.75 * uncooled), 0.0)
        warm = np.where(on, 17 + 0.15 * heat + 30 * bearing**1.5, 0.0)
        rough = 1.3 * (1 + 0.15 * self._unit["vib"]) * (1 + self._slow("motor", 0.05, 6))
        return {
            "motor_winding_temp": room + _lag(heat, 40),
            "motor_bearing_temp": room + _lag(warm, 45),
            "motor_vibration": np.where(on, rough + 5.0 * bearing, 0.05),
        }

    def _compressor(self) -> dict[str, FloatArray]:
        on, u = self.load > 0, self._unit
        fouling = self._severity(MachineFault.FOULING)
        # What leaks through the anti-surge valve goes round on top of the net flow.
        leak = self._severity(MachineFault.RECYCLE_VALVE)
        q = self.load + np.where(on, 0.08 * leak, 0.0)
        suction = 5.0 + self._slow("suction", 0.06, 10)
        suction_temp = 32 + 0.35 * (self.ambient - 15) + self._slow("gas", 0.5, 8)
        returned = 70 + 25 * u["recycle"]  # °C: taken before or after the cooler
        round_trip = np.divide(0.08 * leak, q, out=np.zeros_like(q), where=on)
        suction_temp = suction_temp + round_trip * (returned - suction_temp)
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
        shafts = self._severity(MachineFault.MISALIGNMENT)
        worn = self._severity(MachineFault.JOURNAL)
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
            "de_bearing_temp": journal(27, 9 * rotor + 8 * shafts + 26 * worn + self._tight),
            "nde_bearing_temp": journal(24, 4 * rotor + 4 * shafts),
            "thrust_pad_temp": journal(22, 16 * push + 30 * thrust),
            "axial_displacement": np.where(on, axial, 200.0),
            "lube_oil_supply_temp": oil,
            "lube_oil_pressure": np.where(on, 2.1 - 0.012 * (oil - 45), 1.9),
        }
        # The flow at the inlet against the surge line, which fouling moves towards it.
        margin = 100 * (q * (1 - 0.12 * fouling) / (SURGE_LINE * (1 + 0.05 * fouling)) - 1)
        for role, share, grows, bends, loosens in (
            ("de_vibration_x", 1.0, 112.0, 80.0, 24.0),
            ("de_vibration_y", 0.92, 98.0, 71.0, 21.0),
            ("nde_vibration_x", 0.85, 45.0, 34.0, 3.0),
            ("nde_vibration_y", 0.80, 40.0, 30.0, 3.0),
        ):
            shaken = share * base + grows * rotor + 12 * thrust
            shaken = shaken + bends * shafts + loosens * worn**2
            roles[role] = np.where(on, shaken, 2.0)
        if not self.machine.monitored:
            return roles
        once, twice = self._misaligned()
        bands = {
            "de_vibration_1x": 0.60 * base + 112 * rotor + 80 * once * shafts + 20 * worn**2,
            "de_vibration_2x": 0.12 * base + 3.5 * rotor + 80 * twice * shafts + 5 * worn**2,
            "nde_vibration_1x": 0.51 * base + 45 * rotor + 34 * once * shafts,
            "nde_vibration_2x": 0.10 * base + 1.5 * rotor + 34 * twice * shafts,
        }
        roles |= {role: np.where(on, value, 1.0) for role, value in bands.items()}
        for role, sinks in (("de_shaft_position", 85.0), ("nde_shaft_position", 0.0)):
            # Warmer, thinner oil carries the shaft lower; stopped, it lies in the bearing.
            running = 70 + 0.8 * (oil - 45) + 5 * (1 - q) + self._slow(role, 1.5, 12)
            roles[role] = np.where(on, running, 130.0) + sinks * worn
        opening = np.where(on, 100 * np.clip(1 - self.load / CONTROL_LINE, 0, 1), 100.0)
        passing = 1 - np.exp(-7 * leak - opening / 4)
        roles["recycle_valve_position"] = opening
        roles["recycle_valve_outlet_temp"] = _lag(
            np.where(on, room + (returned - room) * passing, room), 20
        )
        roles["surge_margin"] = np.where(on, margin, 0.0)
        return roles | self._motor(current / 430, room, on)

    def _reciprocating(self) -> dict[str, FloatArray]:
        q, on, u = self.load, self.load > 0, self._unit
        valve = self._severity(MachineFault.COMPRESSOR_VALVE)
        rings = self._severity(MachineFault.PISTON_RINGS)
        packing = self._severity(MachineFault.ROD_PACKING)
        room = self.ambient + 5
        suction = 4.0 + self._slow("suction", 0.05, 10)
        ratio = 3.3 + self._slow("ratio", 0.02, 8)
        feed = 303 + 0.3 * (self.ambient - 15) + self._slow("gas", 0.5, 8)  # K
        # Gas that leaks back is compressed again, already hot: more temperature, less flow.
        back = 0.13 * (valve + rings)
        heating = ratio ** (0.27 / 1.27)
        inlet = feed / (1 - back * (heating - 1))
        hot = inlet * heating - 273.15
        mass = 19 * (1 + 0.05 * u["rated"]) * q * (1 - back) * feed / inlet
        active = 210 * (0.2 + 0.8 * q) * (1 - 0.4 * back)
        knock = 2.6 * (1 + 0.15 * u["vib"]) * (1 + self._slow("vib", 0.05, 6))
        vent = 1.3 * (1 + self._slow("vent", 0.08, 10)) + 16 * packing
        case = room + 22 + 0.18 * (hot - 110) + 24 * packing
        return {
            "motor_current": np.where(on, np.hypot(active, 60), 0.0),
            "suction_pressure": suction,
            "discharge_pressure": np.where(on, (suction + 1.013) * ratio - 1.013, suction),
            "suction_mass_flow": np.where(on, mass, 0.0),
            "discharge_temp": _lag(np.where(on, hot, room), 15),
            "crosshead_vibration": np.where(on, knock + 0.5 * valve, 0.05),
            "rod_drop": 220 + self._slow("rod", 3, 20),
            "main_bearing_temp": room + _lag(np.where(on, 24 + 9 * q, 0.0), 45),
            "valve_cover_temp_spread": _lag(
                np.where(on, 4 + self._slow("covers", 0.7, 6) + 32 * valve, 0.5), 10
            ),
            "packing_vent_flow": np.where(on, vent, 0.1),
            "packing_temp": _lag(np.where(on, case, room), 20),
        }

    def _plunger(self) -> dict[str, FloatArray]:
        q, on, u = self.load, self.load > 0, self._unit
        valves = self._severity(MachineFault.PUMP_VALVES)
        packing = self._severity(MachineFault.PLUNGER_PACKING)
        room = self.ambient + 5
        flow = 42 * (1 + 0.05 * u["rated"]) * q * (0.97 - 0.14 * valves - 0.012 * packing)
        pressure = 96 + 44 * (flow / 42) ** 2 + self._slow("system", 0.6, 8)
        shaken = 2.2 * (1 + 0.15 * u["vib"]) * (1 + self._slow("vib", 0.05, 6)) + 0.8 * valves
        box = room + 20 + 10 * q + 20 * packing
        return {
            "motor_current": np.where(on, np.hypot(1.35 * q * pressure, 60), 0.0),
            "suction_pressure": 6.0 + self._slow("suction", 0.08, 12) - 0.3 * q**2,
            "discharge_pressure": np.where(on, pressure, 20.0),
            "flow": np.where(on, flow, 0.0),
            "crankcase_temp": room + _lag(np.where(on, 22 + 12 * q, 0.0), 60),
            "frame_vibration": np.where(on, shaken, 0.05),
            "packing_leak_flow": np.where(
                on, 0.5 * (1 + self._slow("leak", 0.1, 8)) + 7 * packing, 0.05
            ),
            "packing_temp": _lag(np.where(on, box, room), 20),
        }

    def _boiler(self) -> dict[str, FloatArray]:
        q, on = self.load, self.load > 0
        fouling = self._severity(MachineFault.TUBE_FOULING)
        scale = self._severity(MachineFault.WATER_SIDE)
        leak = self._severity(MachineFault.TUBE_LEAK)
        pressure = 41 + self._slow("drum", 0.15, 6)
        boiling = 252 + 1.1 * (pressure - 41)
        gas = 780 + 90 * (q - 0.9) + self._slow("gas", 4, 8)
        # Heat transfer units: fewer at high load and behind deposits. Scale hardly slows the
        # heat down, but it keeps the metal far above the boiling water.
        units = 1.9 * np.maximum(q, 0.1) ** -0.35 / (1 + 0.30 * fouling + 0.06 * scale)
        outlet = boiling + (gas - boiling) * np.exp(-units)
        duty = q * (gas - outlet) / 450  # 1 at rating
        steam = 62 * duty
        swing = self._slow("level", 1.0, 1)
        excess = 0.25 * swing + 3.0 * leak
        metal = boiling + 14 * duty * (1 + 5.5 * scale)
        cold = self.ambient + 20
        return {
            "gas_inlet_temp": _lag(np.where(on, gas, cold), 60),
            "gas_outlet_temp": _lag(np.where(on, outlet - 14 * leak, cold), 60),
            "steam_pressure": np.where(on, pressure, 30.0),
            "steam_flow": np.where(on, steam, 0.0),
            "drum_level": 50 + 1.5 * swing,
            "feedwater_flow": np.where(on, 1.01 * steam + 0.6 + excess, 0.0),
            # The blowdown is known to about a tenth of its flow; the meters read 2 t/h apart.
            "water_steam_difference": np.where(on, 2.0 + excess, 2.0),
            "tube_metal_temp": _lag(np.where(on, metal, 230.0), 30),
        }

    # -------------------------------------------------------------- instruments

    def frame(self) -> pd.DataFrame:
        """What the gateway sends: ts, tag, value and quality, tag by tag."""
        true = self.values()
        times = pd.to_datetime(self.t, unit="s", utc=True)
        frames = []
        for signal in self.machine.signals:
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
    ) -> tuple[FloatArray, BoolArray]:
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
            signal = next(s for s in machine.signals if s.role == f.role)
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
