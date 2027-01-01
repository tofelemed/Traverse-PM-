"""Which sources make the alerts poor to work with (the monitoring of ISA-18.2): those that
alert most, those that come and go, and the alerts that stand.

A source is one rule of one model: its Deviation Index, or one of its sensors. Only the
severity Alert counts: a warning is on the watch list and asks nobody to respond.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from pmp.alerting.domain import RuleKind
from pmp.alerting.engine import AlertState, Severity, Trigger
from pmp.alerting.models import Alert, AlertEvent

# The limits are fixed, so that the figures of two plants, or of two months, compare.
RETURNS = 3  # a source comes and goes once its alert returned this often within RETURN_WINDOW
RETURN_WINDOW = timedelta(hours=24)
STANDING_AFTER = timedelta(days=7)  # active for longer: nobody works on it, or it is no alert

_ACTIVATED = (Trigger.RAISE.value, Trigger.ESCALATE.value)


@dataclass(frozen=True)
class AlertSource:
    """`alert_id`: its latest alert of those counted."""

    model_id: int
    kind: RuleKind
    tag_id: int | None
    alert_id: int


@dataclass(frozen=True)
class FrequentSource(AlertSource):
    count: int
    last_at: datetime


@dataclass(frozen=True)
class ReturningSource(AlertSource):
    returns: int  # the most within RETURN_WINDOW
    last_at: datetime  # the last return of so many


@dataclass(frozen=True)
class StandingAlert(AlertSource):
    since: datetime
    state: AlertState


def frequent_sources(
    session: Session, model_ids: Collection[int], start: datetime, end: datetime
) -> list[FrequentSource]:
    """The sources of the alerts raised in [start, end), the one with the most first."""
    count, last_at = func.count(), func.max(Alert.raised_at)
    latest = func.array_agg(aggregate_order_by(Alert.id, Alert.raised_at.desc()))
    rows = session.execute(
        select(Alert.model_id, Alert.kind, Alert.tag_id, latest[1], count, last_at)
        .where(
            Alert.model_id.in_(sorted(model_ids)),
            Alert.severity == Severity.ALERT.value,
            Alert.raised_at >= start,
            Alert.raised_at < end,
        )
        .group_by(Alert.model_id, Alert.kind, Alert.tag_id)
        .order_by(count.desc(), last_at.desc())
    )
    return [FrequentSource(m, RuleKind(kind), tag, i, n, at) for m, kind, tag, i, n, at in rows]


# An alert nobody acknowledged returns as the same alert, and an acknowledged one as a new
# alert: both leave an entry in the history of the alert when they return.
_RETURNING = text(
    """
    WITH active AS (
        SELECT a.model_id, a.kind, a.tag_id, e.alert_id, e.ts,
               count(*) OVER (
                   PARTITION BY a.model_id, a.kind, a.tag_id ORDER BY e.ts
                   RANGE BETWEEN :within PRECEDING AND CURRENT ROW
               ) - 1 AS returns
        FROM alert_event e JOIN alert a ON a.id = e.alert_id
        WHERE e.ts >= :before AND e.ts < :end AND e.severity = :alert
          AND e.action = ANY(:activated) AND a.model_id = ANY(:model_ids)
    )
    SELECT model_id, kind, tag_id, (array_agg(alert_id ORDER BY ts DESC))[1],
           max(returns) AS most, max(ts) AS last_at
    FROM active WHERE returns >= :returns AND ts >= :start
    GROUP BY model_id, kind, tag_id
    ORDER BY most DESC, last_at DESC
    """
)


def returning_sources(
    session: Session, model_ids: Collection[int], start: datetime, end: datetime
) -> list[ReturningSource]:
    """The sources whose alert came and went in [start, end), the restless first."""
    rows = session.execute(
        _RETURNING,
        {
            "within": RETURN_WINDOW,
            "before": start - RETURN_WINDOW,
            "start": start,
            "end": end,
            "alert": Severity.ALERT.value,
            "activated": list(_ACTIVATED),
            "model_ids": sorted(model_ids),
            "returns": RETURNS,
        },
    )
    return [ReturningSource(m, RuleKind(kind), tag, i, n, at) for m, kind, tag, i, n, at in rows]


def standing_alerts(
    session: Session, model_ids: Collection[int], now: datetime
) -> list[StandingAlert]:
    """The alerts active for longer than STANDING_AFTER at `now`, the oldest first. A shelved
    one stands as well: shelving hides an alert and does not end it."""
    since = func.max(AlertEvent.ts)
    rows = session.execute(
        select(Alert.model_id, Alert.kind, Alert.tag_id, Alert.id, since, Alert.state)
        .join(AlertEvent, AlertEvent.alert_id == Alert.id)
        .where(
            Alert.model_id.in_(sorted(model_ids)),
            Alert.condition_active,
            Alert.severity == Severity.ALERT.value,
            Alert.state.not_in((AlertState.NORMAL.value, AlertState.OUT_OF_SERVICE.value)),
            AlertEvent.severity == Severity.ALERT.value,
            AlertEvent.action.in_(_ACTIVATED),
        )
        .group_by(Alert.id)
        .having(since < now - STANDING_AFTER)
        .order_by(since)
    )
    return [
        StandingAlert(m, RuleKind(kind), tag, i, at, AlertState(state))
        for m, kind, tag, i, at, state in rows
    ]
