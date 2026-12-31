"""Months of a report window (Performance, by month)."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from pmp.reporting.indicators import _months


def test_months_start_at_midnight_in_the_plant_and_are_cut_to_the_window() -> None:
    start, end = datetime(2026, 11, 10, tzinfo=UTC), datetime(2027, 1, 2, 5, tzinfo=UTC)
    assert _months(start, end, ZoneInfo("Asia/Dubai")) == [
        ("2026-11", start, datetime(2026, 11, 30, 20, tzinfo=UTC)),
        ("2026-12", datetime(2026, 11, 30, 20, tzinfo=UTC), datetime(2026, 12, 31, 20, tzinfo=UTC)),
        ("2027-01", datetime(2026, 12, 31, 20, tzinfo=UTC), end),
    ]
