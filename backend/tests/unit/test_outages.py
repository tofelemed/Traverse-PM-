"""Which outage covers an equipment when, and what may be planned."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from pmp.registry import OutagePlan, OutageSpec, OutageView
from pmp.registry.outages import _problems

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)


def at(hours: float) -> datetime:
    return NOW + timedelta(hours=hours)


def out(start: float, end: float) -> OutageView:
    return OutageView(at(start), at(end), "Overhaul")


def until(hours: float, *outages: OutageView) -> float | None:
    end = OutagePlan({1: outages}).until(1, at(hours))
    return None if end is None else (end - NOW) / timedelta(hours=1)


def test_the_start_is_covered_and_the_end_is_not() -> None:
    assert [until(h, out(0, 4)) for h in (-0.01, 0, 3.99, 4)] == [None, 4, 4, None]
    assert OutagePlan({1: (out(0, 4),)}).until(2, at(1)) is None  # another equipment


def test_outages_that_overlap_or_follow_on_last_until_the_later_end() -> None:
    unit, machine, later = out(0, 4), out(1, 6), out(6, 8)
    assert until(2, unit, machine) == 6
    assert until(0.5, unit, machine, later) == 8  # one stop, without a gap
    assert until(2, out(0, 9), machine) == 9  # one inside the other
    assert until(2, unit, out(5, 6)) == 4  # back in between


def test_the_last_outage_that_is_over() -> None:
    plan = OutagePlan({1: (out(-9, -6), out(-8, -2), out(0, 4))})
    assert plan.last_end(1, at(1)) == at(-2)
    assert plan.last_end(1, at(4)) == at(4)
    assert plan.last_end(1, at(-7)) is None


@pytest.mark.parametrize(
    ("start", "end", "reason", "problem"),
    [
        (0, 24 * 90, "Turnaround", None),
        (-23, 1, "Entered during the shift", None),
        (0, 24 * 90 + 1, "x", "at most 90 days"),
        (2, 2, "x", "end after it starts"),
        (-4, -1, "x", "end in the future"),
        (-25, 1, "x", "more than 24 hours ago"),
        (0, 1, "", "Give the reason"),
        (0, 1, "x" * 201, "longer than 200"),
    ],
)
def test_what_can_be_planned(start: float, end: float, reason: str, problem: str | None) -> None:
    found = list(_problems(OutageSpec(at(start), at(end), reason), NOW))
    assert bool(found) == (problem is not None)
    assert problem is None or problem in found[0]
