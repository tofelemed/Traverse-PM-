"""What maintenance leaves of a model's periods."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from pmp.modelling.definitions import Period
from pmp.modelling.maintenance_periods import left_out, usable, without
from pmp.modelling.models import MaintenanceEvent
from pmp.registry import OutageView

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


def outage(start: float, end: float) -> OutageView:
    return OutageView(start_at=at(start), end_at=at(end), reason="Overhaul")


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


PLANT = ZoneInfo("Asia/Tehran")  # 3 h 30 min before UTC


@pytest.mark.parametrize(
    ("events", "outages", "said"),
    [
        ([], [], None),
        ([work(5, 6)], [], None),
        (
            [work(-1, 11)],
            [],
            "maintenance leaves nothing of the training period. Choose periods "
            "after 12 Jan 2026 03:30.",
        ),
        # The work ends after the chosen periods: they are of no use for the date.
        (
            [work(9, 15)],
            [],
            "maintenance leaves nothing of the validation period. Choose periods "
            "after 16 Jan 2026 03:30.",
        ),
        (
            [work(9, None)],
            [],
            "maintenance leaves nothing of the validation period. The work of "
            "10 Jan 2026 is still under way.",
        ),
        # Another work, under way since, has nothing to do with the training period.
        (
            [work(-1, 10), work(11, None)],
            [],
            "maintenance leaves nothing of the training period. "
            "Choose periods after 11 Jan 2026 03:30.",
        ),
        (
            [],
            [outage(9, 14)],
            "a planned outage leaves nothing of the validation period. Choose "
            "periods after 15 Jan 2026 03:30.",
        ),
        (
            [work(9, 11)],
            [outage(11, 14)],
            "maintenance and planned outages leave nothing of the "
            "validation period. Choose periods after 15 Jan 2026 03:30.",
        ),
    ],
)
def test_it_says_when_nothing_is_left(
    events: list[MaintenanceEvent], outages: list[OutageView], said: str | None
) -> None:
    problem = usable([span(0, 10)], span(10, 12), events, outages, PLANT).problem
    assert problem == (said and f"Training blocked: {said}")
