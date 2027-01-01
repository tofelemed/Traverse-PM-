"""Score and sensor-output trends for the screens (FR-VIS-02, NFR-PERF-03, ARC ADR-06).

A trend over a long period is reduced in the database to at most `px` buckets (one per
pixel of chart width), each with the minimum and maximum of every series, so spikes stay
visible and the payload is proportional to the screen, not to the period. Periods shorter
than two days are returned raw (at most 2,880 cycles of one minute).

Series are columns (one list per value), which is compact and maps directly onto a chart.
Values that do not exist for a cycle (Health while Insufficient data, for example) are null.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from math import ceil

from sqlalchemy import text
from sqlalchemy.orm import Session

from pmp.scoring.series import score_store
from pmp.scoring.store import OUTPUT_SERIES, SCORE_SERIES

RAW_BELOW = timedelta(days=2)
HOURLY_ABOVE = timedelta(days=30)  # ARC §6.3: the hourly aggregates for longer trends
MAX_PX = 5000


class TrendError(ValueError):
    """A trend request that cannot be answered (bad period or resolution)."""


@dataclass(frozen=True)
class Trend:
    """`ts` are cycle times (raw) or bucket starts. With raw data `min` and `max` hold the
    same values."""

    start: datetime
    end: datetime
    raw: bool
    bucket_s: float | None
    ts: list[datetime] = field(default_factory=list)
    min: dict[str, list[float | None]] = field(default_factory=dict)
    max: dict[str, list[float | None]] = field(default_factory=dict)
    source: str = "raw"  # "raw": every cycle's values; "hourly": the hourly aggregates


def _check(start: datetime, end: datetime, px: int) -> None:
    if start.tzinfo is None or end.tzinfo is None:
        raise TrendError("Times need a time zone (ISO 8601 UTC)")
    if end <= start:
        raise TrendError("The end of the period must be after its start")
    if not 1 <= px <= MAX_PX:
        raise TrendError(f"px must be from 1 to {MAX_PX}")


def _bucket_s(start: datetime, end: datetime, px: int) -> float:
    """At least a second, and whole milliseconds, which both stores can count in."""
    return max(ceil((end - start).total_seconds() * 1000 / px) / 1000, 1.0)


def _build(
    start: datetime,
    end: datetime,
    raw: bool,
    bucket_s: float | None,
    series: Iterable[str],
    rows: Iterable[Mapping[str, object]],
) -> Trend:
    names = list(series)
    trend = Trend(start, end, raw, bucket_s, [], {n: [] for n in names}, {n: [] for n in names})
    for row in rows:
        trend.ts.append(row["ts"])  # type: ignore[arg-type]
        for n in names:
            low = row[f"{n}_min"] if not raw else row[n]
            high = row[f"{n}_max"] if not raw else row[n]
            trend.min[n].append(None if low is None else float(low))  # type: ignore[arg-type]
            trend.max[n].append(None if high is None else float(high))  # type: ignore[arg-type]
    return trend


def score_trend(
    session: Session,
    model_id: int,
    start: datetime,
    end: datetime,
    px: int = 1000,
    *,
    version_id: int | None = None,
) -> Trend:
    """DI and Health of a model over [start, end), across all its versions or one of them
    (historical comparison, SCR-03). The hourly aggregates are per model, so one version's
    long trend is computed from the raw scores."""
    _check(start, end, px)
    raw = end - start < RAW_BELOW
    bucket = None if raw else _bucket_s(start, end, px)
    hourly = end - start > HOURLY_ABOVE and version_id is None
    rows = score_store(session).score_rows(model_id, version_id, start, end, bucket, hourly)
    trend = _build(start, end, raw, bucket, SCORE_SERIES, rows)
    return replace(trend, source="hourly" if hourly else "raw")


def score_trends(
    session: Session, model_ids: Iterable[int], start: datetime, end: datetime, px: int = 1000
) -> dict[int, Trend]:
    """`score_trend` of several models, for a page that shows them together."""
    _check(start, end, px)
    models = sorted(set(model_ids))
    raw = end - start < RAW_BELOW
    bucket = None if raw else _bucket_s(start, end, px)
    hourly = end - start > HOURLY_ABOVE
    rows = score_store(session).score_rows_of(models, start, end, bucket, hourly)
    return {
        m: replace(
            _build(start, end, raw, bucket, SCORE_SERIES, rows[m]),
            source="hourly" if hourly else "raw",
        )
        for m in models
    }


def output_trends(
    session: Session,
    version_ids: Iterable[int],
    tag_ids: Iterable[int],
    start: datetime,
    end: datetime,
    px: int = 1000,
) -> dict[int, Trend]:
    """Actual, predicted, residual, q and z per tag over [start, end), across the given
    versions of one model. One query for all tags."""
    _check(start, end, px)
    tags = sorted(set(tag_ids))
    versions = sorted(set(version_ids))
    out = {t: Trend(start, end, end - start < RAW_BELOW, None) for t in tags}
    if not tags or not versions:
        return out
    bucket = None if end - start < RAW_BELOW else _bucket_s(start, end, px)
    rows = score_store(session).output_rows(
        versions, tags, start, end, bucket, end - start > HOURLY_ABOVE
    )
    return {t: _build(start, end, bucket is None, bucket, OUTPUT_SERIES, rows[t]) for t in tags}


# ------------------------------------------------------------------ asset analysis (SCR-03)


@dataclass(frozen=True)
class StatusPeriod:
    """A stretch of cycles that were not scored normally (shaded on the DI trend)."""

    start: datetime
    end: datetime
    status: str
    reason: str | None


OUTSIDE_ENVELOPE = "Outside training envelope"


def status_periods(
    session: Session,
    model_id: int,
    start: datetime,
    end: datetime,
    *,
    version_id: int | None = None,
    max_periods: int = 500,
) -> list[StatusPeriod]:
    """Runs of consecutive cycles with the same non-Running status (outside the operating
    mode, insufficient data, error ...) over [start, end), and runs of running cycles
    outside the training envelope, oldest first. A run covers its cycles: it ends one
    scoring cycle after its last cycle, and a gap of more than two cycles with nothing
    scored (the worker stopped, say) ends it, so time with no scores is never shown as
    any status."""
    _check(start, end, 1)
    cycle_s = int(
        session.scalar(
            text(
                "SELECT coalesce(max((params->>'cycle_s')::int), 60) FROM model_version"
                " WHERE model_id = :model_id"
            ),
            {"model_id": model_id},
        )
        or 60
    )
    runs = score_store(session).status_runs(
        model_id, version_id, start, end, 2 * cycle_s, max_periods
    )
    cycle = timedelta(seconds=cycle_s)
    periods = [
        # Cycles scored normally but outside the training envelope (UCS §6.3.1): shaded too.
        StatusPeriod(
            r.first, r.last + cycle, OUTSIDE_ENVELOPE, "operating state not seen in training"
        )
        if r.outside
        else StatusPeriod(r.first, r.last + cycle, r.status, r.reason)
        for r in runs
    ]
    return sorted(periods, key=lambda p: p.start)[:max_periods]


@dataclass(frozen=True)
class SensorReadingOut:
    """One sensor's outputs at one cycle (the sensor table and contributors, SCR-03)."""

    tag_id: int
    actual: float | None
    predicted: float | None
    residual: float | None
    z: float | None
    contribution: float | None
    dq_status: str
    dq_rule: str | None
    used: bool | None


def cycle_outputs(session: Session, version_id: int, ts: datetime) -> list[SensorReadingOut]:
    """Every sensor's outputs of one version at one cycle."""
    return [
        SensorReadingOut(
            tag_id=o.tag_id,
            actual=o.actual,
            predicted=o.predicted,
            residual=o.residual,
            z=o.z,
            contribution=o.contribution,
            dq_status=o.dq_status,
            dq_rule=o.dq_rule,
            used=o.used,
        )
        for o in score_store(session).outputs_at(version_id, ts)
    ]


def z_history(
    session: Session, version_id: int, start: datetime, end: datetime, step_s: int = 3600
) -> dict[datetime, dict[int, tuple[float | None, bool]]]:
    """z and whether it was used, per sensor, at cycles on a `step_s` grid in [start, end]
    (the diagnostics match trend, plan 8.2)."""
    out: dict[datetime, dict[int, tuple[float | None, bool]]] = {}
    for ts, tag_id, z, used in score_store(session).z_history(version_id, start, end, step_s):
        out.setdefault(ts, {})[tag_id] = (z, used)
    return out


QUARTER_HOUR_COLUMNS = {"di": "score", "actual": "sensor_output", "residual": "sensor_output"}


def quarter_hour_means(
    session: Session,
    version_id: int,
    column: str,
    start: datetime,
    end: datetime,
    tag_id: int | None = None,
) -> list[tuple[datetime, float]]:
    """15-minute means of a version's valid values in (start, end] (UCS §6.8 forecast input):
    DI where it was computed; a sensor's actual or residual where the sensor was used."""
    table = QUARTER_HOUR_COLUMNS.get(column)
    if table is None:
        raise ValueError(f"Unknown forecast target {column!r}")
    if table == "score":
        tag_id = None
    elif tag_id is None:
        raise ValueError("A sensor target needs its tag")
    return score_store(session).quarter_hours(version_id, column, tag_id, start, end)


def latest_cycle(
    session: Session, version_id: int, at: datetime | None = None, *, with_evidence: bool = False
) -> datetime | None:
    """The newest cycle a version was scored at (at or before `at`, if given). With
    `with_evidence`, the newest that has a Deviation Index: when data stops, the cycles
    after it hold no usable sensor, so evidence and diagnosis come from the last one that
    did, and say when it was."""
    return score_store(session).latest_cycle(version_id, at, with_evidence)


@dataclass(frozen=True)
class UnusedPeriod:
    """A run of cycles in which a sensor was not used in scoring (FR-VIS-02 overlays)."""

    start: datetime  # first cycle
    end: datetime  # last cycle
    status: str  # NE 107
    rule: str | None


def unused_periods(
    session: Session,
    version_ids: Iterable[int],
    tag_ids: Iterable[int],
    start: datetime,
    end: datetime,
    limit: int = 500,
) -> dict[int, list[UnusedPeriod]]:
    """Per tag: the runs of consecutive cycles where it was excluded from scoring (bad
    data, stale, flatline, manual exclusion ...), with the NE 107 status and rule. One
    query; at most `limit` runs per tag, the newest kept."""
    tags = sorted(set(tag_ids))
    out: dict[int, list[UnusedPeriod]] = {t: [] for t in tags}
    versions = sorted(set(version_ids))
    if not tags or not versions:
        return out
    runs = score_store(session).unused_runs(versions, tags, start, end)
    return {t: [UnusedPeriod(*r) for r in runs[t][-limit:]] for t in tags}


def running_cycles(session: Session, start: datetime, end: datetime) -> dict[int, int]:
    """Cycles scored normally (Running) in [start, end) per model version: the time each
    version was in service and scoring, for rates per model-week (PHI-001 §13.2)."""
    return score_store(session).running_cycles(start, end)


def outside_envelope_share(
    session: Session, version_id: int, start: datetime, end: datetime
) -> float | None:
    """The share of cycles in [start, end] scored outside the training envelope; None for
    a detector without one."""
    return score_store(session).outside_share(version_id, start, end)
