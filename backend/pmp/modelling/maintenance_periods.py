"""What maintenance and planned outages leave of a model's periods (PHI-001 §7.2, ISO 17359).

A model learns what it is trained on as normal, so the time an equipment was not normal is
left out: from when the fault began, or the work if that is not known, to the end of the
work. Work that changed what is normal leaves out everything before its end as well.

A planned outage of the equipment, or of the unit or area it is in, is left out as well.

Only events inside the chosen periods count: work done after them does not change what the
equipment was like then.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, tzinfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import plant_zone
from pmp.modelling.definitions import ModelError, Period
from pmp.modelling.models import MaintenanceEvent
from pmp.registry import OutageView, outage_plan


def left_out(events: Iterable[MaintenanceEvent], first: datetime, last: datetime) -> list[Period]:
    """The periods between `first` and `last` the events leave out, oldest first and merged."""
    spans: list[Period] = []
    for event in events:
        began = event.fault_from or event.start_at
        ended = event.end_at or last  # the work is still under way
        if began >= last or ended <= first:
            continue
        start = first if event.new_baseline else max(began, first)
        if start < min(ended, last):
            spans.append(Period(start, min(ended, last)))
    merged: list[Period] = []
    for span in sorted(spans, key=lambda p: p.start):
        if merged and span.start <= merged[-1].end:
            merged[-1] = Period(merged[-1].start, max(merged[-1].end, span.end))
        else:
            merged.append(span)
    return merged


def without(periods: Iterable[Period], out: Sequence[Period]) -> list[Period]:
    """The periods less those left out."""
    rest = list(periods)
    for gap in out:
        cut: list[Period] = []
        for period in rest:
            if not period.overlaps(gap):
                cut.append(period)
                continue
            if period.start < gap.start:
                cut.append(Period(period.start, gap.start))
            if gap.end < period.end:
                cut.append(Period(gap.end, period.end))
        rest = cut
    return rest


@dataclass(frozen=True)
class Usable:
    """The periods a model can be trained and validated on."""

    training: list[Period]
    validation: list[Period]
    maintenance: list[Period]  # left out of both
    outages: list[OutageView] = field(default_factory=list)  # these too, as far as inside
    problem: str | None = None  # why they cannot be used, if nothing is left of one

    @property
    def left_out(self) -> list[Period]:
        return [*self.maintenance, *(Period(o.start_at, o.end_at) for o in self.outages)]


def usable(
    training: Sequence[Period],
    validation: Period,
    work: Sequence[MaintenanceEvent],
    outages: Sequence[OutageView],
    zone: tzinfo,
) -> Usable:
    first, last = min(p.start for p in training), validation.end
    chosen = Usable(
        list(training),
        [validation],
        left_out(work, first, last),
        [
            replace(o, start_at=max(o.start_at, first), end_at=min(o.end_at, last))
            for o in outages
            if o.start_at < last and o.end_at > first
        ],
    )

    def nothing_left(what: str, periods: Sequence[Period]) -> str:
        """From the records and outages as they are: their part inside ends with the period."""

        def inside(spans: Iterable[Period]) -> bool:
            return any(p.overlaps(span) for span in spans for p in periods)

        done = [e for e in work if inside(left_out([e], first, last))]
        held = [o for o in outages if inside([Period(o.start_at, o.end_at)])]
        cause = "maintenance leaves" if done else "a planned outage leaves"
        if done and held:
            cause = "maintenance and planned outages leave"
        under_way = [e.start_at for e in done if e.end_at is None]
        if under_way:
            day = min(under_way).astimezone(zone)
            advice = f"The work of {day:%d %b %Y} is still under way."
        else:
            ends = [e.end_at for e in done if e.end_at] + [o.end_at for o in held]
            advice = f"Choose periods after {max(ends).astimezone(zone):%d %b %Y %H:%M}."
        return f"Training blocked: {cause} nothing of the {what} period. {advice}"

    rest = without(training, chosen.left_out)
    hold_out = without([validation], chosen.left_out)
    problem = None
    if not rest:
        problem = nothing_left("training", training)
    elif not hold_out:
        problem = nothing_left("validation", [validation])
    return replace(chosen, training=rest, validation=hold_out, problem=problem)


def usable_periods(
    session: Session, asset_id: int, training: Sequence[Period], validation: Period
) -> Usable:
    rows = session.scalars(select(MaintenanceEvent).where(MaintenanceEvent.asset_id == asset_id))
    first = min(p.start for p in training)
    outages = outage_plan(session, first, [asset_id]).by_asset.get(asset_id, ())
    return usable(training, validation, list(rows), outages, plant_zone(session))


def require_usable(usable: Usable) -> None:
    if usable.problem:
        raise ModelError(usable.problem)
