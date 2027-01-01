"""What maintenance leaves of a model's periods (PHI-001 §7.2, ISO 17359).

A model learns what it is trained on as normal, so the time an equipment was not normal is
left out: from when the fault began, or the work if that is not known, to the end of the
work. Work that changed what is normal leaves out everything before its end as well.

Only events inside the chosen periods count: work done after them does not change what the
equipment was like then.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.modelling.definitions import ModelError, Period
from pmp.modelling.models import MaintenanceEvent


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

    @property
    def problem(self) -> str | None:
        """Why the periods cannot be used, if maintenance leaves nothing of one."""
        for what, rest in (("training", self.training), ("validation", self.validation)):
            if not rest:
                return (
                    f"Training blocked: maintenance leaves nothing of the {what} period. Choose "
                    f"periods after {self.maintenance[-1].end:%Y-%m-%d %H:%M} UTC."
                )
        return None


def usable_periods(
    session: Session, asset_id: int, training: Sequence[Period], validation: Period
) -> Usable:
    rows = session.scalars(select(MaintenanceEvent).where(MaintenanceEvent.asset_id == asset_id))
    out = left_out(rows, min(p.start for p in training), validation.end)
    return Usable(without(training, out), without([validation], out), out)


def require_usable(usable: Usable) -> None:
    if usable.problem:
        raise ModelError(usable.problem)
