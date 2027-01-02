"""Data retention (NFR-DATA-01, ARC §6.3, plan 5.4).

Raw time series (samples, scores, sensor outputs) are kept for `raw_months` (default 24,
PMP_RETENTION_MONTHS) and the hourly aggregates for `aggregate_months` (default 60). An
administrator can change both (ARC §9.2: retention); the worker applies them once a day.

Time series are deleted in IoTDB, everything else in PostgreSQL.
"""

from __future__ import annotations

import calendar
import logging
import shutil
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import BigInteger, DateTime, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from pmp.core.access import Permission, authorize
from pmp.core.audit import Actor, audit_change
from pmp.core.db import Base
from pmp.core.timeseries import TimeSeriesStore, series_of

logger = logging.getLogger(__name__)
RETENTION_JOB = "retention"
DEFAULT_AGGREGATE_MONTHS = 60
RUN_EVERY = timedelta(days=1)
_SERIES = 500  # series named in one statement


@dataclass(frozen=True)
class RetainedTable:
    """A raw time series and its hourly roll-up: branches under PMP's database in IoTDB,
    named by the module that owns them (ARC §4: core never names another module's storage;
    plan 6.7)."""

    raw: str
    hourly: str
    counted: str  # a measurement every raw row has


@dataclass(frozen=True)
class RetainedRecords:
    """Rows of one kind of record, named by the module that owns them: removed once the
    timestamp column is older than the kind's period (and `condition` holds, for example
    only closed alerts). The rows of `children`, as (table, column with the ID), go first.
    `remove_with` is a function of the database that removes them, for a table the application
    may not delete from."""

    kind: str
    table: str
    ts_column: str
    condition: str = ""
    children: tuple[tuple[str, str], ...] = ()
    remove_with: str = ""


@dataclass(frozen=True)
class RetainedFiles:
    """Files of one kind in a directory, removed by age (uploaded history files)."""

    kind: str
    directory: Path


@dataclass(frozen=True)
class RetainedFolders:
    """A directory with a folder for each row of a table, named by its ID: removed once the
    row is gone, so with the run after the one that removed it."""

    directory: Path
    table: str


@dataclass(frozen=True)
class KeptPeriod:
    """A time series still in use for [start, end): the clean-up leaves that period, in the
    raw branch and its roll-up, however old it is."""

    raw: str  # RetainedTable.raw
    series: str  # the device under it
    start: datetime
    end: datetime


def _nothing(_: Session) -> Sequence[KeptPeriod]:
    return ()


@dataclass(frozen=True)
class RetentionPlan:
    """Everything the clean-up looks after, gathered from the modules that own it."""

    tables: Sequence[RetainedTable] = ()  # raw samples and their roll-ups
    scores: Sequence[RetainedTable] = ()  # scores and sensor outputs and their roll-ups
    records: Sequence[RetainedRecords] = ()
    files: Sequence[RetainedFiles] = ()
    folders: Sequence[RetainedFolders] = ()
    kept: Callable[[Session], Sequence[KeptPeriod]] = _nothing


@dataclass(frozen=True)
class Period:
    kind: str
    label: str
    default_days: int
    min_days: int
    unit: str  # how the screen shows it: "days" or "years"
    note: str


YEAR = 365
MONTH = 30.44  # days
_NOTE_RAW = "1-minute values per tag; the training data of models in service stays"
_NOTE_ALERTS = "ISA-18.2 record keeping; only closed alerts are removed"
_NOTE_CASES = "Only closed and cancelled cases; they feed the failure-mode library"
PERIODS: tuple[Period, ...] = (
    Period("raw", "Raw samples", 730, 90, "days", _NOTE_RAW),
    Period("hourly", "Hourly roll-ups", 5 * YEAR, YEAR, "years", "Min, max, mean and count"),
    Period(
        "scores", "Scores and sensor outputs", 2 * YEAR, 400, "years", "Re-scoring replaces rows"
    ),
    Period("forecasts", "Forecasts", 400, 90, "days", ""),
    Period("alerts", "Alerts and their history", 7 * YEAR, 3 * YEAR, "years", _NOTE_ALERTS),
    Period("cases", "Cases, attachments and snapshots", 10 * YEAR, 5 * YEAR, "years", _NOTE_CASES),
    Period("loops", "Control-loop results and instrument conditions", 730, 90, "days", ""),
    Period("uploads", "Uploaded history files", 90, 30, "days", "Imported samples stay stored"),
    Period("notifications", "Notification log", 180, 30, "days", ""),
    Period("rejects", "Reject log", 30, 7, "days", "Refused samples and messages"),
    Period("work", "Finished jobs, backup log and ended sessions", 90, 30, "days", ""),
    Period("audit", "Audit log", 10 * YEAR, 7 * YEAR, "years", "Cannot be edited or removed early"),
)
PERIOD = {p.kind: p for p in PERIODS}


class RetentionError(ValueError):
    """A retention setting that is not allowed."""


class RetentionPolicyRow(Base):
    __tablename__ = "retention_policy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    raw_months: Mapped[int] = mapped_column(Integer)
    aggregate_months: Mapped[int] = mapped_column(Integer)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[str | None] = mapped_column(Text)
    last_removed: Mapped[int | None] = mapped_column(BigInteger)
    periods: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


@dataclass(frozen=True)
class RetentionPolicy:
    raw_months: int
    aggregate_months: int
    last_run_at: datetime | None
    last_result: str | None
    days: dict[str, int] = field(default_factory=dict)  # every kind in PERIODS
    last_removed: int | None = None


def _days(row: RetentionPolicyRow) -> dict[str, int]:
    """Days per kind: what was set, else raw and hourly from the months, else the default."""
    stored = dict(row.periods or {})
    out = {p.kind: int(stored.get(p.kind, p.default_days)) for p in PERIODS}
    if "raw" not in stored:
        out["raw"] = round(row.raw_months * MONTH)
    if "hourly" not in stored:
        out["hourly"] = round(row.aggregate_months * MONTH)
    if "scores" not in stored:
        out["scores"] = max(out["raw"], PERIOD["scores"].min_days)
    return out


def _row(session: Session, default_raw_months: int) -> RetentionPolicyRow:
    row = session.get(RetentionPolicyRow, 1)
    if row is None:
        row = RetentionPolicyRow(
            id=1,
            raw_months=default_raw_months,
            aggregate_months=max(DEFAULT_AGGREGATE_MONTHS, default_raw_months),
        )
        session.add(row)
        session.flush()
    return row


def _view(row: RetentionPolicyRow) -> RetentionPolicy:
    return RetentionPolicy(
        row.raw_months,
        row.aggregate_months,
        row.last_run_at,
        row.last_result,
        _days(row),
        row.last_removed,
    )


def set_retention_days(
    session: Session,
    actor: Actor,
    days: dict[str, int],
    default_raw_months: int = 24,
) -> RetentionPolicy:
    """Administrators only. Each kind is kept at least its minimum; roll-ups at least as
    long as raw samples. Shortening a period deletes data at the next run."""
    authorize(actor, Permission.ADMINISTRATION, what="retention")
    row = _row(session, default_raw_months)
    current = _days(row)
    unknown = sorted(set(days) - set(PERIOD))
    if unknown:
        raise RetentionError(f"Unknown kind of data: {', '.join(unknown)}")
    new = {**current, **{k: int(v) for k, v in days.items()}}
    for kind, value in new.items():
        p = PERIOD[kind]
        if value < p.min_days:
            raise RetentionError(f"{p.label} are kept at least {p.min_days} days")
    if new["hourly"] < new["raw"]:
        raise RetentionError("Hourly roll-ups are kept at least as long as raw samples")
    before = {"days": current}
    row.periods = new
    row.raw_months = max(1, round(new["raw"] / MONTH))
    row.aggregate_months = max(row.raw_months, round(new["hourly"] / MONTH))
    row.updated_at = func.now()
    audit_change(
        session,
        actor,
        entity="retention_policy",
        entity_id=1,
        action="update",
        before=before,
        after={"days": new},
    )
    return _view(row)


def retention_sizes(
    session: Session,
    tables: Sequence[RetainedTable],
    scores: Sequence[RetainedTable],
    records: Sequence[RetainedRecords],
    files: Sequence[RetainedFiles],
) -> tuple[dict[str, int | None], int, int | None]:
    """Bytes stored per kind, the database size and the approximate number of raw samples.
    A size is None when it cannot be measured: IoTDB does not tell the size of a branch."""

    def size(name: str) -> int | None:
        found = session.execute(
            text(
                "SELECT CASE WHEN to_regclass(:t) IS NULL THEN NULL "
                "ELSE pg_total_relation_size(to_regclass(:t)) END"
            ),
            {"t": name},
        ).scalar_one()
        return None if found is None else int(found)

    def total(values: Sequence[int | None]) -> int | None:
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    out: dict[str, int | None] = {"raw": None, "hourly": None, "scores": None}
    for kind in {r.kind for r in records}:
        out[kind] = total([size(r.table) for r in records if r.kind == kind])
    for f in files:
        out[f.kind] = (
            sum(p.stat().st_size for p in f.directory.iterdir() if p.is_file())
            if f.directory.is_dir()
            else 0
        )
    database = int(
        session.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
    )
    store = series_of(session)
    raw_rows = 0
    for t in tables:
        counts = store.query(
            f"select count({t.counted}) from {store.database}.{t.raw}.** align by device"
        ).columns.get(f"count({t.counted})", [])
        raw_rows += sum(int(n) for n in counts)
    return out, database, raw_rows


def get_retention(session: Session, default_raw_months: int = 24) -> RetentionPolicy:
    return _view(_row(session, default_raw_months))


def set_retention(
    session: Session,
    actor: Actor,
    *,
    raw_months: int,
    aggregate_months: int,
    default_raw_months: int = 24,
) -> RetentionPolicy:
    """Raw samples and roll-ups in months: the same periods as `set_retention_days`."""
    days = {"raw": round(raw_months * MONTH), "hourly": round(aggregate_months * MONTH)}
    return set_retention_days(session, actor, days, default_raw_months)


def months_before(now: datetime, months: int) -> datetime:
    """`now` moved back by whole calendar months (the day clamped to the month's end)."""
    year, month0 = divmod(now.year * 12 + now.month - 1 - months, 12)
    day = min(now.day, calendar.monthrange(year, month0 + 1)[1])
    return now.replace(year=year, month=month0 + 1, day=day)


def _delete_before(
    store: TimeSeriesStore, branch: str, cutoff: datetime, kept: Sequence[KeptPeriod]
) -> int:
    """Delete a branch's rows before `cutoff`, except the kept periods. Returns how many
    series keep older rows."""
    root, limit = f"{store.database}.{branch}", store.tick_after(cutoff)
    spans: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for k in kept:
        if k.start < cutoff:
            spans[k.series].append((store.tick_after(k.start), store.tick_after(k.end)))
    if not spans:
        store.execute(f"delete from {root}.** where time < {limit}")
        return 0
    devices = store.query(f"show devices {root}.*").columns.get("Device", [])
    names = {str(d).rsplit(".", 1)[1] for d in devices}
    rest = sorted(names - set(spans))
    for i in range(0, len(rest), _SERIES):
        paths = ", ".join(f"{root}.{name}.*" for name in rest[i : i + _SERIES])
        store.execute(f"delete from {paths} where time < {limit}")
    for name in sorted(names & set(spans)):
        low: int | None = None
        for start, end in [*sorted(spans[name]), (limit, limit)]:
            stop = min(start, limit)
            if low is None or low < stop:
                after = "" if low is None else f"time >= {low} and "
                store.execute(f"delete from {root}.{name}.* where {after}time < {stop}")
            low = end if low is None else max(low, end)
    return len(names & set(spans))


def _remove_folders(session: Session, folders: RetainedFolders) -> int:
    """The folders of rows that an earlier run removed, and committed."""
    if not folders.directory.is_dir():
        return 0
    there = {int(p.name): p for p in folders.directory.iterdir() if p.name.isdigit()}
    known = session.scalars(
        text(f'SELECT id FROM "{folders.table}" WHERE id = ANY(:ids)'), {"ids": list(there)}
    ).all()
    gone = there.keys() - set(known)
    for i in gone:
        shutil.rmtree(there[i], ignore_errors=True)
    return len(gone)


def apply_retention(
    session: Session,
    now: datetime,
    default_raw_months: int,
    tables: Sequence[RetainedTable],
    *,
    scores: Sequence[RetainedTable] = (),
    records: Sequence[RetainedRecords] = (),
    files: Sequence[RetainedFiles] = (),
    folders: Sequence[RetainedFolders] = (),
    kept: Sequence[KeptPeriod] = (),
) -> str:
    """Remove what is older than its period: raw samples and their roll-ups (`tables`),
    scores and sensor outputs (`scores`), records of other kinds and uploaded files.
    The `kept` periods of samples stay. Returns a summary; the number of rows and files
    removed is stored with it."""
    row = _row(session, default_raw_months)
    days = _days(row)
    cutoff = {kind: now - timedelta(days=d) for kind, d in days.items()}
    removed: list[str] = []
    still: list[str] = []
    count = 0
    store = series_of(session)
    for table, raw in [*((t, "raw") for t in tables), *((t, "scores") for t in scores)]:
        for name, kind in ((table.raw, raw), (table.hourly, "hourly")):
            in_use = _delete_before(
                store, name, cutoff[kind], [k for k in kept if k.raw == table.raw]
            )
            if in_use:
                still.append(f"{name}: {in_use} series")
        removed.append(table.raw)
    for folder in folders:
        count += _remove_folders(session, folder)
    for rec in records:
        where = f"{rec.ts_column} < :cutoff" + (f" AND ({rec.condition})" if rec.condition else "")
        at = {"cutoff": cutoff[rec.kind]}
        for child, column in rec.children:
            session.execute(
                text(
                    f'DELETE FROM "{child}" WHERE {column} IN '
                    f'(SELECT id FROM "{rec.table}" WHERE {where})'
                ),
                at,
            )
        if rec.remove_with:
            n = int(session.scalar(text(f"SELECT {rec.remove_with}(:cutoff)"), at) or 0)
        else:
            result = session.execute(text(f'DELETE FROM "{rec.table}" WHERE {where}'), at)
            n = int(result.rowcount)  # type: ignore[attr-defined]
        count += n
        if n:
            removed.append(f"{rec.table}: {n} rows")
    for f in files:
        if not f.directory.is_dir():
            continue
        limit = cutoff[f.kind].timestamp()
        old = [p for p in f.directory.iterdir() if p.is_file() and p.stat().st_mtime < limit]
        for path in old:
            path.unlink(missing_ok=True)
        count += len(old)
        if old:
            removed.append(f"{f.kind}: {len(old)} files")
    summary = (
        f"raw before {cutoff['raw']:%Y-%m-%d}, roll-ups before {cutoff['hourly']:%Y-%m-%d}: "
        + (", ".join(removed) or "nothing to remove")
        + (f"; older data still in use kept ({', '.join(still)})" if still else "")
    )
    row.last_run_at, row.last_result, row.last_removed = now, summary, count
    logger.info("Retention applied: %s", summary)
    return summary


def retention_due(session: Session, now: datetime) -> bool:
    """Also when the last run lies in the future: the clock was ahead then."""
    row = session.get(RetentionPolicyRow, 1)
    return row is None or row.last_run_at is None or abs(now - row.last_run_at) >= RUN_EVERY
