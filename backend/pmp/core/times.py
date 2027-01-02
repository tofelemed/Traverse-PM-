"""Which times PMP keeps.

Every time that a person or a program gives is checked here before it is stored. PostgreSQL
keeps times that Python cannot read back: one of them in a list, and the whole list fails for
everybody. Programs send such times for an empty date.
"""

from __future__ import annotations

from datetime import UTC, datetime

EARLIEST = datetime(1970, 1, 1, tzinfo=UTC)  # no plant has data from before


def time_problem(when: datetime, what: str) -> str | None:
    """Why this time cannot be kept, or None; `what` names it: "the start"."""
    if when.tzinfo is None:
        return f"Give {what} with its time zone"
    try:
        moment = when.astimezone(UTC)
    except OverflowError:
        return f"{what[0].upper()}{what[1:]} is outside the calendar"
    if moment < EARLIEST:
        return f"{what[0].upper()}{what[1:]} is before {EARLIEST.year}"
    return None


def in_range(*columns: str) -> str:
    """The same rule for the database: the CHECK of a table that keeps such times."""
    first, end = "'1970-01-01 00:00:00+00'", "'10000-01-01 00:00:00+00'"
    return " AND ".join(f"({c} >= {first} AND {c} < {end})" for c in columns)
