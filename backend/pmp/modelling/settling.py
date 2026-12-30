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

import numpy as np
import numpy.typing as npt
import pandas as pd
from sqlalchemy.orm import Session

from pmp.dataquality import assess_series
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


def outside_mode(
    session: Session,
    filters: Sequence[Expression],
    tag_ids: Mapping[str, int],
    cycle_ns: npt.NDArray[np.int64],
) -> npt.NDArray[np.bool_]:
    """The cycles known to be outside the operating mode, from the held values as they are."""
    outside = np.zeros(len(cycle_ns), dtype=bool)
    names = sorted(set().union(*(f.names for f in filters)))
    if not set(names) <= set(tag_ids):  # a tag that is gone: no cycle is in the mode anyway
        return outside
    assessed = assess_series(session, [tag_ids[n] for n in names], cycle_ns)
    held = pd.DataFrame({n: assessed[tag_ids[n]].values for n in names})
    for expression in filters:
        known = held[sorted(expression.names)].notna().all(axis=1).to_numpy()
        outside |= known & ~expression.evaluate_frame(held)
    return outside


def within_settling(
    grid: npt.NDArray[np.int64], outside: npt.NDArray[np.bool_], settle_s: int
) -> npt.NDArray[np.bool_]:
    """True where less than settle_s has passed since the last cycle marked `outside`."""
    index = np.arange(len(grid))
    last = np.maximum.accumulate(np.where(outside, index, -1))
    since = grid - grid[np.maximum(last, 0)]
    return np.asarray((last >= 0) & (since < settle_s * _NS), dtype=bool)
