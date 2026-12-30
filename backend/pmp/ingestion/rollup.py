"""Keeping the hourly roll-ups up to date.

TimescaleDB does it by itself for live data. In IoTDB, PMP recalculates it: after a history
import for the hours imported, every five minutes for the last two hours, and every half
hour for as far back as late samples are accepted. Calculating an hour twice gives the same
result, so two workers may both do it."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from pmp.core import Database, refresh_hourly, series_of
from pmp.ingestion.service import server_now
from pmp.ingestion.store import SAMPLES, IotdbSamples

logger = logging.getLogger(__name__)
EVERY_S = 300.0
RECENT = timedelta(hours=2)
_LATE_EVERY = 6  # rounds
_SPAN = timedelta(days=30)  # calculated at a time, so a long import stays within a request


def refresh_rollup(database: Database, start: datetime, end: datetime) -> None:
    """Recalculate the roll-up for the hours from `start` to `end` after samples were
    written there out of time order."""
    with database.session() as session:
        series = series_of(session)
    if series is None:
        refresh_hourly(database, SAMPLES.hourly, start, end)
        return
    store = IotdbSamples(series)
    while start <= end:
        store.refresh(start, min(end, start + _SPAN))
        start += _SPAN


type Refresh = Callable[[Database, datetime, datetime], None]


def keep_rollup(
    database: Database,
    late_window: timedelta,
    stop: threading.Event,
    others: Sequence[Refresh] = (),
) -> None:
    """The worker's thread for live samples and for the roll-ups `others` of modules that
    build on this one, which are never written late; returns at once when TimescaleDB does
    it."""
    with database.session() as session:
        if series_of(session) is None:
            return
    rounds = 0
    behind = True  # hours may be unfinished from before a stop or an outage
    while not stop.is_set():
        try:
            with database.session() as session:
                now = server_now(session)
            span = RECENT if rounds % _LATE_EVERY else max(RECENT, late_window)
            refresh_rollup(database, now - span, now)
            for refresh in others:
                refresh(database, now - (max(RECENT, late_window) if behind else RECENT), now)
            behind = False
            rounds += 1
        except Exception:
            behind = True
            logger.exception("Updating the hourly roll-up failed; trying again later")
        stop.wait(EVERY_S)
