"""What the plant's other applications would report about the simulated valves.

SYNTHETIC DATA, in the Kafka messages of those applications (docs/gateway-icd.md §6): a loop
performance result an hour, each for the last 12 hours, and the changes in the NE 107 condition
of the loop's transmitter and of the valve's positioner. The verdicts follow from the faults the
simulator puts into the valve; they are not the output of a control performance application.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import groupby
from typing import Any

import numpy as np

from pmp.demo.model import FloatArray, stable_hash
from pmp.demo.valves import HOUR, LoopProblem, Valve, ValveFault, ValveSimulator
from pmp.loops import InstrumentKey, Links, LoopKey

type Message = dict[str, Any]
type Timed = tuple[float, Message]
type Span = tuple[Fault, float, float | None]  # from, to (None: still active)

SITE = "TEST"
WINDOW_H = 12
RESULTS = "traverse.cpa.clpm.gate.results.v1"
CHANGES = "domain.instrument"
_DEVICES = uuid.UUID("6b1f3c0e-5d0b-4a52-9a43-0f6c6c3f7a10")


@dataclass(frozen=True)
class Fault:
    category: str  # NE 107
    message: str
    cause: str
    remedy: str


# The positioner reports a fault once it has grown to this size.
_POSITIONER = {
    ValveFault.STICTION: (
        0.35,
        Fault(
            "M",
            "Valve friction above limit",
            "Tight packing or deposits on the stem",
            "Check the packing and stroke the valve at the next opportunity",
        ),
    ),
    ValveFault.POSITIONER: (
        0.40,
        Fault(
            "S",
            "Travel deviation above limit",
            "Positioner calibration has shifted",
            "Recalibrate the positioner",
        ),
    ),
    ValveFault.ACTUATOR: (
        0.40,
        Fault(
            "M",
            "Actuator pressure drops while holding",
            "Air leak at the actuator or its tubing",
            "Look for leaks at the diaphragm and the fittings",
        ),
    ),
}
_DRIFT = Fault("S", "Zero drift", "Sensor drift", "Calibrate at the next stop")
# Transmitters have troubles of their own, from and to as fractions of the period (to: None is
# still active).
_TRANSMITTER: dict[int, tuple[Fault, float, float | None]] = {
    1: (_DRIFT, 0.30, 0.42),
    2: (Fault("C", "Local calibration", "Instrument under calibration", ""), 0.62, 0.624),
    3: (
        Fault("F", "Signal out of range", "Broken signal wire", "Check the wiring"),
        0.47,
        0.48,
    ),
    4: (_DRIFT, 0.97, None),
}
_SEVERITY = {"F": 5, "M": 4, "C": 3, "S": 2}
_HEALTH = {"F": "FAILURE", "S": "OUT_OF_SPEC", "M": "MAINTENANCE_REQUIRED", "C": "CHECK_FUNCTION"}


def device_id(tag: str) -> str:
    return str(uuid.uuid5(_DEVICES, tag))


def transmitter(valve: Valve) -> str:
    return f"{valve.letter}T{valve.number}"


def positioner(valve: Valve) -> str:
    return f"{valve.letter}V{valve.number}"


def valve_links(valve: Valve) -> Links:
    """The valve's loop, its transmitter and its positioner."""
    devices = (device_id(tag) for tag in (transmitter(valve), positioner(valve)))
    return Links(
        frozenset({LoopKey(SITE, valve.device)}),
        frozenset(InstrumentKey(SITE, device) for device in devices),
    )


def loop_messages(
    fleet: Sequence[Valve], start: datetime, end: datetime, seed: int
) -> Iterator[Message]:
    """Each message with its topic, in the order in which a broker would deliver them."""
    found: list[Timed] = []
    for index, valve in enumerate(fleet):
        simulator = ValveSimulator(valve, start, end, seed)
        found += _results(valve, simulator, seed)
        found += _instruments(valve, index, simulator)
    for _, message in sorted(found, key=lambda m: m[0]):
        yield message


# ------------------------------------------------------------------ loop results


def _results(valve: Valve, sim: ValveSimulator, seed: int) -> Iterator[Timed]:
    if len(sim.hours) < WINDOW_H:
        return
    rng = np.random.default_rng([seed, stable_hash(valve.device, "loop results")])

    def window(hourly: FloatArray) -> FloatArray:
        """The mean of the 12 hours that end with each hour."""
        return np.convolve(hourly, np.ones(WINDOW_H) / WINDOW_H, mode="valid")

    sticking = window(sim.wear_of(ValveFault.STICTION))
    tuning = window(sim.has(LoopProblem.TUNING).astype(float))
    disturbed = window(sim.has(LoopProblem.DISTURBANCE).astype(float))
    manual = window(sim.manual().astype(float))
    for i, end in enumerate(sim.hours[WINDOW_H - 1 :] + HOUR):
        cycling = float(tuning[i] + disturbed[i])
        yield (
            float(end),
            {
                "topic": RESULTS,
                "key": valve.device,
                "value": _result(
                    valve, float(end), float(sticking[i]), cycling, float(manual[i]), rng
                ),
            },
        )


def _result(
    valve: Valve,
    end: float,
    sticking: float,
    cycling: float,
    manual: float,
    rng: np.random.Generator,
) -> Message:
    judged = manual < 0.5
    valve_score = min(0.89, 0.55 + 0.45 * sticking) if judged and sticking > 0.05 else 0.0
    cycle_score = 0.93 if judged and cycling > 0.3 else 0.0
    score = max(valve_score, cycle_score)
    if not judged:
        diagnosis = "EXCLUDED_MODE"
    elif not score:
        diagnosis = "NO_CALL"
    else:
        band = "CONFIRMED" if score >= 0.9 else "SUSPECTED" if score >= 0.75 else "CLASSIFIED"
        cause = "OSCILLATION" if cycle_score > valve_score else "FINAL_ELEMENT_NONLINEARITY"
        diagnosis = f"{band}_{cause}"

    def about(value: float, digits: int = 3) -> float:
        return round(float(value * rng.normal(1, 0.05)), digits)

    regularity = about(0.15 + 0.6 * min(1, 3 * sticking) + 0.7 * cycling)
    reversals = about(30 + 90 * min(1, 3 * sticking) + 120 * cycling, 1)
    figures: dict[str, float | None] = {
        "rmse": about(0.25 + 1.6 * sticking + 1.4 * cycling),
        "op_travel": about(WINDOW_H * (22 + 260 * sticking + 300 * cycling), 1),
        "reversals_per_hour": reversals,
        "acf_regularity": min(0.99, regularity),
        "validated_period_s": round(7200 / reversals, 1),
        "saturation_pct": 0.0,
        "oce": round((1 - manual) * max(0.4, 0.97 - 0.5 * sticking - 0.4 * cycling), 3),
        "triangularity": round(float(rng.normal(0.36 if cycling > 0.3 else 0.5, 0.01)), 3),
    }
    return {
        "schemaVersion": 1,
        "eventType": "CPLM_GATE_RESULT",
        "calculationVersion": "simulated",
        "loop_id": valve.device,
        "window_kind": "12h",
        "windowStartMs": int((end - WINDOW_H * HOUR) * 1000),
        "windowEndMs": int(end * 1000),
        "purpose": "LIVE",
        "diagnosis": diagnosis,
        "severity": "HIGH" if score >= 0.75 else "MEDIUM" if score else "LOW",
        "confidence": round(score, 3),
        "recommendation": _ADVICE.get(diagnosis.split("_", 1)[-1], ""),
        "observability_flags": ["NO_VP"],
        "hypotheses": {
            "STICTION": {
                "score": round(valve_score, 3),
                "state": "QUALIFIED" if valve_score else "NO_EVIDENCE",
            },
            "OSCILLATION_TUNING": {
                "score": cycle_score,
                "state": "QUALIFIED" if cycle_score else "NO_EVIDENCE",
            },
        }
        if judged
        else {},
        "auto_pct": round(1 - manual, 3),
        "manual_pct": round(manual, 3),
        "completeness": 1.0,
        "bad_quality_pct": 0.0,
        "gate3_status": "WARN" if score else "PASS",
        "gate4_status": "STRONG" if sticking > 0.4 or cycling > 0.3 else "PASS",
        **(figures if judged else dict.fromkeys(figures)),
    }


_ADVICE = {
    "FINAL_ELEMENT_NONLINEARITY": "Test the valve for sticking: small steps in manual",
    "OSCILLATION": "Compare the loop's period with its neighbours', then check the tuning",
}


# ------------------------------------------------------------------ instruments


def _instruments(valve: Valve, index: int, sim: ValveSimulator) -> Iterator[Timed]:
    spans: list[Span] = []
    if index % 5 in _TRANSMITTER:
        fault, a, b = _TRANSMITTER[index % 5]
        spans.append((fault, sim.at(a), None if b is None else sim.at(b)))
    yield from _changes(transmitter(valve), sim, spans)

    spans = []
    if valve.wear is not None and valve.wear.kind in _POSITIONER:
        size, fault = _POSITIONER[valve.wear.kind]
        reported = sim.wear_of(valve.wear.kind) >= size
        for on, run in groupby(zip(reported, sim.hours, strict=True), key=lambda x: bool(x[0])):
            hours = [float(h) for _, h in run]
            if on:
                stop = hours[-1] + HOUR
                spans.append((fault, hours[0], stop if stop < sim.end.timestamp() else None))
    yield from _changes(positioner(valve), sim, spans)


def _changes(tag: str, sim: ValveSimulator, spans: Sequence[Span]) -> Iterator[Timed]:
    """The instrument is good at the start; each condition begins and, mostly, ends."""
    yield _health(tag, sim.start.timestamp(), None, "GOOD")
    for fault, start, end in spans:
        category = fault.category
        episode = {
            "episode_id": str(uuid.uuid5(_DEVICES, f"{tag} {int(start)}")),
            "device_id": device_id(tag),
            "source_system": "Simulated diagnostics",
            "plant_id": None,
            "area_id": None,
            "unit_id": None,
            "tag_name": tag,
        }
        opened = {
            **episode,
            "ne107_category": category,
            "fault_code": "50" if category == "F" else "40",
            "severity": _SEVERITY[category],
            "started_at": _iso(start),
            "fault_message": fault.message,
            "fault_cause": fault.cause,
            "fault_remedy": fault.remedy,
        }
        yield _message("episode.opened", "EPISODE_OPENED", start, opened)
        yield _health(tag, start, "GOOD", _HEALTH[category])
        if end is not None:
            closed = {
                **episode,
                "ended_at": _iso(end),
                "close_reason": "RETURNED_OK",
                "duration_seconds": int(end - start),
            }
            yield _message("episode.closed", "EPISODE_CLOSED", end, closed)
            yield _health(tag, end, _HEALTH[category], "GOOD")


def _health(tag: str, when: float, before: str | None, after: str) -> Timed:
    data = {
        "device_id": device_id(tag),
        "tag_name": tag,
        "source_system": "Simulated diagnostics",
        "previous_health": before,
        "new_health": after,
        "last_diagnostic_ts": _iso(when),
    }
    return _message("device.health.changed", "DEVICE_HEALTH_CHANGED", when, data)


def _message(topic: str, kind: str, when: float, data: Message) -> Timed:
    value = {"eventType": kind, "timestamp": _iso(when), "data": data}
    return when, {"topic": f"{CHANGES}.{topic}", "key": data["device_id"], "value": value}


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds")
