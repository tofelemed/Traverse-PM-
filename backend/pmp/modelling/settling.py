"""The settling time after a start: cycles left out of training and scoring.

After a start, bearings, casings and oil need hours to reach their running temperature. The
operating-mode filter sees a running machine at once, so without a settling time these
hours are scored against warm normal operation and raise false alerts, or are trained on and
widen every limit. params.settle_s of a model definition leaves out each cycle that comes less
than that many seconds after the last cycle outside the operating mode.

Whether a past cycle was outside is read from the held values as they are, whatever their
data quality: a stopped machine often shows a constant current that the flatline rule
rejects. A filter without any value is unknown and does not start the time again, so a lost
signal costs only the cycles it is lost for.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import numpy.typing as npt
import pandas as pd
from sqlalchemy.orm import Session

from pmp.dataquality import RULE_ORDER, Rule, assess_series, held_values
from pmp.modelling.expressions import Expression

MAX_SETTLE_S = 7 * 86_400
_NS = 1_000_000_000


def settling(
    session: Session,
    filters: Sequence[Expression],
    tag_ids: Mapping[str, int],
    cycle_ns: npt.NDArray[np.int64],
    cycle_s: int,
    settle_s: int,
) -> npt.NDArray[np.bool_]:
    """Which of `cycle_ns` (rising, on the grid of cycle_s) are within the settling time."""
    if settle_s <= 0 or not filters or len(cycle_ns) == 0:
        return np.zeros(len(cycle_ns), dtype=bool)
    step = cycle_s * _NS
    first = int(cycle_ns[0]) - settle_s * _NS // step * step
    grid = np.arange(first, int(cycle_ns[-1]) + 1, step, dtype=np.int64)
    outside = outside_mode(session, filters, tag_ids, grid)
    return within_settling(grid, outside, settle_s)[(cycle_ns - first) // step]


def last_outside(
    session: Session,
    filters: Sequence[tuple[Sequence[Expression], Mapping[str, int]]],
    cycle: datetime,
    cycle_s: int,
    settle_s: int,
) -> list[datetime | None]:
    """For the filters of each of several models, with their tags: the last cycle outside the
    operating mode, if `cycle` is within the settling time after it, itself included."""
    step = cycle_s * _NS
    at = int(cycle.timestamp()) * _NS
    grid = np.arange(at - (settle_s * _NS - 1) // step * step, at + 1, step, dtype=np.int64)
    names = [sorted(set().union(*(f.names for f in own))) for own, _ in filters]
    used = {t[n] for own, (_, t) in zip(names, filters, strict=True) for n in own if n in t}
    values = held_values(session, used, grid) if used else {}
    found: list[datetime | None] = []
    for own, (expressions, tags) in zip(names, filters, strict=True):
        outside = np.zeros(len(grid), dtype=bool)
        if set(own) <= set(tags):  # a tag that is gone: no cycle is in the mode anyway
            held = pd.DataFrame({n: values[tags[n]] for n in own})
            for expression in expressions:
                outside |= _known(expression, held) & ~expression.evaluate_frame(held)
        last = np.flatnonzero(outside)
        found.append(
            cycle - timedelta(seconds=(at - int(grid[last[-1]])) // _NS) if len(last) else None
        )
    return found


def _known(expression: Expression, held: pd.DataFrame) -> npt.NDArray[np.bool_]:
    return np.asarray(held[sorted(expression.names)].notna().all(axis=1))


@dataclass(frozen=True)
class ModeStates:
    """What the held values of the filters' tags say, whatever their data quality, per cycle.
    Neither outside nor inside: a tag has no value."""

    outside: npt.NDArray[np.bool_]
    inside: npt.NDArray[np.bool_]
    lost: npt.NDArray[np.bool_]  # the last value of a tag is too old: its signal is lost


def mode_states(
    session: Session,
    filters: Sequence[Expression],
    tag_ids: Mapping[str, int],
    cycle_ns: npt.NDArray[np.int64],
) -> ModeStates:
    outside = np.zeros(len(cycle_ns), dtype=bool)
    lost, inside = outside.copy(), outside.copy()
    names = sorted(set().union(*(f.names for f in filters)))
    if not set(names) <= set(tag_ids):  # a tag that is gone: no cycle is in the mode anyway
        return ModeStates(outside, inside, lost)
    assessed = assess_series(session, [tag_ids[n] for n in names], cycle_ns)
    held = pd.DataFrame({n: assessed[tag_ids[n]].values for n in names})
    inside |= True
    for expression in filters:
        known = _known(expression, held)
        within = expression.evaluate_frame(held)
        outside |= known & ~within
        inside &= within
    for name in names:
        lost |= assessed[tag_ids[name]].rules == RULE_ORDER.index(Rule.STALE)
    return ModeStates(outside, inside, lost)


def outside_mode(
    session: Session,
    filters: Sequence[Expression],
    tag_ids: Mapping[str, int],
    cycle_ns: npt.NDArray[np.int64],
) -> npt.NDArray[np.bool_]:
    """The cycles known to be outside the operating mode, from the held values as they are."""
    return mode_states(session, filters, tag_ids, cycle_ns).outside


def within_settling(
    grid: npt.NDArray[np.int64], outside: npt.NDArray[np.bool_], settle_s: int
) -> npt.NDArray[np.bool_]:
    """True where less than settle_s has passed since the last cycle marked `outside`."""
    index = np.arange(len(grid))
    last = np.maximum.accumulate(np.where(outside, index, -1))
    since = grid - grid[np.maximum(last, 0)]
    return np.asarray((last >= 0) & (since < settle_s * _NS), dtype=bool)
