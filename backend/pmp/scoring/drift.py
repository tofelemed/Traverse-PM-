"""Drift of the models in service (plan step 7): once a day, whether each still fits its
machine, and a request to retrain it when it does not.

Over the last week of cycles in the operating mode, a model has drifted when

- a fifth or more of them were outside the trained duty, and so not scored: it no longer
  watches the machine; or
- a fifth or more were outside the duty or the training envelope; or
- its median Deviation Index is above what only 5 % of its validation period reached: what is
  normal has moved since the training.

A fault can cause all three, so every request asks to rule one out first. The last two count
only when the model raised no alert, since that is already being looked into. An alert that
only a limit beside the model holds, such as a vibration zone, does not count: it stands for as
long as the machine is rough. Nothing is retrained by itself: a model trained on a developing
fault would learn it as normal.

One request is open per model at a time, and none follows for 30 days after an engineer has
closed one.
"""

from __future__ import annotations

import logging
import statistics
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from pmp.alerting import alerts_raised_between, open_alerts_by_model
from pmp.core import Actor, Database, enqueue, read_state, record_state
from pmp.modelling import (
    ActiveVersion,
    ReviewAction,
    ReviewSource,
    VersionStatus,
    get_model_by_id,
    list_active_versions,
    list_reviews,
    request_review,
)
from pmp.scoring.runtime import OUTSIDE_DUTY
from pmp.scoring.series import score_store
from pmp.scoring.store import RUNNING

logger = logging.getLogger(__name__)

DRIFT_JOB = "scoring.drift"
DRIFT_STATE = "drift_check"
DRIFT_EVERY = timedelta(days=1)
WINDOW = timedelta(days=7)
MIN_JUDGED = timedelta(days=3)  # of cycles in the operating mode, before anything is said
UNFAMILIAR_SHARE = 0.20
QUIET = timedelta(days=30)


_RULE_OUT = (
    "First rule out a fault that develops slowly. If the equipment is healthy, retrain on a "
    "recent period."
)


@dataclass(frozen=True)
class Drift:
    judged: int  # cycles in the operating mode
    outside_duty: float  # share of them, not scored
    outside_envelope: float  # share of them, scored
    median_di: float | None  # of the others
    normal_di: float | None  # P95 of the validation period; None: trained before it was kept

    def reason(self, alerted: bool) -> str | None:
        """Why the model should be retrained, or None."""
        if self.outside_duty >= UNFAMILIAR_SHARE:
            return (
                f"In the last 7 days the equipment ran outside the trained duty for "
                f"{self.outside_duty:.0%} of its running time, and was not scored then. First rule "
                "out a fault that causes it. If the equipment is healthy, add a period at these "
                "conditions to the training data and retrain."
            )
        if alerted:
            return None
        unfamiliar = self.outside_duty + self.outside_envelope
        if unfamiliar >= UNFAMILIAR_SHARE:
            return (
                f"In the last 7 days {unfamiliar:.0%} of the running time was at conditions the "
                f"model was not trained on, without an alert. {_RULE_OUT}"
            )
        median, normal = self.median_di, self.normal_di
        if median is not None and normal is not None and median > normal:
            return (
                f"In the last 7 days the median Deviation Index was {median:.1f} %, above "
                f"the {normal:.1f} % that only one cycle in twenty reached in validation, "
                f"without an alert. {_RULE_OUT}"
            )
        return None


def measure_drift(session: Session, version: ActiveVersion, now: datetime) -> Drift | None:
    """None with too few cycles in the operating mode to say anything."""
    rows = score_store(session).conditions(version.model_id, version.version_id, now - WINDOW, now)
    familiar: list[float] = []
    duty = envelope = 0
    for status, reason, outside, di in rows:
        if status != RUNNING:
            duty += (reason or "").startswith(OUTSIDE_DUTY)
        elif outside:
            envelope += 1
        elif di is not None:
            familiar.append(di)
    judged = len(familiar) + duty + envelope
    if judged * version.cycle_s < MIN_JUDGED.total_seconds():
        return None
    model = get_model_by_id(session, version.model_id)
    metrics = next(v.metrics for v in model.versions if v.id == version.version_id) or {}
    normal = ((metrics.get("validation") or {}).get("di_percentiles") or {}).get("P95")
    return Drift(
        judged=judged,
        outside_duty=duty / judged,
        outside_envelope=envelope / judged,
        median_di=statistics.median(familiar) if familiar else None,
        normal_di=None if normal is None else float(normal),
    )


def _asked_lately(session: Session, model_id: int, now: datetime) -> bool:
    return any(
        r.source is ReviewSource.DRIFT and (r.resolved_at is None or now - r.resolved_at < QUIET)
        for r in list_reviews(session, model_id=model_id, open_only=False)
    )


def check_drift(database: Database, now: datetime) -> dict[str, int]:
    """Check every model in service and ask for the retraining of those that drifted."""
    with database.session() as session:
        versions = [v for v in list_active_versions(session) if v.status is VersionStatus.DEPLOYED]
        open_alerts = open_alerts_by_model(session, warnings=True, of_the_model=True)
    counts = {"checked": 0, "requested": 0, "failed": 0}
    for version in versions:
        try:
            with database.session() as session:
                if _asked_lately(session, version.model_id, now):
                    continue
                drift = measure_drift(session, version, now)
                if drift is None:
                    continue
                counts["checked"] += 1
                raised = alerts_raised_between(session, version.model_id, now - WINDOW, now)
                reason = drift.reason(bool(raised or open_alerts.get(version.model_id)))
                if reason is None:
                    continue
                request_review(
                    session,
                    Actor.system(),
                    version.model_id,
                    reason,
                    now=now,
                    action=ReviewAction.RETRAIN,
                    source=ReviewSource.DRIFT,
                    permission=None,
                )
                counts["requested"] += 1
                logger.warning("%s / %s has drifted: %s", version.asset_code, version.name, reason)
        except Exception:
            counts["failed"] += 1
            logger.exception("Drift check of %s / %s failed", version.asset_code, version.name)
    return counts


def queue_drift_check(session: Session, now: datetime) -> bool:
    """Queue the daily check if it is due. It is recorded when queued, so a leader that
    restarts does not queue it again."""
    last = read_state(session, DRIFT_STATE)
    if last is not None and abs(now - last.updated_at) < DRIFT_EVERY:
        return False
    record_state(session, DRIFT_STATE, {}, now)
    enqueue(session, DRIFT_JOB, {}, max_attempts=1)
    return True


def make_drift_handler(
    database: Database, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The worker's handler for the daily drift check."""

    def handle(_: Mapping[str, Any]) -> Mapping[str, Any]:
        return check_drift(database, clock())

    return handle
