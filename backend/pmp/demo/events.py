"""What was wrong in simulated or recorded data, and when, for `pmp evaluate`."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Event:
    """One line of the event file `pmp evaluate` reads."""

    asset: str
    start: datetime
    end: datetime
    description: str
    detectable: bool = True  # by a model of the equipment


def write_events(events: Iterable[Event], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["asset", "start", "end", "description", "detectable"])
        for e in events:
            seen = "yes" if e.detectable else "no"
            writer.writerow([e.asset, e.start.isoformat(), e.end.isoformat(), e.description, seen])
