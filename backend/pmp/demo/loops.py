"""Simulated control loops with valve faults, one sample a second.

SYNTHETIC DATA. The behaviour follows published models, so that valve and loop analysis has
something realistic to work on; it does not prove detection on real valves (AC-04).

    process      first order plus dead time, with slow random disturbances and sensor noise
    controller   PI, tuned with the SIMC rules (Skogestad, J. Process Control 13, 2003)
    stiction     the two-parameter model of He, Wang, Pottmann and Qin (Ind. Eng. Chem.
                 Res. 46, 2007): the stem moves only when the demand has changed by more
                 than the static band, and then slips past the kinetic band

Everything is calculated in percent of range and scaled to engineering units at the end.
The same seed and start give the same data.
"""

from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

ITEMS = ("PV", "SP", "OP", "MODE", "VP")
AUTO, MANUAL = 1.0, 2.0
SP_EVERY_S = 6 * 3600  # an operator moves the set point about this often
WARM_UP_S = 3600


class LoopFault(StrEnum):
    NONE = "none"
    MANUAL = "manual"  # not a fault: the operator takes the loop over for a while
    STICTION = "stiction"
    TUNING = "tuning"
    DISTURBANCE = "disturbance"
    TRAVEL = "travel"
    RESTRICTION = "restriction"


DESCRIPTION = {
    LoopFault.STICTION: "Valve stiction: limit cycle caused by a sticking stem",
    LoopFault.TUNING: "Controller tuned too tightly: loop oscillates, valve is healthy",
    LoopFault.DISTURBANCE: "External periodic disturbance: loop oscillates, valve is healthy",
    LoopFault.TRAVEL: "Growing deviation between demand and valve travel (positioner or actuator)",
    LoopFault.RESTRICTION: "Growing flow restriction: the valve opens further for the same flow",
}


@dataclass(frozen=True)
class Loop:
    device: str
    line: str  # Flow, Pressure, Temperature or Level
    description: str
    unit: str
    lo: float
    hi: float
    set_point: float  # percent of range
    tau_s: float  # process time constant
    dead_s: int  # dead time
    fault: LoopFault = LoopFault.NONE
    size: float = 0.0  # severity at the end, in the fault's own terms (see _Fault)


LOOPS = (
    Loop("FIC1001", "Flow", "Feed flow", "t/h", 0, 100, 60, 6, 2),
    Loop("FIC1002", "Flow", "Reflux flow", "m³/h", 0, 80, 55, 6, 2, LoopFault.STICTION, 5.0),
    Loop(
        "PIC1003", "Pressure", "Column pressure", "barg", 0, 25, 62, 25, 3, LoopFault.STICTION, 2.5
    ),
    Loop("FIC1004", "Flow", "Quench flow", "m³/h", 0, 50, 50, 6, 2, LoopFault.TUNING, 3.4),
    Loop(
        "TIC1005",
        "Temperature",
        "Reactor inlet temperature",
        "°C",
        0,
        200,
        55,
        90,
        10,
        LoopFault.DISTURBANCE,
        6.0,
    ),
    Loop("LIC1006", "Level", "Drum level", "%", 0, 100, 50, 60, 5),
    Loop("FIC1007", "Flow", "Steam flow", "t/h", 0, 40, 65, 6, 2, LoopFault.TRAVEL, 12.0),
    Loop(
        "PIC1008",
        "Pressure",
        "Header pressure",
        "barg",
        0,
        16,
        60,
        25,
        3,
        LoopFault.RESTRICTION,
        0.45,
    ),
    Loop("FIC1009", "Flow", "Wash oil flow", "m³/h", 0, 30, 45, 6, 2, LoopFault.MANUAL),
)


class LoopSimulator:
    """One loop, advanced a second at a time. The fault grows from `fault_from` to its full
    size at `fault_full`; the kinds that do not grow start at once."""

    def __init__(
        self, loop: Loop, start: datetime, fault_from: datetime, fault_full: datetime, seed: int
    ) -> None:
        self.loop = loop
        self.now = start - timedelta(seconds=WARM_UP_S)
        self.fault_from, self.fault_full = fault_from, fault_full
        self._random = random.Random(f"{seed}|{loop.device}|{start.isoformat()}")
        self.gain = loop.set_point / 50.0  # the valve is half open at the set point
        closed_loop_s = max(loop.dead_s, loop.tau_s / 3)
        self.kc = loop.tau_s / (self.gain * (closed_loop_s + loop.dead_s))
        self.ti = min(loop.tau_s, 4 * (closed_loop_s + loop.dead_s))
        self.sp = loop.set_point
        self.op = self.travel = self.process = 50.0
        self.process = self.gain * self.travel
        self.mode = AUTO
        self._error = 0.0
        self._last_op = self.op
        self._stuck = 0.0  # He et al.: the demand change the stem has not followed yet
        self._drift = 0.0
        self._pipe = deque([self.travel] * loop.dead_s, maxlen=loop.dead_s)
        for _ in range(WARM_UP_S):
            self.step()

    def step(self) -> dict[str, float]:
        """Advance one second and return the items in engineering units."""
        self.now += timedelta(seconds=1)
        loop, noise = self.loop, self._random.gauss
        severity = self._severity()
        active = severity > 0
        if self._random.random() < 1 / SP_EVERY_S:
            self.sp = loop.set_point + self._random.uniform(-5, 5)
        manual = active and loop.fault is LoopFault.MANUAL and self.now.hour % 4 == 0
        self.mode = MANUAL if manual else AUTO

        # process, seeing the valve after the dead time
        delayed = self._pipe[0]
        gain = self.gain
        if active and loop.fault is LoopFault.RESTRICTION:
            gain *= 1 - severity
        self.process += (gain * delayed - self.process) / loop.tau_s
        self._drift += -self._drift / 900 + noise(0, 0.03)
        extra = 0.0
        if active and loop.fault is LoopFault.DISTURBANCE:
            period = 12 * (loop.tau_s / 3 + loop.dead_s)
            extra = severity * math.sin(2 * math.pi * self.now.timestamp() / period)
        measured = min(100.0, max(0.0, self.process + self._drift + extra + noise(0, 0.12)))

        # controller
        error = self.sp - measured
        if self.mode == AUTO:
            kc = self.kc * (severity if active and loop.fault is LoopFault.TUNING else 1.0)
            self.op += kc * (error - self._error + error / self.ti)
            self.op = min(100.0, max(0.0, self.op))
        self._error = error

        self._move_valve(severity if active else 0.0)
        self._pipe.append(self.travel)
        span = loop.hi - loop.lo
        shown = self.travel + noise(0, 0.05)
        return {
            "PV": round(loop.lo + span * measured / 100, 3),
            "SP": round(loop.lo + span * self.sp / 100, 3),
            "OP": round(self.op, 2),
            "MODE": self.mode,
            "VP": round(min(100.0, max(0.0, shown)), 2),
        }

    def _severity(self) -> float:
        loop = self.loop
        if loop.fault is LoopFault.NONE or self.now < self.fault_from:
            return 0.0
        if loop.fault in (LoopFault.TRAVEL, LoopFault.RESTRICTION):
            grown = (self.now - self.fault_from) / (self.fault_full - self.fault_from)
            return loop.size * min(1.0, max(grown, 1e-6))
        return loop.size or 1.0

    def _move_valve(self, severity: float) -> None:
        if self.loop.fault is LoopFault.STICTION and severity:
            static, kinetic = severity, 0.3 * severity
            self._stuck += self.op - self._last_op
            if abs(self._stuck) > static:
                slip = math.copysign(kinetic, self._stuck)
                self.travel += self._stuck - slip
                self._stuck = slip
        elif self.loop.fault is LoopFault.TRAVEL and severity:
            self.travel = self.op - severity
        else:
            self.travel = self.op
        self.travel = min(100.0, max(0.0, self.travel))
        self._last_op = self.op
