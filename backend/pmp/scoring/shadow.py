"""Scoring a new version in shadow before it is deployed (plan step 7).

From the moment it is validated, the newest version of a model is scored on the plant's data
beside the version in service. Its scores are kept apart: they raise no alert, send no
notification and appear on no screen but the version's own. Deploying, rejecting or replacing
the version ends it, and so do 30 days.

It runs as a job once an hour rather than with the live cycle, so a version nobody relies on
yet cannot delay the ones in service. The scores are the same either way: they come from the
stored samples, with a few minutes left for late ones.

`shadow_report` counts the alerts that a set of rules would have raised. They need not be
false: the equipment may have had a fault, which the version in service should then show too.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from pmp.alerting import AlertRuleSpec, alerts_raised_between, rule_shape
from pmp.core import Database, enqueue
from pmp.modelling import FalseAlertEstimate, count_on, list_shadow_versions
from pmp.scoring.rescore import RescoreRequest, rescore_period
from pmp.scoring.series import score_store
from pmp.scoring.store import RUNNING

SHADOW_JOB = "scoring.shadow"
SHADOW_EVERY = timedelta(hours=1)
SHADOW_DELAY = timedelta(minutes=10)  # for late samples
MAX_SHADOW = timedelta(days=30)
SHADOW_DAYS = 7  # of scored cycles, before the result says much (as for the hold-out)


def queue_shadow(session: Session) -> int:
    """Queue the scoring of each version in shadow; returns how many."""
    versions = list_shadow_versions(session)
    for v in versions:
        enqueue(session, SHADOW_JOB, {"version_id": v.version_id}, max_attempts=1)
    return len(versions)


def score_shadow(database: Database, version_id: int, now: datetime) -> int:
    """Score what the version has not been scored on yet; returns the cycles added,
    none if it is no longer in shadow."""
    with database.session() as session:
        version = {v.version_id: v for v in list_shadow_versions(session)}.get(version_id)
        if version is None:
            return 0
        last = score_store(session, shadow=True).latest_cycle(version_id, None, False)
    start = version.since
    if last is not None:
        start = max(start, last + timedelta(seconds=version.cycle_s))
    end = min(now - SHADOW_DELAY, version.since + MAX_SHADOW)
    if end <= start:
        return 0
    request = RescoreRequest(version_id, start, end)
    return rescore_period(database, request, only_missing=True, shadow=True).cycles


def make_shadow_handler(
    database: Database, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The worker's handler for shadow jobs."""

    def handle(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"cycles": score_shadow(database, int(payload["version_id"]), clock())}

    return handle


@dataclass(frozen=True)
class ShadowReport:
    """What a version did in shadow, judged by the rules it is to be deployed with."""

    start: datetime
    end: datetime
    cycles: int
    running: int  # scored; the others were outside the operating mode, without data, ...
    result: FalseAlertEstimate  # the alerts the rules would have raised
    in_service_alerts: int  # raised by the model's version in service meanwhile

    @property
    def long_enough(self) -> bool:
        return self.result.holdout_days >= SHADOW_DAYS


def shadow_report(
    session: Session,
    model_id: int,
    version_id: int,
    cycle_s: int,
    rules: Sequence[AlertRuleSpec],
) -> ShadowReport | None:
    """None before the version has a shadow score."""
    judged = [r for r in rules if r.enabled]
    tags = [r.tag_id for r in judged if r.tag_id is not None]
    times, status, di, z = score_store(session, shadow=True).evaluated(model_id, version_id, tags)
    if not times:
        return None
    running = sum(1 for s in status if s == RUNNING)
    end = times[-1] + timedelta(seconds=cycle_s)
    return ShadowReport(
        start=times[0],
        end=end,
        cycles=len(times),
        running=running,
        result=count_on(di, z, [rule_shape(r) for r in judged], running * cycle_s / 86_400),
        in_service_alerts=alerts_raised_between(session, model_id, times[0], end),
    )
