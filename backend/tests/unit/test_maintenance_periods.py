"""What maintenance leaves of a model's periods."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from pmp.modelling.definitions import Period
from pmp.modelling.maintenance_periods import Usable, left_out, without
from pmp.modelling.models import MaintenanceEvent

DAY0 = datetime(2026, 1, 1, tzinfo=UTC)


def at(day: float) -> datetime:
    return DAY0 + timedelta(days=day)


def span(start: float, end: float) -> Period:
    return Period(at(start), at(end))


def work(
    start: float, end: float | None, fault: float | None = None, baseline: bool = False
) -> MaintenanceEvent:
    return MaintenanceEvent(
        kind="repair",
        start_at=at(start),
        end_at=None if end is None else at(end),
        fault_from=None if fault is None else at(fault),
        new_baseline=baseline,
    )


@pytest.mark.parametrize(
    ("events", "out"),
    [
        ([], []),
        ([work(20, 22)], [span(20, 22)]),
        ([work(20, 22, fault=15)], [span(15, 22)]),  # from the fault to the end of the work
        ([work(20, 22, baseline=True)], [span(0, 22)]),  # everything before it as well
        ([work(-5, -1, baseline=True)], []),  # over before the period
        ([work(101, 102, fault=99)], [span(99, 100)]),
        ([work(101, 102, baseline=True)], []),  # after the period: it was normal then
        ([work(98, None)], [span(98, 100)]),  # still under way
        ([work(20, 22), work(21, 25, fault=10), work(50, 51)], [span(10, 25), span(50, 51)]),
        ([work(20, 20)], []),  # no time passed
    ],
)
def test_what_is_left_out(events: list[MaintenanceEvent], out: list[Period]) -> None:
    assert left_out(events, at(0), at(100)) == out


def test_periods_are_cut_around_it() -> None:
    chosen = [span(0, 30), span(40, 60), span(70, 80)]
    assert without(chosen, [span(10, 12), span(25, 45), span(70, 80)]) == [
        span(0, 10),
        span(12, 25),
        span(45, 60),
    ]
    assert without(chosen, []) == chosen


def test_it_says_when_nothing_is_left() -> None:
    assert Usable([span(0, 1)], [span(1, 2)], []).problem is None
    blocked = Usable([], [span(5, 9)], [span(0, 5)]).problem
    assert blocked is not None
    assert "nothing of the training period" in blocked
    assert "after 2026-01-06 00:00 UTC" in blocked
    hold_out = Usable([span(0, 1)], [], [span(1, 5)]).problem
    assert hold_out is not None
    assert "nothing of the validation period" in hold_out
