"""What PMP needs from a system that keeps history. No database imports."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, runtime_checkable


class HistoryError(Exception):
    """The request cannot succeed as it stands: configuration, a refused sign-in, ..."""


class HistoryUnavailableError(HistoryError):
    """The system did not answer; the same request may succeed later."""


@dataclass(frozen=True)
class Reading:
    ts: datetime
    value: float | None  # None: the system holds no number there (a gap or a system state)
    quality: str = "Good"  # Good, Uncertain or Bad


@dataclass(frozen=True)
class FoundTag:
    name: str
    unit: str = ""
    description: str = ""


@dataclass(frozen=True)
class Connection:
    """One entry of the connection file."""

    name: str
    kind: str
    source: str  # the registry source its tags belong to
    options: Mapping[str, Any] = field(default_factory=dict)
    tag_pattern: str = "{tag}"  # registry name -> the system's name
    tags: Mapping[str, str] = field(default_factory=dict)  # exceptions to the pattern

    def remote_name(self, tag: str) -> str:
        """`FIC1001.PV` with the pattern `{device}.{item_lower}` -> `FIC1001.pv`."""
        if tag in self.tags:
            return self.tags[tag]
        device, dot, item = tag.rpartition(".")
        if not dot:
            device, item = tag, ""
        names = {"tag": tag, "device": device, "item": item, "item_lower": item.lower()}
        return self.tag_pattern.format_map(names)

    def text(self, key: str, default: str | None = None) -> str:
        value = self.options.get(key, default)
        if not isinstance(value, str) or not value:
            raise HistoryError(f"History connection {self.name!r} needs the text option {key!r}")
        return value


@runtime_checkable
class HistorySource(Protocol):
    """A system PMP can read history from. Built from its Connection."""

    def check(self) -> str:
        """Sign in and answer with one line on what was reached. Raises HistoryError."""
        ...

    def find(self, pattern: str, limit: int) -> list[FoundTag]:
        """Tags matching a pattern with `*` as the wildcard."""
        ...

    def read(
        self, name: str, start: datetime, end: datetime, every: timedelta | None
    ) -> Iterator[list[Reading]]:
        """One tag's readings from start up to, not including, end, oldest first, in pages.

        With `every`, one average per interval, stamped with the interval's start."""
        ...

    def close(self) -> None: ...


def averages(
    pages: Iterable[list[Reading]], start: datetime, every: timedelta
) -> Iterator[list[Reading]]:
    """Averages for a system that cannot calculate them: the mean of the Good readings in
    each interval. Intervals without one are left out."""
    current: int | None = None
    total, count = 0.0, 0
    for page in pages:
        done: list[Reading] = []
        for reading in page:
            if reading.value is None or reading.quality != "Good":
                continue
            index = (reading.ts - start) // every
            if index != current:
                if current is not None and count:
                    done.append(Reading(start + current * every, total / count))
                current, total, count = index, 0.0, 0
            total += reading.value
            count += 1
        if done:
            yield done
    if current is not None and count:
        yield [Reading(start + current * every, total / count)]


def number(value: object) -> float | None:
    """A finite number, or None for text, true/false and missing values."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    result = float(value)
    return result if result - result == 0 else None


def utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def secret(connection: Connection, option: str) -> str | None:
    """The value of the environment variable an option names, e.g. password_env."""
    variable = connection.options.get(option)
    if variable is None:
        return None
    value = os.environ.get(str(variable))
    if not value:
        raise HistoryError(
            f"History connection {connection.name!r}: environment variable {variable} is not set"
        )
    return value
