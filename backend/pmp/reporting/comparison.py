"""Equipment of one type side by side (FR-VIS-04): Health and one measurement of each, over
the same period and in the same steps. It shows what is stored and draws no conclusion: how
machines differ from each other is for the engineer to judge."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
import numpy.typing as npt
from sqlalchemy.orm import Session

from pmp.ingestion import tag_means
from pmp.modelling import list_model_heads
from pmp.registry import (
    AssetView,
    TagView,
    conversion,
    find_unit,
    get_asset_type,
    get_tags,
    tags_within,
)
from pmp.scoring import MAX_PX, RuntimeStatus, score_trends, status_periods

LONG = timedelta(days=30)  # from here on the hourly roll-up is read, as for the other trends
FINER = 4  # parts a step is read in, so that a stop takes its own minutes out and not the step
MAX_PERIODS = 5000  # stops of one machine in one period
HOUR_S = 3600

type Values = npt.NDArray[np.float64]


class ComparisonError(ValueError):
    """A comparison that cannot be made."""


@dataclass(frozen=True)
class Measurement:
    """What can be compared: a role of which the equipment has a tag."""

    role: str
    name: str
    unit: str


@dataclass(frozen=True)
class Machine:
    asset: AssetView
    health: list[float | None]  # the lowest in each step, of its models in service
    values: list[float | None]  # the mean of each step
    tag: TagView | None  # None: no tag with this role


@dataclass(frozen=True)
class Comparison:
    step_s: int
    ts: list[datetime]  # the starts of the steps, the same for every machine
    measurements: list[Measurement]
    role: str | None
    unit: str
    machines: list[Machine]


def compare(
    session: Session,
    assets: Sequence[AssetView],
    role: str | None,
    start: datetime,
    end: datetime,
    px: int = 600,
) -> Comparison:
    """The first of `assets` is the one that is looked at: its roles can be chosen, and its
    unit is the unit of all."""
    if end <= start:
        raise ComparisonError("The end of the period must be after its start")
    own, *others = assets
    if own.asset_type_code is None:
        raise ComparisonError(f"{own.code} has no equipment type")
    for other in others:
        if other.asset_type_code != own.asset_type_code:
            raise ComparisonError(f"{other.code} is not of the same type as {own.code}")
    tags = _tags(session, assets)
    catalogue = get_asset_type(session, own.asset_type_code).roles
    measurements = sorted(
        (
            Measurement(r.code, r.name, tags[own.id][r.code].unit)
            for r in catalogue
            if r.code in tags[own.id]
        ),
        key=lambda m: m.name,
    )
    shown = next((m for m in measurements if m.role == role), None)
    if role is not None and shown is None:
        raise ComparisonError(f"{own.code} has no tag with the role {role!r}")
    shown = shown or next(iter(measurements), None)
    unit = shown.unit if shown else ""
    chosen = {a.id: tags[a.id].get(shown.role) if shown else None for a in assets}
    chosen = {a: t if t and _into(t.unit, unit) else None for a, t in chosen.items()}

    step_s = _step(start, end, px, [t.interval_s for t in chosen.values() if t is not None])
    long = end - start > LONG
    first = _floor(start, step_s)
    steps = int(np.ceil((end - first).total_seconds() / step_s))
    fine_s = HOUR_S if long else max(step_s // FINER, 1)
    means = tag_means(
        session,
        [t.id for t in chosen.values() if t is not None],
        first,
        end,
        None if long else fine_s,
    )
    models: dict[int, list[int]] = {a.id: [] for a in assets}
    codes = {a.code: a.id for a in assets}
    for head in list_model_heads(session):
        if head.in_service and head.asset_code in codes:
            models[codes[head.asset_code]].append(head.id)
    scores = score_trends(
        session,
        [m for ids in models.values() for m in ids],
        first,
        end,
        px=min(steps * FINER, MAX_PX),
    )

    def health(asset: AssetView) -> list[float | None]:
        lowest = np.full(steps, np.nan)
        for model_id in models[asset.id]:
            trend = scores[model_id]
            found = [
                (t, v) for t, v in zip(trend.ts, trend.min["health"], strict=True) if v is not None
            ]
            if found:
                at = _places([t for t, _ in found], first, step_s)
                np.fmin.at(lowest, at, np.array([v for _, v in found]))
        return _listed(lowest)

    def values(asset: AssetView) -> list[float | None]:
        tag = chosen[asset.id]
        if tag is None or not means[tag.id]:
            return [None] * steps
        begins = np.array([t.timestamp() for t, _, _ in means[tag.id]])
        mean, n = (np.array([row[i] for row in means[tag.id]], dtype=float) for i in (1, 2))
        keep = np.ones(len(begins), dtype=bool)
        for low, high in _stops(session, models[asset.id], first, end):
            keep &= (begins + fine_s <= low) | (begins >= high)
        at = ((begins[keep] - first.timestamp()) // step_s).astype(int)
        count = np.bincount(at, n[keep], steps)
        total = np.bincount(at, (mean * n)[keep], steps)
        scale, offset = _into(tag.unit, unit) or (1.0, 0.0)
        known = count > 0
        average = np.divide(total, count, out=np.full(steps, np.nan), where=known)
        return _listed(average * scale + offset)

    return Comparison(
        step_s=step_s,
        ts=[first + timedelta(seconds=i * step_s) for i in range(steps)],
        measurements=measurements,
        role=shown.role if shown else None,
        unit=unit,
        machines=[Machine(a, health(a), values(a), chosen[a.id]) for a in assets],
    )


def _tags(session: Session, assets: Sequence[AssetView]) -> dict[int, dict[str, TagView]]:
    """Per equipment: role and tag."""
    found: dict[int, dict[str, TagView]] = {}
    for asset in assets:
        ids = session.scalars(tags_within(None, asset_id=asset.id)).all()
        found[asset.id] = {t.role_code: t for t in get_tags(session, ids) if t.role_code}
    return found


def _into(unit: str, target: str) -> tuple[float, float] | None:
    """(scale, offset) from one unit to the other; None: they measure different things."""
    if unit == target:
        return 1.0, 0.0
    one, other = find_unit(unit), find_unit(target)
    if one is None or other is None or one.quantity != other.quantity:
        return None
    return conversion(one, other)


def _step(start: datetime, end: datetime, px: int, intervals: Sequence[int]) -> int:
    """One step a pixel, but never so short that a tag has no sample in some: a line with a
    gap where nothing is missing would read as a stop."""
    least = max([60, *(2 * i for i in intervals)])
    if end - start > LONG:
        least = max(least, HOUR_S)
    step = max(int(np.ceil((end - start).total_seconds() / px)), least)
    whole = HOUR_S if end - start > LONG else 60
    return int(np.ceil(step / whole)) * whole


def _floor(moment: datetime, step_s: int) -> datetime:
    """Steps begin at whole multiples, so that a later look at the same hours shows the same."""
    return datetime.fromtimestamp(moment.timestamp() // step_s * step_s, tz=UTC)


def _places(times: Sequence[datetime], first: datetime, step_s: int) -> npt.NDArray[np.int64]:
    seconds = np.array([t.timestamp() for t in times]) - first.timestamp()
    return (seconds // step_s).astype(np.int64)


def _stops(
    session: Session, model_ids: Sequence[int], start: datetime, end: datetime
) -> list[tuple[float, float]]:
    """When the equipment did not run: no model in service was in its operating mode. Without
    a model nothing says so, and everything measured is shown."""
    stops: list[tuple[float, float]] | None = None
    for model_id in model_ids:
        found = [
            (p.start.timestamp(), p.end.timestamp())
            for p in status_periods(session, model_id, start, end, max_periods=MAX_PERIODS)
            if p.status == RuntimeStatus.NOT_IN_OPERATING_MODE
        ]
        stops = found if stops is None else _both(stops, found)
    return stops or []


def _both(
    some: Sequence[tuple[float, float]], others: Sequence[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Where a period of each list covers the same time; both are in order."""
    out, i, j = [], 0, 0
    while i < len(some) and j < len(others):
        low, high = max(some[i][0], others[j][0]), min(some[i][1], others[j][1])
        if low < high:
            out.append((low, high))
        if some[i][1] < others[j][1]:
            i += 1
        else:
            j += 1
    return out


def _listed(values: Values) -> list[float | None]:
    return [float(v) if np.isfinite(v) else None for v in values]
