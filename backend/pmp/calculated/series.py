"""Calculating over a run of times: what the inputs held, how good it was, and the result.

Inputs are read as scoring reads sensors: at each time the latest sample, judged by the
data-quality rules. The result takes the worst quality of its inputs:

    an input                            the result
    passes the rules                    Good
    is uncertain                        Uncertain
    is bad, out of range, flatlined,
    a spike or set aside by hand        Bad: kept to be looked at, used by nothing
    is stale or has no sample           no value

There is no value either while the machine does not run or where the figures cannot be right.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import numpy as np
import numpy.typing as npt
from sqlalchemy.orm import Session

from pmp.calculated.domain import Array, Formula, Value, calculate, runs
from pmp.dataquality import (
    RULE_ORDER,
    Reference,
    Rule,
    SensorReading,
    SeriesAssessment,
    assess_series,
    cycle_grid,
)
from pmp.ingestion import Quality, SampleRow
from pmp.registry import TagView

type Grades = npt.NDArray[np.int8]
type Times = npt.NDArray[np.int64]

NO_VALUE = 3  # as a grade: worse than Bad
_STALE_INTERVALS = 3  # a bad sample is held no longer than a good one
_RANGE_FLOOR = 0.01  # of the instrument range, as for a trained model (UCS §6.2)
_NS = 1_000_000_000
# An input whose normal range is not learnt yet: spikes are judged on its instrument range, and
# a steady signal is not taken for a flatlined one, as a pressure at constant load would be.
NOT_LEARNT = Reference(range=None, std=0.0)


@dataclass(frozen=True)
class Calculation:
    """A formula with its constants and the tags it is fed from."""

    formula: Formula
    constants: Mapping[str, Value]
    inputs: Mapping[str, TagView]
    interval_s: int
    references: Mapping[int, Reference] = field(default_factory=dict)  # by input tag

    @property
    def tag_ids(self) -> list[int]:
        return sorted({t.id for t in self.inputs.values()})


@dataclass(frozen=True)
class Held:
    """One input at each time."""

    values: Array
    rules: Grades  # index into RULE_ORDER
    usable: npt.NDArray[np.bool_]
    held_ns: Times


@dataclass(frozen=True)
class Outcome:
    times: Times
    values: Array  # NaN: no value
    quality: Grades
    without_input: int
    stopped: int
    impossible: int

    def rows(self, tag_id: int) -> list[SampleRow]:
        return [
            SampleRow(tag_id, moment(int(t)), float(v), Quality(int(q)), None)
            for t, v, q in zip(self.times, self.values, self.quality, strict=True)
            if np.isfinite(v)
        ]


def moment(ns: int) -> datetime:
    return datetime.fromtimestamp(ns // _NS, tz=UTC)


def _grades(held: Held, times: Times, interval_s: int, only_gate: bool) -> Grades:
    """The quality a result takes from one input. A signal that only says whether the machine
    runs may be as steady as it likes."""
    code = {rule: i for i, rule in enumerate(RULE_ORDER)}
    good = np.isin(held.rules, [code[Rule.NONE], code[Rule.OVERRIDE]])
    if only_gate:
        good |= np.isin(held.rules, [code[Rule.FLATLINE], code[Rule.SPIKE]])
    grade = np.where(good, Quality.GOOD, np.where(held.usable, Quality.UNCERTAIN, Quality.BAD))
    stale = times - held.held_ns > _STALE_INTERVALS * interval_s * _NS
    missing = (held.rules == code[Rule.STALE]) | stale | ~np.isfinite(held.values)
    return np.where(missing, NO_VALUE, grade).astype(np.int8)


def combine(c: Calculation, held: Mapping[int, Held], times: Times) -> Outcome:
    """The results at `times` from what each input tag held then."""
    gate = c.formula.runs_on
    worst = np.zeros(len(times), dtype=np.int8)
    for key, tag in c.inputs.items():
        grade = _grades(held[tag.id], times, tag.interval_s, key == gate == "running")
        worst = np.maximum(worst, grade)
    given = {key: held[tag.id].values for key, tag in c.inputs.items()}
    units = {key: tag.unit for key, tag in c.inputs.items()}
    values = calculate(c.formula, units, c.constants, given)
    missing = worst == NO_VALUE
    stopped = ~missing & ~runs(c.formula, c.constants, given)
    values = np.where(missing, np.nan, values)
    return Outcome(
        times,
        values,
        worst,
        without_input=int(missing.sum()),
        stopped=int(stopped.sum()),
        impossible=int((~missing & ~stopped & ~np.isfinite(values)).sum()),
    )


def grid(start: datetime, end: datetime, interval_s: int) -> Times:
    """The times of the results in [start, end)."""
    return cycle_grid(start, end, interval_s)


def over(session: Session, c: Calculation, times: Times) -> Outcome:
    """The results at `times`, the inputs read from what is stored."""
    if not len(times):
        return Outcome(times, np.empty(0), np.empty(0, dtype=np.int8), 0, 0, 0)
    return combine(c, _held(session, c, times), times)


def _held(
    session: Session,
    c: Calculation,
    times: Times,
    running: npt.NDArray[np.bool_] | None = None,
) -> dict[int, Held]:
    found = assess_series(
        session,
        c.tag_ids,
        times,
        references=c.references,
        reference_cycles=running,
        range_floor=_RANGE_FLOOR,
    )
    return {t: Held(a.values, a.rules, a.usable, a.held_ns) for t, a in found.items()}


@dataclass(frozen=True)
class Learnt:
    """What is normal for the inputs, and how long the machine ran with all of them there."""

    references: Mapping[int, Reference]  # by input tag
    running: timedelta


def learn_references(
    session: Session, c: Calculation, start: datetime, end: datetime, *, least: timedelta
) -> Learnt:
    """The range and spread of each input while the machine ran in [start, end), as training
    takes them for the sensors of a model: a period with standstill in it would make steady
    running look flatlined. Inputs without samples there are left out. Nothing is learnt from
    less than `least` of running."""
    times = grid(start, end, c.interval_s)
    step = timedelta(seconds=c.interval_s)
    if not len(times):
        return Learnt({}, timedelta())
    gate = c.inputs[c.formula.runs_on].id
    first = assess_series(session, [gate], times)
    if gate not in first:
        return Learnt({}, timedelta())
    running = runs(c.formula, c.constants, {c.formula.runs_on: first[gate].values})
    running &= _there(first[gate])
    if int(running.sum()) * step < least:
        return Learnt({}, int(running.sum()) * step)
    found = assess_series(
        session, c.tag_ids, times, reference_cycles=running, range_floor=_RANGE_FLOOR
    )
    together = running.copy()
    for tag_id in c.tag_ids:
        together &= _there(found[tag_id])
    return Learnt(
        {t: a.reference for t, a in found.items() if a.reference is not None},
        int(together.sum()) * step,
    )


def _there(a: SeriesAssessment) -> npt.NDArray[np.bool_]:
    return np.asarray(np.isfinite(a.values) & (a.rules != RULE_ORDER.index(Rule.STALE)))


def held_from_readings(
    readings: Sequence[Mapping[int, SensorReading]], tag_ids: Sequence[int]
) -> dict[int, Held]:
    """What the live calculation read, one reading of every tag per time."""
    code = {rule: i for i, rule in enumerate(RULE_ORDER)}
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    out = {}
    for tag_id in tag_ids:
        own = [r[tag_id] for r in readings]
        out[tag_id] = Held(
            np.array([np.nan if r.value is None else r.value for r in own]),
            np.array([code[r.state.rule] for r in own], dtype=np.int8),
            np.array([r.state.usable for r in own], dtype=bool),
            np.array(
                [
                    (r.sample_ts - epoch) // timedelta(microseconds=1) * 1000 if r.sample_ts else 0
                    for r in own
                ],
                dtype=np.int64,
            ),
        )
    return out
