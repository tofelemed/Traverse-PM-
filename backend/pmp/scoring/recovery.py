"""Scoring the cycles an outage left out (ARC §5.1).

The live cycle only ever scores the present: after an outage it goes on with the latest
due cycle, so an alert is never raised for something that is over. The first cycle
completed after a gap queues one job per version, in the same transaction, that scores the
cycles missed since the one before it. Like a re-score it evaluates no alert rule and sends
no notification; unlike a re-score it leaves every cycle alone that has a score.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from pmp.core import enqueue
from pmp.ingestion import MAX_GRACE_S
from pmp.scoring.models import RuntimeStatusRow
from pmp.scoring.outputs import RuntimeStatus

logger = logging.getLogger(__name__)

RECOVER_JOB = "scoring.recover"
# Shorter gaps stay. A cycle or two skipped because the host is overloaded must not add
# more work to it.
MIN_MISSED = timedelta(minutes=5)
# What gateways keep and send again (gateway ICD). Longer periods are for a re-score.
MAX_RECOVERY = timedelta(days=7)
# Time for the senders to deliver what they kept during the outage.
RECOVERY_DELAY = timedelta(minutes=10)
# Live cycles follow the clock. One this far after the present cycle was scored while the clock
# was ahead; a longer grace of a source moves the present cycle back by less.
CLOCK_SLACK = timedelta(seconds=MAX_GRACE_S + 60)
_NOT_SCORED = (RuntimeStatus.PAUSED.value, RuntimeStatus.OUT_OF_SERVICE.value)


def clock_was_ahead(last: datetime, cycle: datetime, cycle_s: int) -> bool:
    return last - cycle > CLOCK_SLACK + timedelta(seconds=cycle_s)


def forget_last_cycle(session: Session, version_ids: Iterable[int]) -> None:
    """Let live scoring go on after a clock that was ahead: without this the cycles up to the
    false one would count as completed."""
    session.execute(
        update(RuntimeStatusRow)
        .where(RuntimeStatusRow.version_id.in_(list(version_ids)))
        .values(last_cycle=None, band=None, di=None, health=None)
    )


def missed_period(
    row: RuntimeStatusRow | None, version_id: int, cycle: datetime, cycle_s: int
) -> tuple[datetime, datetime] | None:
    """The cycles [start, end) missed before `cycle`, given the status as it was before it.
    None if there are none to recover: a new version, or a model that was paused."""
    if row is None or row.version_id != version_id or row.last_cycle is None:
        return None
    if row.status in _NOT_SCORED:
        return None
    start = row.last_cycle + timedelta(seconds=cycle_s)
    if cycle - start < MIN_MISSED:
        return None
    return max(start, cycle - MAX_RECOVERY), cycle


def queue_recovery(
    session: Session, model_id: int, version_id: int, cycle: datetime, cycle_s: int
) -> int | None:
    """Queue the cycles missed before `cycle`, if any. Call it with the live cycle, before
    the runtime status moves on."""
    row = session.get(RuntimeStatusRow, model_id)
    period = missed_period(row, version_id, cycle, cycle_s)
    if period is None:
        return None
    start, end = period
    payload = {"version_id": version_id, "start": start.isoformat(), "end": end.isoformat()}
    job_id = enqueue(session, RECOVER_JOB, payload, delay=RECOVERY_DELAY, max_attempts=3)
    logger.warning(
        "Version %s has no scores from %s to %s; job %s will add them",
        version_id,
        start,
        end,
        job_id,
    )
    return job_id
