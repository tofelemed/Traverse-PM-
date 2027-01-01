"""How each sensor of a model usually runs up after a start, learnt from earlier starts.

A warm machine is what a model is trained on, so the hours after a start are not scored
(pmp.modelling.settling) and a fault that shows itself in them, such as a bearing that warms up
too fast, stayed unseen. Starts are compared with starts instead: each sensor at each time
since the start with the same sensor at that time in earlier starts.

A start is the first cycle in the operating mode after a standstill of at least an hour: a
machine that was stopped for a few minutes is still warm and runs up differently. It is
complete, and counts, if the machine then ran for the whole settling time.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import numpy.typing as npt
from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.dataquality import Reference, Rule, SensorReading, read_sensors_over
from pmp.modelling.definitions import Period
from pmp.modelling.expressions import Expression
from pmp.modelling.maintenance_periods import left_out
from pmp.modelling.models import MaintenanceEvent
from pmp.modelling.settling import mode_states
from pmp.registry import outage_plan

MIN_STARTS = 5
MAX_STARTS = 30  # the latest: how a machine starts changes with its work and its age
STANDSTILL = timedelta(hours=1)
LOOK_BACK = timedelta(days=365)  # every season once
_CHUNK = timedelta(days=30)
_NS = 1_000_000_000
# A handful of starts does not show how far starts can lie apart, so the band is widened by
# the spread between them, and by the sensor's own scatter within one.
SPREADS = 2.0
SCATTERS = 3.0


@dataclass(frozen=True)
class SensorStarts:
    """One sensor over the time since the start, per grid point; NaN where it is not known."""

    median: tuple[float, ...]
    low: tuple[float, ...]  # 5 % of the earlier starts were below
    high: tuple[float, ...]  # 5 % were above
    margin: float  # the band is widened by this on both sides before a start is judged


@dataclass(frozen=True)
class StartupBand:
    step_s: int
    starts: tuple[datetime, ...]  # the earlier starts, oldest first
    sensors: Mapping[str, SensorStarts]

    def usual(self, sensor: str, elapsed_s: float) -> tuple[float, float] | None:
        """The band of earlier starts this long after the start, not widened. Between two grid
        points both count: some sensors rise faster than the grid shows."""
        band = self.sensors.get(sensor)
        if band is None or elapsed_s < 0:
            return None
        before, after = math.floor(elapsed_s / self.step_s), math.ceil(elapsed_s / self.step_s)
        if after >= len(band.low):
            return None
        low = min(band.low[before], band.low[after])
        high = max(band.high[before], band.high[after])
        return (low, high) if math.isfinite(low + high) else None

    def limits(
        self, sensor: str, elapsed_s: float, at_start: float | None
    ) -> tuple[float, float] | None:
        """Beyond these a sensor is not as in earlier starts: the band, widened by its margin
        and by what the sensor was outside of it at the start itself. That comes from the
        weather or the process, not from the way the machine runs up: a bearing that starts on
        a hot day, after a winter of starts to learn from, stays that much warmer."""
        usual, first = self.usual(sensor, elapsed_s), self.usual(sensor, 0)
        if usual is None:
            return None
        low, high = usual
        margin = self.sensors[sensor].margin
        if first is not None and at_start is not None:
            low -= max(0.0, first[0] - at_start)
            high += max(0.0, at_start - first[1])
        return low - margin, high + margin

    def as_dict(self) -> dict[str, Any]:
        def plain(values: Iterable[float]) -> list[float | None]:
            return [round(v, 6) if math.isfinite(v) else None for v in values]

        return {
            "step_s": self.step_s,
            "starts": [s.isoformat() for s in self.starts],
            "sensors": {
                name: {
                    "median": plain(s.median),
                    "low": plain(s.low),
                    "high": plain(s.high),
                    "margin": s.margin,
                }
                for name, s in self.sensors.items()
            },
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StartupBand:
        def curve(values: Iterable[float | None]) -> tuple[float, ...]:
            return tuple(math.nan if v is None else float(v) for v in values)

        return cls(
            step_s=int(data["step_s"]),
            starts=tuple(datetime.fromisoformat(s) for s in data["starts"]),
            sensors={
                name: SensorStarts(
                    curve(s["median"]), curve(s["low"]), curve(s["high"]), float(s["margin"])
                )
                for name, s in data["sensors"].items()
            },
        )


# ------------------------------------------------------------------ pure


def grid_step(cycle_s: int) -> int:
    """The grid of a band in seconds: 5 minutes, 10 for a model that is scored less often."""
    return max(300 if cycle_s <= 300 else 600, cycle_s)


def starts_in(
    grid: npt.NDArray[np.int64],
    outside: npt.NDArray[np.bool_],
    inside: npt.NDArray[np.bool_],
    settle_s: int,
) -> list[int]:
    """Where in `grid` (evenly spaced) the equipment starts after a standstill and is not seen
    to stop again within the settling time. A filter that flickers as the machine runs up,
    such as a speed about its limit, starts it once: at the last crossing, from which the
    settling time counts."""
    if len(grid) < 2:
        return []
    step = int(grid[1] - grid[0])
    before, after = _standstill_cycles(step), settle_s * _NS // step
    stopped = np.concatenate([[0], np.cumsum(outside)])
    found = []
    for i in np.flatnonzero(inside[1:] & outside[:-1]) + 1:
        if i < before:
            continue
        stands = stands_still(int(stopped[i] - stopped[i - before]), before)
        if stands and stopped[min(int(i) + after, len(grid))] == stopped[i]:
            found.append(int(i))
    return found


def stands_still(outside: int, cycles: int) -> bool:
    """Whether the cycles before a start are a standstill: nine in ten, for the flicker."""
    return outside >= 0.9 * cycles


def _standstill_cycles(step_ns: int) -> int:
    return max(1, math.ceil(STANDSTILL.total_seconds() * _NS / step_ns))


def learn_band(
    step_s: int,
    starts: Sequence[datetime],
    curves: Mapping[str, npt.NDArray[np.float64]],
    scatter: Mapping[str, float | None],
) -> StartupBand:
    """The band from each sensor's curves: one row per start, one column per grid point, NaN
    where the sensor was not usable. A point with too few starts is left open."""
    sensors = {}
    for name, rows in curves.items():
        known = np.isfinite(rows)
        enough = known.sum(axis=0) >= MIN_STARTS
        if not enough.any():
            continue
        part = rows[:, enough]
        bands = np.full((3, rows.shape[1]), np.nan)
        bands[:, enough] = np.nanpercentile(part, [50, 5, 95], axis=0)
        median, low, high = (tuple(float(v) for v in row) for row in bands)
        # Of all points together: that of one point alone is as uncertain as the band itself.
        spread = float(np.sqrt(np.mean(np.nanvar(part, axis=0, ddof=1))))
        margin = max(SPREADS * spread, SCATTERS * (scatter.get(name) or 0.0))
        sensors[name] = SensorStarts(median, low, high, margin)
    return StartupBand(step_s, tuple(starts), sensors)


# ------------------------------------------------------------------ from the history


def find_starts(
    session: Session,
    filters: Sequence[Expression],
    tag_ids: Mapping[str, int],
    cycle_s: int,
    settle_s: int,
    first: datetime,
    last: datetime,
) -> list[datetime]:
    """The starts from `first` to `last`, oldest first, the one under way included."""
    step = cycle_s * _NS
    begin = int((first - STANDSTILL).timestamp()) * _NS // step * step
    grid = np.arange(begin, int(last.timestamp()) * _NS + 1, step, dtype=np.int64)
    if not filters or not len(grid):
        return []
    size = max(1, int(_CHUNK.total_seconds()) // cycle_s)
    parts = [
        mode_states(session, filters, tag_ids, grid[i : i + size])
        for i in range(0, len(grid), size)
    ]
    outside = np.concatenate([p.outside for p in parts])
    inside = np.concatenate([p.inside for p in parts])
    lost = np.concatenate([p.lost for p in parts])
    return [
        datetime.fromtimestamp(int(grid[i]) // _NS, UTC)
        for i in starts_in(grid, outside, inside, settle_s)
        if not lost[i - 1]  # it may have started at any time since the signal was lost
    ]


def stood_still(
    session: Session,
    filters: Sequence[Expression],
    tag_ids: Mapping[str, int],
    cycle_s: int,
    last_stop: datetime,
) -> bool:
    """Whether the start after `last_stop` is one from standstill, which a band is for."""
    step = cycle_s * _NS
    cycles = _standstill_cycles(step)
    end = int(last_stop.timestamp()) * _NS
    grid = np.arange(end - (cycles - 1) * step, end + 1, step, dtype=np.int64)
    return stands_still(int(mode_states(session, filters, tag_ids, grid).outside.sum()), cycles)


def start_value(reading: SensorReading | None, *, standing: bool = False) -> float | None:
    """What a reading tells of a start: also a value the spike rule rejects, because a machine
    that runs up moves its sensors further from sample to sample than a warm one ever does,
    and, as it still stands, one that did not move. Single spikes do not last long enough to
    count."""
    if reading is None or reading.value is None or not math.isfinite(reading.value):
        return None
    told = {Rule.SPIKE, Rule.FLATLINE} if standing else {Rule.SPIKE}
    return reading.value if reading.state.usable or reading.state.rule in told else None


def read_start(
    session: Session,
    start: datetime,
    seconds: int,
    step_s: int,
    tag_ids: Sequence[int],
    references: Mapping[int, Reference] | None,
) -> npt.NDArray[np.float64]:
    """The sensors' values at each grid point after one start: one row per tag."""
    points = [start + timedelta(seconds=s) for s in range(0, seconds + 1, step_s)]
    out = np.full((len(tag_ids), len(points)), np.nan)
    read = read_sensors_over(session, points, tag_ids, references=references)
    for column, (_, readings) in enumerate(read):
        for row, tag_id in enumerate(tag_ids):
            value = start_value(readings.get(tag_id), standing=column == 0)
            out[row, column] = np.nan if value is None else value
    return out


def learn_starts(
    session: Session,
    *,
    asset_id: int,
    filters: Sequence[Expression],
    tag_ids: Mapping[str, int],  # of the sensors and the filters
    sensors: Sequence[str],
    cycle_s: int,
    settle_s: int,
    until: datetime,
    leave_out: Sequence[Period],
    references: Mapping[int, Reference],
    scatter: Mapping[str, float | None],
) -> tuple[int, StartupBand | None]:
    """How many complete starts there are in the year before `until`, and the band of the
    latest, or None when they are too few. Starts that touch a period the model's training
    leaves out, maintenance of a fault or a planned outage are not used."""
    if settle_s <= 0 or not filters:
        return 0, None
    first, run = until - LOOK_BACK, timedelta(seconds=settle_s)
    events = session.scalars(select(MaintenanceEvent).where(MaintenanceEvent.asset_id == asset_id))
    outages = outage_plan(session, first, [asset_id]).by_asset.get(asset_id, ())
    unusable = [
        *leave_out,
        *left_out(events, first, until),
        *(Period(o.start_at, o.end_at) for o in outages),
    ]
    starts = [
        s
        for s in find_starts(session, filters, tag_ids, cycle_s, settle_s, first, until)
        if s + run <= until and not any(Period(s, s + run).overlaps(p) for p in unusable)
    ]
    if len(starts) < MIN_STARTS:
        return len(starts), None
    used, step_s = starts[-MAX_STARTS:], grid_step(cycle_s)
    ids = [tag_ids[n] for n in sensors]
    curves = np.stack([read_start(session, s, settle_s, step_s, ids, references) for s in used])
    band = learn_band(
        step_s, used, {name: curves[:, row, :] for row, name in enumerate(sensors)}, scatter
    )
    return len(starts), band
