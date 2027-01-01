"""Store what the plant's applications report, and work out what holds now.

Rules that protect against a false "good":

- An instrument without active flags is good only if its state is complete, can be read, was
  confirmed recently (3 scan intervals) and its diagnostic system is there. Otherwise its
  condition is unknown, and the last known flags are shown as such. An application that reports
  only changes cannot confirm: its last report is shown with its time and `changes_only`.
- Messages come at least once and sometimes late: an older one never replaces a newer state.
- A loop window that could not be judged is shown as not assessed, never as healthy.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, delete, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pmp.core import Actor, Permission, audit_change, authorize
from pmp.loops.messages import (
    EpisodeClosed,
    EpisodeOpened,
    HealthChanged,
    InstrumentChange,
    InstrumentState,
    LoopResult,
    SourceAvailability,
    parse,
)
from pmp.loops.models import ConditionRow, InstrumentRow, LinkRow, LoopResultRow, SourceRow
from pmp.registry import get_asset_by_id, list_tags

logger = logging.getLogger(__name__)

WINDOW = "12h"  # the results are also published for 24 h
PURPOSES = {"LIVE": False, "BACKFILL": True}  # the others are trials of the producer
LOOP_STALE = timedelta(hours=3)  # results come every hour
INTERVALS_VALID = 3
DEFAULT_INTERVAL_S = 86400.0
PRIORITY = "FCSM"  # NE 107: failure, function check, out of specification, maintenance required
_FIGURES = (
    "auto_pct",
    "manual_pct",
    "completeness",
    "bad_quality_pct",
    "saturation_pct",
    "rmse",
    "oce",
    "op_travel",
    "reversals_per_hour",
    "acf_regularity",
    "validated_period_s",
    "triangularity",
)


class LoopError(ValueError):
    """A link cannot be made."""


class Outcome(StrEnum):
    STORED = "stored"
    OLDER = "older"  # a duplicate, or older than what is known
    IGNORED = "ignored"  # another window or purpose than PMP keeps


class InstrumentStatus(StrEnum):
    GOOD = "Good"
    FAILURE = "Failure"
    FUNCTION_CHECK = "Function check"
    OUT_OF_SPECIFICATION = "Out of specification"
    MAINTENANCE_REQUIRED = "Maintenance required"
    UNKNOWN = "Unknown"


_STATUS = {
    "F": InstrumentStatus.FAILURE,
    "C": InstrumentStatus.FUNCTION_CHECK,
    "S": InstrumentStatus.OUT_OF_SPECIFICATION,
    "M": InstrumentStatus.MAINTENANCE_REQUIRED,
}


@dataclass(frozen=True, order=True)
class LoopKey:
    site: str
    loop_id: str


@dataclass(frozen=True, order=True)
class InstrumentKey:
    site: str
    device_id: str


@dataclass(frozen=True)
class LoopResultView:
    window_start: datetime
    window_end: datetime
    recalculated: bool
    diagnosis: str
    severity: str
    confidence: float
    grade: str
    control_mode: str | None
    stiction_state: str | None
    stiction_score: float | None
    recommendation: str
    figures: dict[str, float | None]
    limits: list[str]  # known limits of the evidence, such as NO_VP


@dataclass(frozen=True)
class LoopView:
    key: LoopKey
    valve_id: str | None
    stale: bool
    results: list[LoopResultView]  # oldest first; the last one is the current verdict


@dataclass(frozen=True)
class ConditionView:
    status: InstrumentStatus
    source: str
    code: str
    message: str
    cause: str
    remedy: str
    measurement_impact: str
    severity: int | None
    confidence_pct: float | None
    started_at: datetime
    ended_at: datetime | None


@dataclass(frozen=True)
class InstrumentView:
    key: InstrumentKey
    tag_name: str | None
    status: InstrumentStatus
    last_known: InstrumentStatus
    why_unknown: str | None
    verified_at: datetime
    changes_only: bool  # `verified_at` is then the time of its last report
    loops: list[tuple[str, str]]  # loop, signal role
    conditions: list[ConditionView]  # active ones first, then the newest


@dataclass(frozen=True)
class Links:
    loops: frozenset[LoopKey] = frozenset()
    instruments: frozenset[InstrumentKey] = frozenset()


# ------------------------------------------------------------------ storing


def handle_message(
    session: Session,
    topic: str,
    payload: bytes | str,
    now: datetime,
    *,
    site: str | None = None,
) -> Outcome:
    """Store one message, in the caller's transaction. `site`: of a message that names none.
    MessageError: it cannot be used."""
    site, message = parse(topic, payload, site)
    if isinstance(message, LoopResult):
        return _store_result(session, site, message, now)
    if isinstance(message, InstrumentState):
        return _store_state(session, site, message, now)
    if isinstance(message, InstrumentChange):
        return _store_change(session, site, message, now)
    return _store_source(session, site, message)


def _store_result(session: Session, site: str, m: LoopResult, now: datetime) -> Outcome:
    end = m.window_end
    if m.window_kind != WINDOW or m.purpose not in PURPOSES or end.minute or end.second:
        return Outcome.IGNORED
    if not m.understood:
        logger.warning("Loop %s: unknown diagnosis %r", m.loop_id, m.diagnosis[:100])
    stiction = m.hypotheses.get("STICTION") if m.judged else None
    values: dict[str, Any] = {
        "window_start": m.window_start,
        "recalculated": PURPOSES[m.purpose],
        "diagnosis": m.diagnosis[:100],
        "severity": m.severity[:20],
        "confidence": m.confidence,
        "grade": m.grade,
        "control_mode": m.control_mode,
        "stiction_state": stiction.state[:20] if stiction else None,
        "stiction_score": stiction.score if stiction else None,
        "recommendation": m.recommendation,
        "valve_id": m.pmp_ext.valve_id,
        "detail": {
            "figures": {name: getattr(m, name) for name in _FIGURES},
            "limits": m.observability_flags,
            "version": m.calculation_version,
        },
        "received_at": now,
    }
    stored = session.execute(
        insert(LoopResultRow)
        .values(site=site, loop_id=m.loop_id, window_end=end, **values)
        .on_conflict_do_update(
            index_elements=["site", "loop_id", "window_end"],
            set_=values,
            # a recalculated result stays; a live one comes again with late samples
            where=or_(LoopResultRow.recalculated.is_(False), values["recalculated"]),
        )
        .returning(LoopResultRow.loop_id)
    ).one_or_none()
    return Outcome.STORED if stored else Outcome.OLDER


def _store_state(session: Session, site: str, m: InstrumentState, now: datetime) -> Outcome:
    row = session.get(InstrumentRow, (site, m.device_id), with_for_update=True)
    if row is not None and not row.changes_only:
        same = row.producer_id == m.producer_id
        newer = (
            (m.producer_epoch, m.sequence) > (row.producer_epoch, row.sequence)
            if same
            else m.verified_at > row.verified_at
        )
        if not newer:
            return Outcome.OLDER
    elif row is None:
        row = InstrumentRow(site=site, device_id=m.device_id, flags=[], loop_links=[])
        session.add(row)
    row.changes_only = False
    row.source_id, row.producer_id = m.source_id, m.producer_id
    row.producer_epoch, row.sequence = m.producer_epoch, m.sequence
    row.complete, row.collection_state = m.state_complete, m.state.collection_state
    row.measurement_impact = m.state.measurement_impact[:20]
    row.native_status = m.state.native_status
    row.observed_at, row.verified_at = m.observed_at, m.verified_at
    row.scan_interval_s, row.received_at = m.scan_interval_s, now
    if m.pmp_ext.tag_name:
        row.tag_name = m.pmp_ext.tag_name[:200]
    if m.pmp_ext.loop_links is not None:
        row.loop_links = [link.model_dump() for link in m.pmp_ext.loop_links]
    if m.state_complete:  # otherwise the last known flags stay
        row.flags = sorted(set(m.state.active_flags), key=PRIORITY.index)
    session.flush()
    _store_conditions(session, site, m)
    return Outcome.STORED


def _store_conditions(session: Session, site: str, m: InstrumentState) -> None:
    extra = {d.diagnostic_id: d for d in m.pmp_ext.diagnostics}
    for d in m.state.diagnostics:
        more = extra.get(d.diagnostic_id)
        values: dict[str, Any] = {
            "source": m.source_id,
            "flags": sorted(set(d.flags), key=PRIORITY.index),
            "code": d.native_code[:64],
            "message": d.message,
            "cause": d.cause,
            "remedy": d.remedy,
            "measurement_impact": d.measurement_impact[:20],
            "severity": more.severity if more else None,
            "confidence_pct": more.confidence_pct if more else None,
            "started_at": d.first_observed_at,
            "ended_at": None,
            "close_reason": "",
        }
        session.execute(
            insert(ConditionRow)
            .values(site=site, device_id=m.device_id, diagnostic_id=d.diagnostic_id, **values)
            .on_conflict_do_update(
                index_elements=["site", "device_id", "diagnostic_id"], set_=values
            )
        )
    cleared = {c.diagnostic_id: c for c in m.pmp_ext.cleared}
    active = {d.diagnostic_id for d in m.state.diagnostics}
    for row in _open(session, site, m.device_id):
        ended = cleared.get(row.diagnostic_id)
        if row.diagnostic_id in active or not (m.state_complete or ended):
            continue
        row.ended_at = max(ended.ended_at if ended else m.observed_at, row.started_at)
        row.close_reason = ended.close_reason[:40] if ended else ""


def _store_change(session: Session, site: str, m: InstrumentChange, now: datetime) -> Outcome:
    """The messages of one instrument come on three topics, so in any order: each is placed by
    the time it speaks of, and an end holds whether or not its beginning has arrived."""
    row = session.get(InstrumentRow, (site, m.device_id), with_for_update=True)
    if row is not None and not row.changes_only:
        return Outcome.IGNORED  # the whole state of this instrument is reported
    newest = row is None or m.at >= row.observed_at
    if isinstance(m, EpisodeOpened):
        # What a newer report found good, or another condition, has ended by then.
        ended = None if newest or row is None or row.flags else row.observed_at
        changed = _open_episode(session, site, m, ended)
    elif isinstance(m, EpisodeClosed):
        changed = _close_episode(session, site, m)
    else:
        changed = newest
        if newest and not m.flags:
            _end_open(session, site, m.device_id, m.at)
    flags = m.flags if isinstance(m, HealthChanged) else _open_flags(session, site, m.device_id)
    if row is None:
        row = InstrumentRow(site=site, device_id=m.device_id, flags=[], loop_links=[])
        row.changes_only, row.complete, row.collection_state = True, True, "VERIFIED"
        row.producer_id, row.producer_epoch, row.sequence = "", 0, 0
        row.measurement_impact, row.native_status, row.source_id = "UNKNOWN", "", ""
        session.add(row)
    if m.tag_name and (newest or not row.tag_name):
        row.tag_name = m.tag_name[:200]
    if not newest:
        return Outcome.STORED if changed else Outcome.OLDER
    row.flags = flags
    row.source_id = m.source_system[:128] or row.source_id
    row.observed_at = row.verified_at = m.at
    row.received_at = now
    session.flush()
    return Outcome.STORED


def _open_episode(session: Session, site: str, m: EpisodeOpened, ended: datetime | None) -> bool:
    key = (site, m.device_id, m.episode_id)
    row = session.get(ConditionRow, key)
    if row is not None and row.flags:
        return False  # delivered twice
    if ended is None:
        # The application holds one condition per source: a new one replaces the old.
        _end_open(session, site, m.device_id, m.started_at, m.source_system)
    if row is None:
        row = ConditionRow(site=site, device_id=m.device_id, diagnostic_id=m.episode_id)
        row.ended_at, row.close_reason = ended, ""
        session.add(row)
    row.source, row.flags = m.source_system[:128], [m.ne107_category]
    row.code, row.message = m.fault_code[:64], m.fault_message
    row.cause, row.remedy = m.fault_cause, m.fault_remedy
    row.measurement_impact, row.severity = "UNKNOWN", m.severity
    row.started_at = m.started_at
    session.flush()
    return True


def _close_episode(session: Session, site: str, m: EpisodeClosed) -> bool:
    row = session.get(ConditionRow, (site, m.device_id, m.episode_id))
    if row is None:
        row = ConditionRow(site=site, device_id=m.device_id, diagnostic_id=m.episode_id)
        row.source, row.flags, row.code = m.source_system[:128], [], ""
        row.message = row.cause = row.remedy = ""
        row.measurement_impact = "UNKNOWN"
        row.started_at = m.ended_at - timedelta(seconds=m.duration_seconds)
        session.add(row)
    elif row.ended_at == m.ended_at and row.close_reason == m.close_reason[:40]:
        return False
    row.ended_at, row.close_reason = max(m.ended_at, row.started_at), m.close_reason[:40]
    session.flush()
    return True


def _end_open(
    session: Session, site: str, device_id: str, at: datetime, source: str | None = None
) -> None:
    """End what began before; the exact end replaces this one when it is reported."""
    for row in _open(session, site, device_id):
        if row.started_at <= at and source in (None, row.source):
            row.ended_at = at
    session.flush()


def _open(session: Session, site: str, device_id: str) -> Sequence[ConditionRow]:
    return session.scalars(
        select(ConditionRow).where(
            ConditionRow.site == site,
            ConditionRow.device_id == device_id,
            ConditionRow.ended_at.is_(None),
        )
    ).all()


def _open_flags(session: Session, site: str, device_id: str) -> list[str]:
    flags = {flag for row in _open(session, site, device_id) for flag in row.flags}
    return sorted(flags, key=PRIORITY.index)


def _store_source(session: Session, site: str, m: SourceAvailability) -> Outcome:
    row = session.get(SourceRow, (site, m.source_id), with_for_update=True)
    # A last will was written when the producer connected: its own time may be old, so an
    # equal epoch is enough to accept OFFLINE.
    if row is not None:
        will = m.state == "OFFLINE" and m.producer_epoch == row.producer_epoch
        older = (m.producer_epoch, m.published_at) <= (row.producer_epoch, row.published_at)
        if older and not (will and row.state != "OFFLINE"):
            return Outcome.OLDER
    else:
        row = SourceRow(site=site, source_id=m.source_id)
        session.add(row)
    row.state, row.since = m.state, m.since
    row.producer_epoch, row.published_at = m.producer_epoch, m.published_at
    session.flush()
    return Outcome.STORED


# ------------------------------------------------------------------ links to equipment


def links_of(session: Session, asset_id: int) -> Links:
    rows = session.scalars(select(LinkRow).where(LinkRow.asset_id == asset_id)).all()
    return Links(
        frozenset(LoopKey(r.site, r.ref) for r in rows if r.kind == "loop"),
        frozenset(InstrumentKey(r.site, r.ref) for r in rows if r.kind == "instrument"),
    )


def set_links(session: Session, actor: Actor, asset_id: int, links: Links) -> None:
    """Replace the equipment's loops and its instruments that belong to no loop."""
    asset = get_asset_by_id(session, asset_id)
    authorize(actor, Permission.REGISTRY, asset.path, what="link control loops")
    before = links_of(session, asset_id)
    if unknown := (links.loops - before.loops) - set(known_loops(session)):
        raise LoopError(f"No result has arrived for the loop {min(unknown).loop_id}")
    if missing := (links.instruments - before.instruments) - set(known_instruments(session)):
        raise LoopError(f"No state has arrived for the instrument {min(missing).device_id}")
    session.execute(delete(LinkRow).where(LinkRow.asset_id == asset_id))
    session.add_all(
        [
            *(
                LinkRow(asset_id=asset_id, kind="loop", site=x.site, ref=x.loop_id)
                for x in links.loops
            ),
            *(
                LinkRow(asset_id=asset_id, kind="instrument", site=x.site, ref=x.device_id)
                for x in links.instruments
            ),
        ]
    )
    session.flush()
    if before != links:
        audit_change(
            session,
            actor,
            entity="asset",
            entity_id=asset_id,
            action="link_loops",
            before=_audited(before),
            after=_audited(links),
        )


def _audited(links: Links) -> dict[str, object]:
    return {
        "loops": [f"{x.site}/{x.loop_id}" for x in sorted(links.loops)],
        "instruments": [f"{x.site}/{x.device_id}" for x in sorted(links.instruments)],
    }


def known_loops(session: Session) -> dict[LoopKey, str | None]:
    """Every loop that has reported, with its valve."""
    rows = session.execute(
        select(LoopResultRow.site, LoopResultRow.loop_id, func.max(LoopResultRow.valve_id))
        .group_by(LoopResultRow.site, LoopResultRow.loop_id)
        .order_by(LoopResultRow.site, LoopResultRow.loop_id)
    )
    return {LoopKey(site, loop): valve for site, loop, valve in rows}


def known_instruments(session: Session) -> dict[InstrumentKey, str | None]:
    rows = session.execute(
        select(InstrumentRow.site, InstrumentRow.device_id, InstrumentRow.tag_name).order_by(
            InstrumentRow.site, InstrumentRow.tag_name, InstrumentRow.device_id
        )
    )
    return {InstrumentKey(site, device): tag for site, device, tag in rows}


def suggested_loops(session: Session, asset_id: int) -> set[LoopKey]:
    """Loops that name this equipment as their valve, or whose controller has a tag on it."""
    asset = get_asset_by_id(session, asset_id)
    names = {_plain(asset.code)}
    names |= {_plain(t.source_name.rsplit(".", 1)[0]) for t in list_tags(session, asset.code)}
    return {
        key
        for key, valve in known_loops(session).items()
        if _plain(key.loop_id) in names or (valve and _plain(valve) in names)
    }


def suggested_instruments(session: Session, loops: Collection[LoopKey]) -> set[InstrumentKey]:
    """Instruments whose tag has the loop's first letter and number (ISA-5.1): FT-1001 and
    FV-1001 of FIC-1001. A suggestion only: a user confirms it."""
    wanted = {(key.site, _loop_number(key.loop_id)) for key in loops}
    return {
        key
        for key, tag in known_instruments(session).items()
        if tag and (number := _loop_number(tag)) and (key.site, number) in wanted
    }


def _loop_number(tag: str) -> tuple[str, str] | None:
    found = re.fullmatch(r"([A-Z])[A-Z]*([0-9]+[A-Z]?)", _plain(tag))
    return (found[1], found[2]) if found else None


def _plain(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())


# ------------------------------------------------------------------ what holds now


def list_loops(
    session: Session, keys: Collection[LoopKey], since: datetime, now: datetime
) -> list[LoopView]:
    """The loops with their results since then; the newest result always, however old."""
    out = []
    for key in sorted(keys):
        mine = select(LoopResultRow).where(
            LoopResultRow.site == key.site, LoopResultRow.loop_id == key.loop_id
        )
        newest = session.scalars(mine.order_by(LoopResultRow.window_end.desc()).limit(1)).first()
        if newest is None:
            out.append(LoopView(key, None, True, []))
            continue
        rows = session.scalars(
            mine.where(LoopResultRow.window_end >= since).order_by(LoopResultRow.window_end)
        ).all()
        stale = now - newest.window_end > LOOP_STALE
        out.append(LoopView(key, newest.valve_id, stale, [_result(r) for r in rows or [newest]]))
    return out


def _result(r: LoopResultRow) -> LoopResultView:
    return LoopResultView(
        window_start=r.window_start,
        window_end=r.window_end,
        recalculated=r.recalculated,
        diagnosis=r.diagnosis,
        severity=r.severity,
        confidence=r.confidence,
        grade=r.grade,
        control_mode=r.control_mode,
        stiction_state=r.stiction_state,
        stiction_score=r.stiction_score,
        recommendation=r.recommendation,
        figures=r.detail["figures"],
        limits=r.detail["limits"],
    )


def list_instruments(
    session: Session, links: Links, since: datetime, now: datetime
) -> list[InstrumentView]:
    """The linked instruments and those of the linked loops."""
    wanted: list[ColumnElement[bool]] = [
        (InstrumentRow.site == key.site)
        & InstrumentRow.loop_links.contains([{"loop_id": key.loop_id}])
        for key in links.loops
    ]
    if links.instruments:
        pairs = [(k.site, k.device_id) for k in links.instruments]
        wanted.append(tuple_(InstrumentRow.site, InstrumentRow.device_id).in_(pairs))
    if not wanted:
        return []
    rows = session.scalars(
        select(InstrumentRow)
        .where(or_(*wanted))
        .order_by(InstrumentRow.tag_name, InstrumentRow.device_id)
    ).all()
    conditions = _conditions(session, rows, since)
    offline = {
        (s.site, s.source_id): s
        for s in session.scalars(select(SourceRow).where(SourceRow.state == "OFFLINE"))
    }
    return [
        _instrument(
            r, conditions.get((r.site, r.device_id), []), offline.get((r.site, r.source_id)), now
        )
        for r in rows
    ]


def _conditions(
    session: Session, rows: Sequence[InstrumentRow], since: datetime
) -> dict[tuple[str, str], list[ConditionRow]]:
    found: dict[tuple[str, str], list[ConditionRow]] = {}
    pairs = [(r.site, r.device_id) for r in rows]
    if pairs:
        for c in session.scalars(
            select(ConditionRow)
            .where(
                tuple_(ConditionRow.site, ConditionRow.device_id).in_(pairs),
                func.cardinality(ConditionRow.flags) > 0,
                or_(ConditionRow.ended_at.is_(None), ConditionRow.ended_at >= since),
            )
            .order_by(ConditionRow.ended_at.desc().nulls_first(), ConditionRow.started_at.desc())
        ):
            found.setdefault((c.site, c.device_id), []).append(c)
    return found


def _status(flags: Iterable[str]) -> InstrumentStatus:
    first = min(flags, key=PRIORITY.index, default=None)
    return _STATUS[first] if first else InstrumentStatus.GOOD


def _instrument(
    r: InstrumentRow, conditions: Sequence[ConditionRow], offline: SourceRow | None, now: datetime
) -> InstrumentView:
    valid = timedelta(seconds=INTERVALS_VALID * (r.scan_interval_s or DEFAULT_INTERVAL_S))
    why = None
    if r.changes_only:
        pass
    elif offline is not None:
        why = "The diagnostic system is offline"
    elif not r.complete or r.collection_state != "VERIFIED":
        why = "The instrument cannot be read"
    elif now - r.verified_at > valid:
        why = "Its state has not been confirmed recently"
    last_known = _status(r.flags)
    return InstrumentView(
        key=InstrumentKey(r.site, r.device_id),
        tag_name=r.tag_name,
        status=InstrumentStatus.UNKNOWN if why else last_known,
        last_known=last_known,
        why_unknown=why,
        verified_at=r.verified_at,
        changes_only=r.changes_only,
        loops=[(x["loop_id"], x.get("signal_role", "")) for x in r.loop_links],
        conditions=[
            ConditionView(
                status=_status(c.flags),
                source=c.source,
                code=c.code,
                message=c.message,
                cause=c.cause,
                remedy=c.remedy,
                measurement_impact=c.measurement_impact,
                severity=c.severity,
                confidence_pct=c.confidence_pct,
                started_at=c.started_at,
                ended_at=c.ended_at,
            )
            for c in conditions
        ],
    )
