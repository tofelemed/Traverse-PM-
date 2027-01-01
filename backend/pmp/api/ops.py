"""Monitoring (plan 9.1, ARC §10.3, NFR-REL-03).

GET /metrics               Prometheus text format. Not authenticated: the reverse proxy
                           does not pass it on, so only the internal network (a Prometheus
                           next to the stack) reaches it at web:8000/metrics.
GET /api/v1/ops/alerts     the built-in operational alerts, for administrators: the time-series
                           store away, a source stale, refused or with a wrong clock, a
                           scoring cycle over half its length, the scheduler silent or
                           ahead of time, a job waiting over 10 minutes, a failed or overdue
                           backup.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Collection, Iterable, Iterator
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

import pmp
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.core import (
    SCORING_STATE,
    Permission,
    TimeSeriesError,
    authorize,
    last_backup,
    read_state,
    series_of,
)
from pmp.ingestion import SourceHealth, refusal_text, server_now, source_health
from pmp.modelling import list_active_versions
from pmp.notifications import undelivered
from pmp.registry import sources_in_outage
from pmp.scoring import OVERRUN_SHARE, get_runtime_statuses

logger = logging.getLogger(__name__)
router = APIRouter(tags=["operations"])
User = Annotated[SignedIn, Depends(signed_in)]

JOB_WAIT = timedelta(minutes=10)  # ARC §10.3
BACKUP_DUE = timedelta(hours=26)  # nightly, with two hours' slack
SCHEDULER_SILENT = timedelta(minutes=10)

CLOCK_AHEAD = timedelta(minutes=2)
JOB_FAILED_WINDOW = timedelta(hours=24)
MAIL_FAILED_WINDOW = timedelta(hours=24)

Kind = Literal[
    "store_away",
    "source_stale",
    "source_refused",
    "source_clock",
    "server_clock",
    "cycle_overrun",
    "scheduler_silent",
    "job_queue",
    "job_failed",
    "mail_failed",
    "backup_failed",
]


class OpsAlert(BaseModel):
    kind: Kind
    severity: Literal["warning", "critical"]
    text: str
    since: datetime | None
    link: str | None


def _minutes(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"


def _queue(session: Session, now: datetime) -> tuple[int, datetime | None]:
    count, oldest = session.execute(
        text(
            "SELECT count(*), min(created_at) FROM job "
            "WHERE status = 'queued' AND run_after <= :now"
        ),
        {"now": now},
    ).one()
    return int(count), oldest


def _sources(session: Session, now: datetime) -> list[SourceHealth] | None:
    """None while the time-series store cannot be read. What PostgreSQL knows is still shown
    then: that is when it is needed. The store is only asked if it is there: counting the
    samples of every tag for it took half a second with 5,000 tags, once a minute for every
    page an administrator has open."""
    try:
        series_of(session).check()
        return source_health(session, now, rates=False)
    except TimeSeriesError as error:
        logger.warning("The time-series store cannot be read: %s", error)
        return None


def _source_alerts(
    sources: list[SourceHealth], now: datetime, in_outage: Collection[str]
) -> Iterator[OpsAlert]:
    link = "/system/ingestion"
    for s in sources:
        if s.refused_since is not None:
            yield OpsAlert(
                kind="source_refused",
                severity="critical",
                text=f"Every sample of source {s.source} has been refused for "
                f"{_minutes(now - s.refused_since)} ({refusal_text(s.refused_reason)}).",
                since=s.refused_since,
                link=link,
            )
        elif s.stale and s.source in in_outage:
            continue  # its sensors are all on equipment in a planned outage
        elif s.stale and s.last_received_at is not None:
            yield OpsAlert(
                kind="source_stale",
                severity="critical",
                text=f"Source {s.source} has sent nothing for "
                f"{_minutes(now - s.last_received_at)}.",
                since=s.last_received_at,
                link=link,
            )
        elif s.skewed and s.skew_s is not None:
            side = "behind" if s.skew_s > 0 else "ahead of"
            yield OpsAlert(
                kind="source_clock",
                severity="warning",
                text=f"The newest sample of source {s.source} is {abs(s.skew_s):.0f} s {side} "
                "the server time: check the gateway clock.",
                since=None,
                link=link,
            )


def operational_alerts(session: Session, now: datetime) -> list[OpsAlert]:
    alerts: list[OpsAlert] = []
    sources = _sources(session, now)
    if sources is None:
        alerts.append(
            OpsAlert(
                kind="store_away",
                severity="critical",
                text="The time-series store cannot be read. Scoring waits until it is back.",
                since=None,
                link=None,
            )
        )
    else:
        alerts.extend(_source_alerts(sources, now, sources_in_outage(session, now)))
    scoring = read_state(session, SCORING_STATE)
    deployed = [v for v in list_active_versions(session) if v.status.value == "Deployed"]
    if scoring is not None:
        duration = float(scoring.data.get("duration_s", 0))
        cycle_s = int(scoring.data.get("cycle_s", 60))
        silent = now - scoring.updated_at
        if -silent > CLOCK_AHEAD:
            alerts.append(
                OpsAlert(
                    kind="server_clock",
                    severity="critical",
                    text=f"The last scoring cycle is {_minutes(-silent)} in the future: check "
                    "the clocks of the servers.",
                    since=None,
                    link=None,
                )
            )
        elif deployed and silent > max(SCHEDULER_SILENT, timedelta(seconds=3 * cycle_s)):
            alerts.append(
                OpsAlert(
                    kind="scheduler_silent",
                    severity="critical",
                    text=f"No scoring cycle for {_minutes(silent)}: is the worker running?",
                    since=scoring.updated_at,
                    link=None,
                )
            )
        elif duration > OVERRUN_SHARE * cycle_s:
            alerts.append(
                OpsAlert(
                    kind="cycle_overrun",
                    severity="warning",
                    text=f"The last scoring cycle took {duration:.0f} s, over half of the "
                    f"{cycle_s} s cycle.",
                    since=scoring.updated_at,
                    link=None,
                )
            )
    waiting, oldest = _queue(session, now)
    if oldest is not None and now - oldest > JOB_WAIT:
        alerts.append(
            OpsAlert(
                kind="job_queue",
                severity="warning",
                text=f"{waiting} job{'s' if waiting != 1 else ''} waiting, the oldest for "
                f"{_minutes(now - oldest)}: is the worker running?",
                since=oldest,
                link=None,
            )
        )
    failures = session.execute(
        text(
            "SELECT type, last_error, finished_at, count(*) OVER () AS total FROM job "
            "WHERE status = 'failed' AND finished_at > :since "
            "ORDER BY finished_at DESC LIMIT 1"
        ),
        {"since": now - JOB_FAILED_WINDOW},
    ).one_or_none()
    if failures is not None:
        last, failed = failures, int(failures.total)
        alerts.append(
            OpsAlert(
                kind="job_failed",
                severity="warning",
                text=f"{failed} background job{'s' if failed != 1 else ''} failed in the last "
                f"24 h; the latest ({last.type.replace('_', ' ')}): "
                f"{last.last_error or 'no reason recorded'}",
                since=last.finished_at,
                link=None,
            )
        )
    stuck, oldest_mail, reason = undelivered(session, now - MAIL_FAILED_WINDOW)
    if stuck:
        alerts.append(
            OpsAlert(
                kind="mail_failed",
                severity="critical",
                text=f"{stuck} e-mail{'s' if stuck != 1 else ''} of the last 24 h could not be "
                f"sent: {reason or 'no reason recorded'}",
                since=oldest_mail,
                link="/admin?tab=notification-log",
            )
        )
    backup = last_backup(session)
    if backup is not None and backup.status == "failed":
        alerts.append(
            OpsAlert(
                kind="backup_failed",
                severity="critical",
                text=f"The backup at {backup.started_at:%Y-%m-%d %H:%M} UTC failed: "
                f"{backup.error or 'no reason recorded'}",
                since=backup.started_at,
                link=None,
            )
        )
    elif backup is not None:
        succeeded = session.execute(
            text("SELECT max(finished_at) FROM backup_run WHERE status = 'succeeded'")
        ).scalar_one()
        if succeeded is not None and now - succeeded > BACKUP_DUE:
            alerts.append(
                OpsAlert(
                    kind="backup_failed",
                    severity="critical",
                    text=f"No successful backup for {_minutes(now - succeeded)}: "
                    "is the backup service running?",
                    since=succeeded,
                    link=None,
                )
            )
    return alerts


@router.get(
    "/api/v1/ops/alerts",
    response_model=list[OpsAlert],
    summary="Operational alerts (administrators, ARC §10.3)",
)
def get_ops_alerts(request: Request, user: User) -> list[OpsAlert]:
    authorize(user.actor, Permission.ADMINISTRATION, what="operational alerts")
    with database_of(request).session() as session:
        return operational_alerts(session, server_now(session))


# ------------------------------------------------------------------ Prometheus


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _metric(
    lines: list[str],
    name: str,
    kind: str,
    help_text: str,
    samples: Iterable[tuple[dict[str, str], float]],
) -> None:
    lines.append(f"# HELP {name} {help_text}")
    lines.append(f"# TYPE {name} {kind}")
    for labels, value in samples:
        label = ",".join(f'{k}="{_escape(v)}"' for k, v in labels.items())
        lines.append(f"{name}{{{label}}} {value:g}" if label else f"{name} {value:g}")


def metrics_text(session: Session, now: datetime, sse_clients: int) -> str:
    lines: list[str] = []
    _metric(
        lines,
        "pmp_build_info",
        "gauge",
        "Always 1; the labels name the release and the commit that run.",
        [({"version": pmp.__version__, "revision": pmp.REVISION}, 1.0)],
    )
    known = _sources(session, now)
    _metric(
        lines,
        "pmp_time_series_store_up",
        "gauge",
        "1 while the time-series store can be read.",
        [({}, float(known is not None))],
    )
    sources = known or []
    _metric(
        lines,
        "pmp_ingest_samples_accepted_total",
        "counter",
        "Samples accepted per gateway source.",
        (({"source": s.source}, s.accepted_total) for s in sources),
    )
    _metric(
        lines,
        "pmp_ingest_samples_rejected_total",
        "counter",
        "Samples rejected per gateway source.",
        (({"source": s.source}, s.rejected_total) for s in sources),
    )
    _metric(
        lines,
        "pmp_ingest_source_stale",
        "gauge",
        "1 while a source has sent nothing for over 2 scan intervals.",
        (({"source": s.source}, float(s.stale)) for s in sources),
    )
    _metric(
        lines,
        "pmp_ingest_source_refused",
        "gauge",
        "1 while every sample of a source is refused.",
        (({"source": s.source}, float(s.refused_since is not None)) for s in sources),
    )
    scoring = read_state(session, SCORING_STATE)
    if scoring is not None:
        _metric(
            lines,
            "pmp_scoring_cycle_duration_seconds",
            "gauge",
            "How long the scheduler's last scoring pass took.",
            [({}, float(scoring.data.get("duration_s", 0)))],
        )
        _metric(
            lines,
            "pmp_scoring_last_cycle_timestamp_seconds",
            "gauge",
            "When the scheduler last scored (Unix time).",
            [({}, scoring.updated_at.timestamp())],
        )
    statuses = Counter(s.status.value for s in get_runtime_statuses(session))
    _metric(
        lines,
        "pmp_models",
        "gauge",
        "Models by runtime status.",
        (({"status": status}, count) for status, count in sorted(statuses.items())),
    )
    waiting, oldest = _queue(session, now)
    _metric(lines, "pmp_jobs_queued", "gauge", "Jobs waiting to run.", [({}, waiting)])
    _metric(
        lines,
        "pmp_job_queue_oldest_seconds",
        "gauge",
        "Age of the oldest waiting job (0 when none).",
        [({}, (now - oldest).total_seconds() if oldest else 0.0)],
    )
    _metric(
        lines,
        "pmp_sse_clients",
        "gauge",
        "Open live-event streams in this web process.",
        [({}, sse_clients)],
    )
    failed = session.execute(
        text("SELECT count(*) FROM notification_log WHERE status = 'failed'")
    ).scalar_one()
    _metric(
        lines,
        "pmp_notifications_failed_total",
        "counter",
        "E-mails given up after their retries.",
        [({}, failed)],
    )
    backup = last_backup(session)
    succeeded = session.execute(
        text("SELECT max(finished_at) FROM backup_run WHERE status = 'succeeded'")
    ).scalar_one()
    _metric(
        lines,
        "pmp_backup_last_success_timestamp_seconds",
        "gauge",
        "When the last backup succeeded (Unix time; 0 if never).",
        [({}, succeeded.timestamp() if succeeded else 0.0)],
    )
    _metric(
        lines,
        "pmp_backup_last_failed",
        "gauge",
        "1 if the latest backup failed.",
        [({}, float(backup is not None and backup.status == "failed"))],
    )
    return "\n".join(lines) + "\n"


@router.get(
    "/metrics",
    response_class=PlainTextResponse,
    summary="Prometheus metrics (internal network only: the proxy does not pass it on)",
)
def get_metrics(request: Request) -> PlainTextResponse:
    hub = getattr(request.app.state, "event_hub", None)
    with database_of(request).session() as session:
        body = metrics_text(session, server_now(session), hub.clients() if hub else 0)
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4; charset=utf-8")
