"""Ingestion health (FR-ING-07, ARC §11 T-02, plan 8.7).

Per source: last received time, newest sample time, throughput, accepted and rejected
totals, a stale warning and a clock-skew warning; per tag: its newest sample.

* A source is stale when nothing has arrived for more than STALE_INTERVALS of its
  shortest tag scan interval (DEFAULT_INTERVAL_S if it has no registered tag), so a
  stopped feed shows, and is e-mailed, within 3 scan intervals (FR-ING-07).
* A source is refused when it does send, but for as long as that every sample of a
  registered tag has been refused: a gateway with a wrong clock, for example.
* Clock skew is receive time minus the newest sample time, warned above 60 s
  (ARC T-02): sample times come from the gateway's clock.
* A tag is stale on the same rule with its own interval; a tag that never sent is "never".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import Actor, Permission, authorize
from pmp.ingestion.domain import RejectReason
from pmp.ingestion.service import IngestSource
from pmp.ingestion.store import store_of
from pmp.registry import TagView, list_tags

STALE_INTERVALS = 2
_REFUSALS = {
    RejectReason.IN_FUTURE.value: "time stamps in the future: check the gateway clock",
    RejectReason.TOO_OLD.value: "time stamps too old: check the gateway clock",
    RejectReason.NO_VALUE.value: "samples without a value",
    RejectReason.CALCULATED.value: "its tags are calculated here and take no samples",
}


def refusal_text(reason: str | None) -> str:
    return _REFUSALS.get(reason or "", "see the reject log")


DEFAULT_INTERVAL_S = 60
MAX_SKEW_S = 60
THROUGHPUT_WINDOW = timedelta(minutes=5)


@dataclass(frozen=True)
class TagHealth:
    tag_id: int
    source: str
    source_name: str
    asset_code: str
    interval_s: int
    last_sample_ts: datetime | None
    stale: bool


@dataclass(frozen=True)
class SourceHealth:
    source: str
    last_received_at: datetime | None  # None: tags registered, nothing received yet
    last_sample_ts: datetime | None
    accepted_total: int
    rejected_total: int
    per_minute: float  # samples stored per minute over the last 5 minutes
    interval_s: int  # the shortest scan interval of its tags
    tags: int
    stale: bool
    skew_s: float | None  # receive time minus newest sample time
    skewed: bool
    refused_since: datetime | None = None  # sends, but nothing is accepted
    refused_reason: str | None = None

    @property
    def stale_after(self) -> timedelta:
        return timedelta(seconds=STALE_INTERVALS * self.interval_s)


@dataclass(frozen=True)
class IngestionHealth:
    checked_at: datetime
    sources: list[SourceHealth]
    tags: list[TagHealth]


def _is_stale(last: datetime | None, interval_s: int, now: datetime) -> bool:
    return last is None or now - last > timedelta(seconds=STALE_INTERVALS * interval_s)


def _per_minute(session: Session, tags: Sequence[TagView], now: datetime) -> dict[str, float]:
    counts = store_of(session).counts(now - THROUGHPUT_WINDOW, now)
    minutes = THROUGHPUT_WINDOW.total_seconds() / 60
    rates: dict[str, float] = {}
    for tag in tags:
        rates[tag.source] = rates.get(tag.source, 0.0) + counts.get(tag.id, 0) / minutes
    return rates


def _measured(tags: Sequence[TagView]) -> list[TagView]:
    """Without those PMP calculates: nothing sends them."""
    return [t for t in tags if not t.calculated]


def source_health(
    session: Session,
    now: datetime,
    *,
    rates: bool = True,
    tags: Sequence[TagView] | None = None,
) -> list[SourceHealth]:
    """Every source that has sent data or has registered tags, by name. No access check:
    the notifier calls it; people go through ingestion_health. Without `rates` the
    time-series store is not read; `tags` are the registered ones, if already at hand."""
    tags = _measured(list_tags(session) if tags is None else tags)
    intervals: dict[str, int] = {}
    counts: dict[str, int] = {}
    for tag in tags:
        intervals[tag.source] = min(intervals.get(tag.source, tag.interval_s), tag.interval_s)
        counts[tag.source] = counts.get(tag.source, 0) + 1
    rows = {r.source: r for r in session.scalars(select(IngestSource)).all()}
    per_minute = _per_minute(session, tags, now) if rates else {}
    out = []
    for source in sorted({*rows, *intervals}):
        row = rows.get(source)
        interval = intervals.get(source, DEFAULT_INTERVAL_S)
        received = row.last_received_at if row else None
        newest = row.last_sample_ts if row else None
        skew = (received - newest).total_seconds() if received and newest else None
        stale = _is_stale(received, interval, now)
        since = row.refused_since if row else None
        refused = since is not None and not stale and _is_stale(since, interval, now)
        out.append(
            SourceHealth(
                source=source,
                last_received_at=received,
                last_sample_ts=newest,
                accepted_total=row.accepted_total if row else 0,
                rejected_total=row.rejected_total if row else 0,
                per_minute=round(per_minute.get(source, 0.0), 1),
                interval_s=interval,
                tags=counts.get(source, 0),
                stale=stale,
                skew_s=skew,
                skewed=skew is not None and abs(skew) > MAX_SKEW_S,
                refused_since=since if refused else None,
                refused_reason=row.refused_reason if row and refused else None,
            )
        )
    return out


def ingestion_health(session: Session, actor: Actor, now: datetime) -> IngestionHealth:
    """The live-data screen (SCR-14): those who map tags and administrators."""
    authorize(actor, Permission.REGISTRY, what="ingestion health")
    tags = _measured(list_tags(session))
    last = store_of(session).newest_by_tag()
    tag_health = [
        TagHealth(
            tag_id=t.id,
            source=t.source,
            source_name=t.source_name,
            asset_code=t.asset_code,
            interval_s=t.interval_s,
            last_sample_ts=last.get(t.id),
            stale=_is_stale(last.get(t.id), t.interval_s, now),
        )
        for t in sorted(tags, key=lambda t: (t.source, t.source_name))
    ]
    return IngestionHealth(now, source_health(session, now, tags=tags), tag_health)
