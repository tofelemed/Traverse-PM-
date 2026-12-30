"""Which cycles count as missed (pmp.scoring.recovery)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from pmp.scoring.models import RuntimeStatusRow
from pmp.scoring.recovery import missed_period

T = datetime(2026, 6, 1, 12, tzinfo=UTC)


def _row(last: datetime | None, status: str = "Running", version: int = 7) -> RuntimeStatusRow:
    return RuntimeStatusRow(model_id=1, version_id=version, status=status, last_cycle=last)


def _minutes(n: int) -> timedelta:
    return timedelta(minutes=n)


def test_the_cycles_between_the_last_one_and_the_live_one_are_missed() -> None:
    assert missed_period(_row(T), 7, T + _minutes(30), 60) == (T + _minutes(1), T + _minutes(30))
    # An hourly model misses one cycle at a time.
    assert missed_period(_row(T), 7, T + _minutes(120), 3600) == (
        T + _minutes(60),
        T + _minutes(120),
    )


def test_an_error_is_a_scored_cycle_like_any_other() -> None:
    assert missed_period(_row(T, "Error"), 7, T + _minutes(30), 60) is not None


@pytest.mark.parametrize(
    ("row", "cycle"),
    [
        (_row(T), T + _minutes(1)),  # nothing missed
        (_row(T), T + _minutes(5)),  # four cycles: too few to add work for
        (None, T + _minutes(30)),  # the model's first cycle
        (_row(None), T + _minutes(30)),
        (_row(T, version=6), T + _minutes(30)),  # the first of a new version
        (_row(T, "Paused"), T + _minutes(30)),
        (_row(T, "Out of service"), T + _minutes(30)),
    ],
)
def test_no_recovery(row: RuntimeStatusRow | None, cycle: datetime) -> None:
    assert missed_period(row, 7, cycle, 60) is None


def test_a_long_outage_is_recovered_for_what_gateways_keep() -> None:
    live = T + timedelta(days=30)
    assert missed_period(_row(T), 7, live, 60) == (live - timedelta(days=7), live)
