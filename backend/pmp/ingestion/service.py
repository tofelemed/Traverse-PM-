"""Ingestion services (UC-01, FR-ING-01, -04, -05, -06, NFR-PERF-04, NFR-REL-01).

A batch is written before the caller commits (and the 202 response), and resending it is
harmless. Where the samples themselves are kept is pmp.ingestion.store's concern.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    SmallInteger,
    String,
    Text,
    delete,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from pmp.core import Actor, Base, Permission, audit_change, authorize
from pmp.ingestion.domain import (
    BatchIn,
    Quality,
    RejectReason,
    check_window,
    map_quality,
    to_utc,
)
from pmp.ingestion.store import LatestSamples, Mean, SampleRow, TagCoverage, store_of
from pmp.registry import (
    RegistryError,
    TagSpec,
    find_asset,
    get_tags,
    is_calculated_source,
    resolve_tag_ids,
    upsert_tag,
)


class UnmappedTag(Base):
    __tablename__ = "unmapped_tag"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(100))
    source_name: Mapped[str] = mapped_column(String(200))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    count: Mapped[int] = mapped_column(BigInteger)


class TagCoverageRow(Base):
    """How much is stored per tag, as last counted (TagCoverage)."""

    __tablename__ = "tag_coverage"

    tag_id: Mapped[int] = mapped_column(ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True)
    first_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    samples: Mapped[int] = mapped_column(BigInteger)
    gaps: Mapped[int] = mapped_column(Integer)


class IngestSource(Base):
    __tablename__ = "ingest_source"

    source: Mapped[str] = mapped_column(String(100), primary_key=True)
    last_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_sample_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_total: Mapped[int] = mapped_column(BigInteger)
    rejected_total: Mapped[int] = mapped_column(BigInteger)
    grace_s: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None: the default
    # Set while the source sends samples of registered tags and every one is refused.
    refused_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refused_reason: Mapped[str | None] = mapped_column(String(30))


class IngestMinute(Base):
    """Samples accepted in a minute. A day later the same minute takes its place."""

    __tablename__ = "ingest_minute"

    source: Mapped[str] = mapped_column(String(100), primary_key=True)
    slot: Mapped[int] = mapped_column(SmallInteger, primary_key=True)  # minute of the day, UTC
    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted: Mapped[int] = mapped_column(Integer)


class RejectLogRow(Base):
    """A sample or message ingestion refused, with the reason (nothing is dropped silently)."""

    __tablename__ = "reject_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(100))
    transport: Mapped[str] = mapped_column(String(10))
    tag: Mapped[str | None] = mapped_column(String(200))
    sample_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    value: Mapped[float | None] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(30))
    detail: Mapped[str | None] = mapped_column(Text)


class IngestTransportRow(Base):
    """The state of a subscribed transport (the MQTT broker), written by its subscriber."""

    __tablename__ = "ingest_transport"

    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(Text)
    connected: Mapped[bool] = mapped_column(Boolean, default=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


@dataclass(frozen=True)
class RejectView:
    received_at: datetime
    source: str
    transport: str
    tag: str | None
    sample_ts: datetime | None
    value: float | None
    reason: str
    detail: str | None


@dataclass(frozen=True)
class TransportView:
    name: str
    url: str
    topic: str
    connected: bool
    last_message_at: datetime | None
    last_error: str | None
    updated_at: datetime


def _storable(text: str, length: int) -> str:
    """PostgreSQL cannot store the character NUL, which a damaged message may hold."""
    return text.replace("\x00", "\ufffd")[:length]


def _plausible(ts: datetime | None) -> datetime | None:
    """Times of a broken clock that not every reader can handle are left out."""
    return ts if ts is not None and 1900 <= ts.year < 2200 else None


def log_rejection(
    session: Session,
    *,
    source: str,
    transport: str,
    reason: str,
    now: datetime,
    tag: str | None = None,
    sample_ts: datetime | None = None,
    value: float | None = None,
    detail: str | None = None,
) -> None:
    """Keep one refused sample or message in the reject log."""
    session.add(
        RejectLogRow(
            received_at=now,
            source=_storable(source, 100),
            transport=transport,
            tag=_storable(tag, 200) if tag else None,
            sample_ts=_plausible(sample_ts),
            value=value,
            reason=reason[:30],
            detail=_storable(detail, 500) if detail else None,
        )
    )


def list_rejections(session: Session, limit: int = 100) -> list[RejectView]:
    """The newest refusals first."""
    rows = session.scalars(
        select(RejectLogRow)
        .order_by(RejectLogRow.received_at.desc(), RejectLogRow.id.desc())
        .limit(limit)
    ).all()
    return [
        RejectView(
            r.received_at, r.source, r.transport, r.tag, r.sample_ts, r.value, r.reason, r.detail
        )
        for r in rows
    ]


def count_rejections(session: Session, since: datetime) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(RejectLogRow).where(RejectLogRow.received_at >= since)
        )
        or 0
    )


def set_transport_state(
    session: Session,
    name: str,
    *,
    url: str,
    topic: str,
    connected: bool,
    now: datetime,
    error: str | None = None,
    message_at: datetime | None = None,
) -> None:
    """Record the subscriber's connection state (one row per transport)."""
    row = session.get(IngestTransportRow, name)
    if row is None:
        row = IngestTransportRow(name=name, url=url, topic=topic)
        session.add(row)
    row.url, row.topic, row.connected, row.updated_at = url, topic, connected, now
    if error is not None or not connected:
        row.last_error = error
    if message_at is not None:
        row.last_message_at = message_at


def get_transport(session: Session, name: str) -> TransportView | None:
    row = session.get(IngestTransportRow, name)
    if row is None:
        return None
    return TransportView(
        row.name,
        row.url,
        row.topic,
        row.connected,
        row.last_message_at,
        row.last_error,
        row.updated_at,
    )


@dataclass(frozen=True)
class Rejection:
    index: int
    reason: RejectReason


@dataclass
class IngestResult:
    accepted: int = 0
    rejected: list[Rejection] = field(default_factory=list)

    def as_response(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "rejected": [{"index": r.index, "reason": r.reason.value} for r in self.rejected],
        }


@dataclass(frozen=True)
class UnmappedTagView:
    source: str
    source_name: str
    first_seen: datetime
    last_seen: datetime
    count: int


@dataclass(frozen=True)
class SourceStats:
    source: str
    last_received_at: datetime
    last_sample_ts: datetime | None
    accepted_total: int
    rejected_total: int


def ingest_batch(
    session: Session,
    batch: BatchIn,
    *,
    now: datetime,
    late_window: timedelta,
    transport: str = "rest",
) -> IngestResult:
    """Map, check and store one batch. A refused sample goes to the reject log; one of an
    unregistered tag is only counted, because its source sends it again every minute.
    Writes in the caller's transaction."""
    result = IngestResult()
    tag_ids = resolve_tag_ids(session, batch.source, (s.tag for s in batch.samples))
    rows: dict[tuple[int, datetime], SampleRow] = {}
    unmapped: Counter[str] = Counter()
    own = is_calculated_source(batch.source)  # PMP's own: no gateway may write there

    for index, sample in enumerate(batch.samples):
        tag_id = tag_ids.get(sample.tag)
        if tag_id is None and own:
            result.rejected.append(Rejection(index, RejectReason.CALCULATED))
            continue
        if tag_id is None:
            result.rejected.append(Rejection(index, RejectReason.UNREGISTERED_TAG))
            unmapped[sample.tag] += 1
            continue
        ts = to_utc(sample.ts)
        reason = check_window(ts, now, late_window)
        if reason is not None:
            result.rejected.append(Rejection(index, reason))
            continue
        if sample.v is None:
            result.rejected.append(Rejection(index, RejectReason.NO_VALUE))
            continue
        quality, code = map_quality(sample.q)
        # Same tag and timestamp twice in one batch: the later one wins, as on a resend.
        rows[(tag_id, ts)] = SampleRow(tag_id, ts, sample.v, quality, code)
        result.accepted += 1

    for rejection in result.rejected:
        if rejection.reason is RejectReason.UNREGISTERED_TAG:
            continue
        sample = batch.samples[rejection.index]
        log_rejection(
            session,
            source=batch.source,
            transport=transport,
            reason=rejection.reason.value,
            now=now,
            tag=sample.tag,
            sample_ts=to_utc(sample.ts),
            value=sample.v,
        )
    write_samples(session, rows.values())
    record_unmapped(session, batch.source, unmapped, now)
    _update_source_stats(session, batch.source, result, rows.values(), now)
    return result


# What is calculated from samples hears of every write, with the first and last time written
# of each tag, in the writer's transaction (pmp.calculated depends on this module).
type WriteListener = Callable[[Session, Mapping[int, tuple[datetime, datetime]]], None]
_write_listener: WriteListener | None = None


def set_write_listener(listener: WriteListener | None) -> None:
    global _write_listener
    _write_listener = listener


def announce_written(session: Session, spans: Mapping[int, tuple[datetime, datetime]]) -> None:
    if _write_listener is not None and spans:
        _write_listener(session, spans)


def write_samples(
    session: Session, rows: Iterable[SampleRow], *, overwrite: bool = True, announce: bool = True
) -> int:
    """Bulk upsert samples keyed on (tag_id, ts). Returns the number of rows staged.
    `announce=False`: the caller sees to what is calculated from them itself."""
    rows = list(rows)
    if rows:
        store_of(session).write(rows, overwrite=overwrite)
    if announce:
        spans: dict[int, tuple[datetime, datetime]] = {}
        for row in rows:
            low, high = spans.get(row.tag_id, (row.ts, row.ts))
            spans[row.tag_id] = min(low, row.ts), max(high, row.ts)
        announce_written(session, spans)
    return len(rows)


def replace_samples(
    session: Session, tag_id: int, start: datetime, end: datetime, rows: Sequence[SampleRow]
) -> None:
    """Make `rows` all there is of a calculated tag in [start, end): a time that no longer
    has a value loses the one it had."""
    store_of(session).replace(tag_id, start, end, rows)


def erase_samples(session: Session, tag_id: int, before: datetime | None = None) -> None:
    """Forget what was calculated of a tag, or what was before a time."""
    store_of(session).erase(tag_id, before)
    if before is None:
        session.execute(delete(TagCoverageRow).where(TagCoverageRow.tag_id == tag_id))


def first_sample_times(session: Session, tag_ids: Iterable[int]) -> dict[int, datetime]:
    """When each tag's stored samples begin; a tag without any is left out."""
    return store_of(session).first(sorted(set(tag_ids)))


def record_unmapped(session: Session, source: str, names: Counter[str], now: datetime) -> None:
    """Names that arrived without being registered, with how many samples each carried, for
    the unmapped-tags list on Live data and Tags and mapping."""
    for name, count in names.items():
        session.execute(
            text(
                "INSERT INTO unmapped_tag (source, source_name, first_seen, last_seen, count) "
                "VALUES (:source, :name, :now, :now, :count) "
                "ON CONFLICT (source, source_name) DO UPDATE "
                "SET last_seen = EXCLUDED.last_seen, count = unmapped_tag.count + EXCLUDED.count"
            ),
            {"source": source, "name": name, "now": now, "count": count},
        )


def _update_source_stats(
    session: Session,
    source: str,
    result: IngestResult,
    rows: Iterable[SampleRow],
    now: datetime,
) -> None:
    latest = max((r.ts for r in rows), default=None)
    refusals = Counter(
        r.reason.value for r in result.rejected if r.reason is not RejectReason.UNREGISTERED_TAG
    )
    refused = result.accepted == 0 and bool(refusals)
    minute = now.astimezone(UTC).replace(second=0, microsecond=0)
    session.execute(
        text(
            "WITH counted AS (INSERT INTO ingest_minute AS m (source, slot, minute, accepted) "
            "SELECT CAST(:source AS varchar), CAST(:slot AS smallint), "
            "CAST(:minute AS timestamptz), CAST(:accepted AS integer) WHERE :accepted > 0 "
            "ON CONFLICT (source, slot) DO UPDATE SET minute = EXCLUDED.minute, "
            "accepted = EXCLUDED.accepted + CASE WHEN m.minute = EXCLUDED.minute "
            "THEN m.accepted ELSE 0 END) "
            "INSERT INTO ingest_source "
            "(source, last_received_at, last_sample_ts, accepted_total, rejected_total, "
            "refused_since, refused_reason) "
            "VALUES (:source, :now, :latest, :accepted, :rejected, "
            "CAST(:refused_since AS timestamptz), :reason) "
            "ON CONFLICT (source) DO UPDATE SET "
            "last_received_at = EXCLUDED.last_received_at, "
            "last_sample_ts = GREATEST(ingest_source.last_sample_ts, EXCLUDED.last_sample_ts), "
            "accepted_total = ingest_source.accepted_total + EXCLUDED.accepted_total, "
            "rejected_total = ingest_source.rejected_total + EXCLUDED.rejected_total, "
            "refused_since = CASE WHEN EXCLUDED.accepted_total > 0 THEN NULL "
            "ELSE COALESCE(ingest_source.refused_since, EXCLUDED.refused_since) END, "
            "refused_reason = CASE WHEN EXCLUDED.accepted_total > 0 THEN NULL "
            "ELSE COALESCE(EXCLUDED.refused_reason, ingest_source.refused_reason) END"
        ),
        {
            "source": source,
            "now": now,
            "latest": latest,
            "accepted": result.accepted,
            "rejected": len(result.rejected),
            "refused_since": now if refused else None,
            "reason": refusals.most_common(1)[0][0] if refused else None,
            "minute": minute,
            "slot": minute.hour * 60 + minute.minute,
        },
    )


# ------------------------------------------------------------------ queries


def read_samples(
    session: Session, tag_id: int, start: datetime, end: datetime
) -> list[tuple[datetime, float, Quality]]:
    """Raw samples for one tag in [start, end), oldest first."""
    return store_of(session).read(tag_id, start, end)


def read_last_samples(
    session: Session, tag_id: int, at: datetime, limit: int
) -> list[tuple[datetime, float, Quality]]:
    """The latest `limit` samples for one tag at or before `at`, oldest first."""
    return store_of(session).last(tag_id, at, limit)


def read_last_samples_many(
    session: Session, tag_ids: Iterable[int], at: datetime, limit: int
) -> dict[int, list[tuple[datetime, float, Quality]]]:
    """The latest `limit` samples at or before `at` for many tags in one query, oldest
    first per tag (the scoring cycle reads thousands of tags)."""
    return store_of(session).last_many(sorted(set(tag_ids)), at, limit)


def read_last_samples_side_by_side(
    session: Session, tag_ids: Iterable[int], at: datetime, limit: int
) -> LatestSamples:
    """The same in arrays, for the rules of a scoring cycle."""
    return store_of(session).last_side_by_side(sorted(set(tag_ids)), at, limit)


def read_samples_many(
    session: Session, tag_ids: Iterable[int], after: datetime, until: datetime
) -> dict[int, list[tuple[datetime, float, Quality]]]:
    """Samples after `after` up to and including `until` per tag that has any there."""
    return store_of(session).after(sorted(set(tag_ids)), after, until)


def accepted_between(session: Session, start: datetime, end: datetime) -> dict[str, int]:
    """Samples accepted from each source in the minutes that begin in [start, end), at most a
    day back. Counted as they arrive: the time-series store takes a second for thousands of tags."""
    rows = session.execute(
        select(IngestMinute.source, func.sum(IngestMinute.accepted))
        .where(IngestMinute.minute >= start, IngestMinute.minute < end)
        .group_by(IngestMinute.source)
    )
    return {source: int(n) for source, n in rows}


def count_samples(session: Session, tag_ids: Iterable[int] | None = None) -> int:
    return store_of(session).total(None if tag_ids is None else list(tag_ids))


def list_unmapped_tags(session: Session, source: str | None = None) -> list[UnmappedTagView]:
    """Unknown tag names seen by ingestion that are still not registered (FR-ING-06)."""
    query = select(UnmappedTag).order_by(UnmappedTag.source, UnmappedTag.source_name)
    if source is not None:
        query = query.where(UnmappedTag.source == source)
    rows = session.scalars(query).all()
    registered: set[tuple[str, str]] = set()  # registered since (e.g. by an import)
    for name in {r.source for r in rows}:
        found = resolve_tag_ids(session, name, [r.source_name for r in rows if r.source == name])
        registered |= {(name, tag) for tag in found}
    return [
        UnmappedTagView(row.source, row.source_name, row.first_seen, row.last_seen, row.count)
        for row in rows
        if (row.source, row.source_name) not in registered
    ]


def tag_trend(
    session: Session, tag_id: int, start: datetime, end: datetime, points: int = 400
) -> list[tuple[datetime, float]]:
    """A tag's stored values between `start` and `end` as at most `points` means, read from
    the hourly roll-up (the model builder's period chart)."""
    hours = max(1, int((end - start).total_seconds() // 3600 // max(points, 1)) + 1)
    return store_of(session).trend(tag_id, start, end, hours)


def tag_means(
    session: Session, tag_ids: Sequence[int], start: datetime, end: datetime, step_s: int | None
) -> dict[int, list[Mean]]:
    """Several tags over one period, as (start, mean, samples) per step of `step_s` seconds
    without what is Bad. None: per whole hour from the roll-up, for a long period."""
    return store_of(session).means(tag_ids, start, end, step_s)


def has_history(session: Session, tag_id: int) -> bool:
    """Whether any sample of the tag is stored."""
    return tag_id in tags_with_history(session, [tag_id])


def tags_with_history(session: Session, tag_ids: Sequence[int]) -> set[int]:
    """The tags among `tag_ids` that have any sample stored."""
    return store_of(session).with_history(list(tag_ids)) if tag_ids else set()


def tag_coverage(session: Session, tag_ids: Collection[int]) -> list[TagCoverage]:
    """Stored data per tag, for the historical-data and register screens: as of the last
    `refresh_coverage`, and counted now for a tag that has sent its first data since."""
    kept = {
        r.tag_id: TagCoverage(r.tag_id, r.first_ts, r.last_ts, r.samples, r.gaps)
        for r in session.scalars(select(TagCoverageRow)).all()
    }
    new = sorted(set(tag_ids) - kept.keys())
    return [kept[t] for t in sorted(set(tag_ids) & kept.keys())] + store_of(session).coverage(new)


def refresh_coverage(session: Session) -> None:
    """Count again how much is stored per tag. The time grows with the history (seconds for
    years of it), so the worker does it, and not a page."""
    found = store_of(session).coverage()
    registered = {t.id for t in get_tags(session, [c.tag_id for c in found])}
    rows = [asdict(c) for c in found if c.tag_id in registered]
    session.execute(delete(TagCoverageRow).where(TagCoverageRow.tag_id.not_in(registered)))
    if rows:  # two workers may do this at once, in the same order
        new = insert(TagCoverageRow)
        fields = ("first_ts", "last_ts", "samples", "gaps")
        session.execute(
            new.on_conflict_do_update(
                index_elements=["tag_id"], set_={f: new.excluded[f] for f in fields}
            ),
            sorted(rows, key=lambda r: int(r["tag_id"])),
        )


def promote_unmapped_tag(
    session: Session, actor: Actor, spec: TagSpec, *, role_code: str | None = None
) -> None:
    """Register an unmapped tag (UC-03 2a). The registry validates and audits it. A name
    that is registered already is refused: promoting is not a way to move a tag."""
    target = find_asset(session, spec.asset_code)
    authorize(actor, Permission.REGISTRY, target.path if target else None, what="tags")
    if resolve_tag_ids(session, spec.source.strip(), [spec.source_name.strip()]):
        raise RegistryError(f"{spec.source_name} is registered already; change it on the tag")
    upsert_tag(session, actor, spec, role_code=role_code)
    session.execute(
        text("DELETE FROM unmapped_tag WHERE source = :source AND source_name = :name"),
        {"source": spec.source.strip(), "name": spec.source_name.strip()},
    )


def source_stats(session: Session, source: str) -> SourceStats | None:
    row = session.get(IngestSource, source)
    if row is None:
        return None
    return SourceStats(
        row.source,
        row.last_received_at,
        row.last_sample_ts,
        row.accepted_total,
        row.rejected_total,
    )


MAX_GRACE_S = 600
# What a worker has stored follows the clock. A time this far after the present one was stored
# while the clock was ahead; a longer grace of a source moves the present cycle back by less.
CLOCK_SLACK = timedelta(seconds=MAX_GRACE_S + 60)


class IngestError(Exception):
    """An ingestion setting that is not allowed; the message is for the user."""


def set_source_grace(session: Session, actor: Actor, source: str, grace_s: int | None) -> None:
    """How long scoring waits for a source's late samples (ARC §5.1); None: the default.
    Configuration, so an Administrator's change, audited. The source must have sent data."""
    authorize(actor, Permission.ADMINISTRATION, what="scoring grace of a source")
    if grace_s is not None and not 0 <= grace_s <= MAX_GRACE_S:
        raise IngestError(f"The grace is 0 to {MAX_GRACE_S} seconds")
    row = session.get(IngestSource, source)
    if row is None:
        raise IngestError(f"Source {source!r} has not sent any data yet")
    before = row.grace_s
    row.grace_s = grace_s
    audit_change(
        session,
        actor,
        entity="ingest_source",
        entity_id=source,
        action="set_grace",
        before={"grace_s": before},
        after={"grace_s": grace_s},
    )


def source_graces(session: Session) -> dict[str, int]:
    """The sources that have their own scoring grace."""
    rows = session.execute(
        select(IngestSource.source, IngestSource.grace_s).where(IngestSource.grace_s.is_not(None))
    ).all()
    return {str(source): int(grace) for source, grace in rows if grace is not None}


def newest_sample_time(session: Session) -> datetime | None:
    """The time of the latest sample of any tag."""
    return store_of(session).newest()


def server_now(session: Session) -> datetime:
    """The database clock, so all timestamps compare against one clock."""
    value: datetime | None = session.scalar(select(func.now()))
    assert value is not None
    return value
