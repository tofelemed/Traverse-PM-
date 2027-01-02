"""History import (UC-02, FR-ING-03, FR-ING-04, ARC-001 §7.1.3).

Reads CSV or Parquet in long format (ts, tag, value, quality) or wide format (ts plus
one column per tag), in chunks so files far larger than memory load safely. Every row is
validated; good rows load even when others are rejected, and every count reconciles:

    rows read = loaded + duplicates + rejected

Each chunk is committed on its own, so a long import shows progress and a crash loses at
most one chunk. Re-running is harmless: rows that already exist count as duplicates
(skip) or are replaced (overwrite). History is not subject to the live 7-day late window;
timestamps more than 5 minutes in the future are still rejected.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from pmp.core import EARLIEST, Database, report_progress
from pmp.ingestion.domain import FUTURE_TOLERANCE, map_quality
from pmp.ingestion.rollup import refresh_rollup
from pmp.ingestion.service import (
    announce_written,
    log_rejection,
    record_unmapped,
    refresh_coverage,
    server_now,
)
from pmp.ingestion.store import store_of
from pmp.registry import get_tags, is_calculated_source, resolve_tag_ids

CHUNK_CELLS = 200_000  # samples per chunk: bounds memory and transaction size
MAX_PROBLEMS = 100
_OFFSET = r"(?:[Zz]|[+-]\d{2}(?::?\d{2})?)$"


class Layout(StrEnum):
    LONG = "long"
    WIDE = "wide"


class OverlapMode(StrEnum):
    SKIP = "skip"  # keep existing samples (UC-02 3a)
    OVERWRITE = "overwrite"


class Reason(StrEnum):
    INVALID_TIMESTAMP = "invalid_timestamp"
    NO_OFFSET = "timestamp_without_offset"
    UNREGISTERED_TAG = "unregistered_tag"
    INVALID_VALUE = "invalid_value"
    INVALID_QUALITY = "invalid_quality"
    IN_FUTURE = "in_future"


class BackfillError(Exception):
    """The file as a whole cannot be imported (unreadable, missing columns, ...)."""


@dataclass(frozen=True)
class BackfillOptions:
    source: str
    layout: Layout | None = None  # None: detect from the columns
    mode: OverlapMode = OverlapMode.SKIP
    naive_as_utc: bool = False  # treat timestamps without an offset as UTC
    ts_column: str = "ts"
    tag_column: str = "tag"
    value_column: str = "value"
    quality_column: str = "quality"
    # How the file is written (an import profile, or the defaults)
    delimiter: str = ","
    decimal: str = "."
    ts_format: str | None = None  # strftime; None: ISO 8601
    timezone: str | None = None  # zone of times without an offset; overrides naive_as_utc
    aliases: Mapping[str, str] = field(default_factory=dict)  # file name -> registry name
    conversions: Mapping[str, tuple[float, float]] = field(default_factory=dict)  # by name

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["layout"] = self.layout.value if self.layout else None
        payload["mode"] = self.mode.value
        payload["aliases"] = dict(self.aliases)
        payload["conversions"] = {k: list(v) for k, v in self.conversions.items()}
        return payload

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> BackfillOptions:
        values = dict(payload)
        values["layout"] = Layout(values["layout"]) if values.get("layout") else None
        values["mode"] = OverlapMode(values.get("mode", OverlapMode.SKIP))
        values["aliases"] = dict(values.get("aliases") or {})
        values["conversions"] = {
            str(k): (float(v[0]), float(v[1])) for k, v in (values.get("conversions") or {}).items()
        }
        return cls(**values)

    @property
    def zone(self) -> str | None:
        """The time zone of times written without an offset, or None (they are refused)."""
        return self.timezone or ("UTC" if self.naive_as_utc else None)

    def registry_name(self, name: str) -> str:
        return self.aliases.get(name, name)


@dataclass(frozen=True)
class RowProblem:
    row: int  # 1-based data row (CSV line = row + 1, after the header)
    reason: str
    detail: str


# PHI-001 §5.2: historian compression flattens small movements. A tag whose values mostly
# repeat the previous one, or that holds one value for a flatline window, was likely
# exported compressed rather than interpolated.
COMPRESSION_SHARE = 0.5
FLATLINE_RUN = 30  # samples: the flatline rule's window (PHI-001 §16)


@dataclass
class Repeats:
    """Per tag: samples seen, how many repeat the previous value, the longest run."""

    samples: int = 0
    repeats: int = 0
    run: int = 0
    longest: int = 0
    last_ts: pd.Timestamp | None = None
    last_value: float | None = None

    @property
    def share(self) -> float:
        return self.repeats / max(self.samples - 1, 1)

    @property
    def compressed(self) -> bool:
        return self.samples > FLATLINE_RUN and (
            self.share >= COMPRESSION_SHARE or self.longest >= FLATLINE_RUN
        )


@dataclass
class BackfillReport:
    layout: Layout | None = None
    preview: bool = False
    rows_read: int = 0  # samples found: long rows, or non-empty wide cells
    loaded: int = 0
    duplicates: int = 0  # already in the database, or repeated within the file
    rejected: int = 0
    overlap: int = 0  # preview: samples that already exist
    rejected_by_reason: Counter[str] = field(default_factory=Counter)
    unmapped: Counter[str] = field(default_factory=Counter)
    problems: list[RowProblem] = field(default_factory=list)
    tags_found: set[int] = field(default_factory=set)
    repeats: dict[int, Repeats] = field(default_factory=dict)
    tag_names: dict[int, str] = field(default_factory=dict)
    first_ts: datetime | None = None
    last_ts: datetime | None = None

    @property
    def reconciles(self) -> bool:
        if self.preview:
            return True
        return self.loaded + self.duplicates + self.rejected == self.rows_read

    def as_dict(self) -> dict[str, Any]:
        return {
            "layout": self.layout.value if self.layout else None,
            "preview": self.preview,
            "rows_read": self.rows_read,
            "loaded": self.loaded,
            "duplicates": self.duplicates,
            "rejected": self.rejected,
            "overlap": self.overlap,
            "reconciles": self.reconciles,
            "rejected_by_reason": dict(self.rejected_by_reason),
            "unmapped_tags": dict(self.unmapped),
            "tags_found": len(self.tags_found),
            "first_ts": self.first_ts.isoformat() if self.first_ts else None,
            "last_ts": self.last_ts.isoformat() if self.last_ts else None,
            "problems": [asdict(p) for p in self.problems],
            "compression": self.compression(),
        }

    def compression(self) -> list[dict[str, Any]]:
        """Tags that look exported with historian compression, worst first."""
        found = [
            {
                "tag": self.tag_names.get(tag_id, str(tag_id)),
                "repeat_share": round(r.share, 3),
                "longest_run": r.longest,
            }
            for tag_id, r in self.repeats.items()
            if r.compressed
        ]
        return sorted(found, key=lambda c: (-c["repeat_share"], -c["longest_run"], c["tag"]))

    def summary(self) -> str:
        head = "Preview (nothing stored)" if self.preview else "History import finished"
        lines = [
            f"{head}: {self.layout.value if self.layout else '?'} format",
            f"  rows read   {self.rows_read:>12,}",
        ]
        if self.preview:
            lines.append(
                f"  would load  {self.rows_read - self.rejected:>12,}"
                f"  ({self.overlap:,} already stored)"
            )
        else:
            lines += [
                f"  loaded      {self.loaded:>12,}",
                f"  duplicates  {self.duplicates:>12,}",
            ]
        lines.append(f"  rejected    {self.rejected:>12,}  {dict(self.rejected_by_reason)}")
        if self.first_ts:
            lines.append(
                f"  time range  {self.first_ts:%Y-%m-%d %H:%M} to "
                f"{self.last_ts:%Y-%m-%d %H:%M} UTC, {len(self.tags_found)} tags"
            )
        if self.unmapped:
            lines.append(f"  unmapped    {', '.join(sorted(self.unmapped))}")
        for c in self.compression():
            lines.append(
                f"  compression? {c['tag']}: {c['repeat_share']:.0%} of values repeat the "
                f"previous one, longest run {c['longest_run']}; export interpolated 1-minute "
                "values"
            )
        if not self.preview:
            lines.append(f"  counts reconcile: {'yes' if self.reconciles else 'NO'}")
        for problem in self.problems[:10]:
            lines.append(f"  row {problem.row}: {problem.reason} ({problem.detail})")
        return "\n".join(lines)


# ------------------------------------------------------------------ reading


def _normalise(name: object) -> str:
    return str(name).strip().lower()


def _columns(path: Path, delimiter: str = ",") -> list[str]:
    suffix = path.suffix.lower()
    try:
        if suffix == ".csv":
            header = pd.read_csv(path, nrows=0, encoding="utf-8-sig", sep=delimiter)
            return [str(c) for c in header.columns]
        if suffix == ".parquet":
            return list(pq.ParquetFile(path).schema_arrow.names)
    except pd.errors.EmptyDataError:
        raise BackfillError("The file is empty") from None
    except (OSError, ValueError, pd.errors.ParserError) as error:
        # Without the name of the stored copy, which nobody has seen.
        reason = str(error).replace(str(path), "it").replace(path.name, "it")
        raise BackfillError(f"The file cannot be read: {reason}") from None
    raise BackfillError("Only .csv and .parquet files can be imported")


def _total_rows(path: Path) -> int:
    if path.suffix.lower() == ".parquet":
        return int(pq.ParquetFile(path).metadata.num_rows)
    lines = 0
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            lines += block.count(b"\n")
    return max(lines - 1, 1)


def _chunks(
    path: Path, rows_per_chunk: int, delimiter: str = ","
) -> Iterator[tuple[int, pd.DataFrame]]:
    """Yield (row offset, chunk). CSV values arrive as text; Parquet keeps its types."""
    if path.suffix.lower() == ".parquet":
        offset = 0
        for batch in pq.ParquetFile(path).iter_batches(batch_size=rows_per_chunk):
            frame = batch.to_pandas()
            yield offset, frame
            offset += len(frame)
        return
    offset = 0
    reader = pd.read_csv(
        path,
        dtype=str,
        keep_default_na=False,
        chunksize=rows_per_chunk,
        encoding="utf-8-sig",
        sep=delimiter,
        skip_blank_lines=False,
    )
    for frame in reader:
        yield offset, frame
        offset += len(frame)


# ------------------------------------------------------------------ validation helpers


def _localise(naive: pd.Series, zone: str) -> pd.Series:
    """Naive times as UTC, read in `zone`. A time the clock skipped or repeated at a
    daylight-saving change is ambiguous and becomes NaT (rejected as invalid)."""
    local: pd.Series = naive.dt.tz_localize(zone, ambiguous="NaT", nonexistent="NaT")
    utc: pd.Series = local.dt.tz_convert("UTC")
    return utc


def _parse_timestamps(series: pd.Series, options: BackfillOptions) -> tuple[pd.Series, pd.Series]:
    """Return (UTC timestamps, reason per row or None). Times with an offset are taken as
    written; times without one are read in the options' zone, or refused without one."""
    zone = options.zone
    reasons = pd.Series(None, index=series.index, dtype=object)
    if pd.api.types.is_datetime64_any_dtype(series):
        if getattr(series.dt, "tz", None) is not None:
            return series.dt.tz_convert("UTC"), reasons
        if zone is None:
            reasons[:] = Reason.NO_OFFSET.value
            return series.dt.tz_localize("UTC"), reasons
        parsed = _localise(series, zone)
        reasons[parsed.isna()] = Reason.INVALID_TIMESTAMP.value
        return parsed, reasons
    text = series.astype(str).str.strip()
    if options.ts_format is not None:
        raw = pd.to_datetime(text, errors="coerce", format=options.ts_format)
        if getattr(raw.dt, "tz", None) is not None:
            parsed = raw.dt.tz_convert("UTC")
        elif zone is None:
            parsed = raw.dt.tz_localize("UTC")
            reasons[raw.notna()] = Reason.NO_OFFSET.value
        else:
            parsed = _localise(raw, zone)
        reasons[parsed.isna()] = Reason.INVALID_TIMESTAMP.value
        return parsed, reasons
    parsed = pd.to_datetime(text, utc=True, errors="coerce", format="ISO8601")
    naive = ~text.str.contains(_OFFSET, regex=True) & parsed.notna()
    if zone is not None and zone != "UTC" and naive.any():
        local = pd.to_datetime(text[naive], errors="coerce", format="ISO8601")
        parsed = parsed.copy()
        parsed[naive] = _localise(local, zone)
    reasons[parsed.isna()] = Reason.INVALID_TIMESTAMP.value
    if zone is None:
        reasons[naive] = Reason.NO_OFFSET.value
    return parsed, reasons


def _parse_values(series: pd.Series, decimal: str = ".") -> pd.Series:
    """Numbers; with a decimal comma, points are digit grouping ("1.234,5" is 1234.5)."""
    if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
        values = series.astype("float64")
    else:
        text = series.astype(str).str.strip()
        if decimal == ",":
            text = text.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
        values = pd.to_numeric(text, errors="coerce")
    return values.where(np.isfinite(values))


def _convert(
    values: pd.Series, tag_ids: pd.Series, by_id: Mapping[int, tuple[float, float]]
) -> pd.Series:
    """Values in the tag's registry unit: value * scale + offset where a rule applies."""
    if not by_id:
        return values
    scale = tag_ids.map(lambda t: by_id.get(int(t), (1.0, 0.0))[0] if pd.notna(t) else 1.0)
    offset = tag_ids.map(lambda t: by_id.get(int(t), (1.0, 0.0))[1] if pd.notna(t) else 0.0)
    return values * scale.astype("float64") + offset.astype("float64")


def _quality_lookup(raw: object) -> tuple[int, int | None] | None:
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        q: int | str | None = None
    else:
        text = str(raw).strip()
        if not text:
            q = None
        elif text.isdigit():
            q = int(text)
        else:
            q = text
    try:
        category, code = map_quality(q)
    except ValueError:
        return None
    return int(category), code


def _parse_quality(series: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (category, raw code, invalid mask)."""
    lookup = {value: _quality_lookup(value) for value in series.unique()}
    mapped = series.map(lookup)
    invalid = mapped.isna()
    category = mapped.map(lambda m: m[0] if m else 0)
    code = mapped.map(lambda m: m[1] if m else None).astype("Int64")
    return category, code, invalid


def _flag_times(reasons: pd.Series, ts: pd.Series, future_limit: pd.Timestamp) -> None:
    _flag(reasons, ts.notna() & (ts < EARLIEST), Reason.INVALID_TIMESTAMP)
    _flag(reasons, ts.notna() & (ts > future_limit), Reason.IN_FUTURE)


def _flag(reasons: pd.Series, mask: pd.Series, reason: Reason) -> None:
    """Set a reason where none is set yet (the first failing check wins)."""
    reasons[mask & reasons.isna()] = reason.value


# ------------------------------------------------------------------ the import


def detect_layout(columns: list[str], options: BackfillOptions) -> Layout:
    names = {_normalise(c) for c in columns}
    if _normalise(options.ts_column) not in names:
        raise BackfillError(f"The file has no timestamp column '{options.ts_column}'")
    long = {_normalise(options.tag_column), _normalise(options.value_column)} <= names
    if options.layout is Layout.LONG and not long:
        raise BackfillError(
            f"Long format needs the columns '{options.tag_column}' and '{options.value_column}'"
        )
    if options.layout is not None:
        return options.layout
    if long:
        return Layout.LONG
    if len(names) < 2:
        raise BackfillError("The file has no tag columns")
    return Layout.WIDE


def check_file(path: Path, options: BackfillOptions) -> Layout:
    """Cheap up-front check (readable, right columns). Raises BackfillError."""
    return detect_layout(_columns(path, options.delimiter), options)


def run_backfill(
    database: Database,
    path: Path,
    options: BackfillOptions,
    *,
    preview: bool = False,
    on_progress: Callable[[float], None] | None = None,
    progress_from: float = 0.0,
) -> BackfillReport:
    """Import (or preview) one file. File-level problems raise BackfillError. The progress
    starts at `progress_from` percent, for a caller that had work before this."""
    if is_calculated_source(options.source):
        raise BackfillError(f"The tags of {options.source} are calculated; they take no history")
    columns = _columns(path, options.delimiter)
    layout = detect_layout(columns, options)
    report = BackfillReport(layout=layout, preview=preview)
    ts_col = _normalise(options.ts_column)
    # Long files: match column names case-insensitively. Wide files: tag columns keep
    # their exact names (they are tag names); only the timestamp column is matched.
    if layout is Layout.LONG:
        rename = {c: _normalise(c) for c in columns}
    else:
        rename = {c: ts_col for c in columns if _normalise(c) == ts_col}

    with database.session() as session:
        now = server_now(session)
    future_limit = pd.Timestamp(now + FUTURE_TOLERANCE)

    with database.session() as session:
        named = resolve_tag_ids(session, options.source, options.conversions)
    conversions = {named[n]: rule for n, rule in options.conversions.items() if n in named}

    tag_columns: dict[str, int] = {}
    if layout is Layout.WIDE:
        tag_names = [c for c in columns if _normalise(c) != ts_col]
        with database.session() as session:
            ids = resolve_tag_ids(
                session, options.source, [options.registry_name(c) for c in tag_names]
            )
        tag_columns = {
            c: ids[options.registry_name(c)] for c in tag_names if options.registry_name(c) in ids
        }
        if not tag_columns:
            raise BackfillError(
                f"None of the {len(tag_names)} tag columns is registered for source "
                f"'{options.source}'"
            )
        rows_per_chunk = max(1_000, CHUNK_CELLS // max(len(tag_names), 1))
    else:
        rows_per_chunk = CHUNK_CELLS

    total = _total_rows(path)
    done = 0
    for offset, frame in _chunks(path, rows_per_chunk, options.delimiter):
        frame = frame.rename(columns=rename)
        if layout is Layout.LONG:
            staged = _long_chunk(
                database, frame, offset, options, report, future_limit, conversions
            )
        else:
            staged = _wide_chunk(
                frame, offset, options, report, tag_columns, future_limit, conversions
            )
        _store_chunk(database, staged, options, report, preview)
        done += len(frame)
        percent = progress_from + (100.0 - progress_from) * min(1.0, done / total)
        report_progress(percent, rows_read=report.rows_read, loaded=report.loaded)
        if on_progress is not None:
            on_progress(percent)
    if report.repeats:
        with database.session() as session:
            report.tag_names = {
                t.id: t.source_name for t in get_tags(session, list(report.repeats))
            }
    if not preview and report.loaded and report.first_ts and report.last_ts:
        # history lands behind the hourly aggregate's refresh window (ARC §6.3)
        refresh_rollup(database, report.first_ts, report.last_ts)
        with database.session() as session:
            refresh_coverage(session)
    if not preview:
        _keep_refusals(database, path.name, options.source, report)
    return report


def _keep_refusals(database: Database, filename: str, source: str, report: BackfillReport) -> None:
    """What an import refused stays visible after its report is gone: one reject-log entry
    per reason (the rows are counted, not copied), and unregistered names in the unmapped
    list, as for live data."""
    if not report.rejected and not report.unmapped:
        return
    with database.session() as session:
        now = server_now(session)
        for reason, count in sorted(report.rejected_by_reason.items()):
            log_rejection(
                session,
                source=source,
                transport="history",
                reason=reason,
                now=now,
                detail=f"{count:,} row{'' if count == 1 else 's'} of history file {filename}",
            )
        if report.unmapped:
            record_unmapped(session, source, report.unmapped, now)


def _record_rejections(
    report: BackfillReport, reasons: pd.Series, rows: pd.Series, details: pd.Series
) -> None:
    rejected = reasons.notna()
    count = int(rejected.sum())
    if not count:
        return
    report.rejected += count
    for reason, n in reasons[rejected].value_counts().items():
        report.rejected_by_reason[str(reason)] += int(n)
    room = MAX_PROBLEMS - len(report.problems)
    if room > 0:
        for row, reason, detail in zip(
            rows[rejected][:room],
            reasons[rejected][:room],
            details[rejected][:room],
            strict=True,
        ):
            report.problems.append(RowProblem(int(row), str(reason), str(detail)[:200]))


def _long_chunk(
    database: Database,
    frame: pd.DataFrame,
    offset: int,
    options: BackfillOptions,
    report: BackfillReport,
    future_limit: pd.Timestamp,
    conversions: Mapping[int, tuple[float, float]],
) -> pd.DataFrame:
    tag_col, value_col = _normalise(options.tag_column), _normalise(options.value_column)
    ts_col, quality_col = _normalise(options.ts_column), _normalise(options.quality_column)
    rows = pd.Series(np.arange(offset + 1, offset + len(frame) + 1), index=frame.index)
    text = frame.astype(str)
    blank = (text.apply(lambda c: c.str.strip()) == "").all(axis=1)
    frame, rows, text = frame[~blank], rows[~blank], text[~blank]
    report.rows_read += len(frame)

    ts, reasons = _parse_timestamps(frame[ts_col], options)
    tags = frame[tag_col].astype(str).str.strip()
    registry = tags.map(options.registry_name) if options.aliases else tags
    with database.session() as session:
        ids = resolve_tag_ids(session, options.source, registry.unique())
    tag_ids = registry.map(ids)
    unknown = tag_ids.isna()
    _flag(reasons, unknown, Reason.UNREGISTERED_TAG)
    for name, n in tags[unknown & reasons.eq(Reason.UNREGISTERED_TAG.value)].value_counts().items():
        report.unmapped[str(name)] += int(n)
    values = _convert(_parse_values(frame[value_col], options.decimal), tag_ids, conversions)
    _flag(reasons, values.isna(), Reason.INVALID_VALUE)
    if quality_col and quality_col in frame.columns:
        category, code, bad_quality = _parse_quality(frame[quality_col])
        _flag(reasons, bad_quality, Reason.INVALID_QUALITY)
    else:
        category = pd.Series(0, index=frame.index)
        code = pd.Series(pd.NA, index=frame.index, dtype="Int64")
    _flag_times(reasons, ts, future_limit)

    detail = text[ts_col] + " | " + text[tag_col] + " | " + text[value_col]
    _record_rejections(report, reasons, rows, detail)
    ok = reasons.isna()
    return pd.DataFrame(
        {
            "tag_id": tag_ids[ok].astype("int64"),
            "ts": ts[ok],
            "value": values[ok],
            "quality": category[ok].astype("int64"),
            "quality_code": code[ok],
        }
    )


def _wide_chunk(
    frame: pd.DataFrame,
    offset: int,
    options: BackfillOptions,
    report: BackfillReport,
    tag_columns: Mapping[str, int],
    future_limit: pd.Timestamp,
    conversions: Mapping[int, tuple[float, float]],
) -> pd.DataFrame:
    ts_col = _normalise(options.ts_column)
    ts, ts_reasons = _parse_timestamps(frame[ts_col], options)
    rows = pd.Series(np.arange(offset + 1, offset + len(frame) + 1), index=frame.index)
    parts = []
    for column in frame.columns:
        if column == ts_col:
            continue
        cells = frame[column]
        present = cells.notna() & (cells.astype(str).str.strip() != "")
        n = int(present.sum())
        if not n:
            continue
        report.rows_read += n
        reasons = ts_reasons[present].copy()
        name = str(column)
        if name not in tag_columns:
            reasons[:] = reasons.fillna(Reason.UNREGISTERED_TAG.value)
            report.unmapped[str(column)] += int(reasons.eq(Reason.UNREGISTERED_TAG.value).sum())
            _record_rejections(
                report, reasons, rows[present], cells[present].astype(str).radd(f"{column} = ")
            )
            continue
        values = _parse_values(cells[present], options.decimal)
        scale, shift = conversions.get(tag_columns[name], (1.0, 0.0))
        values = values * scale + shift
        _flag(reasons, values.isna(), Reason.INVALID_VALUE)
        cell_ts = ts[present]
        _flag_times(reasons, cell_ts, future_limit)
        _record_rejections(
            report, reasons, rows[present], cells[present].astype(str).radd(f"{column} = ")
        )
        ok = reasons.isna()
        parts.append(
            pd.DataFrame(
                {
                    "tag_id": tag_columns[name],
                    "ts": cell_ts[ok],
                    "value": values[ok],
                    "quality": 0,
                    "quality_code": pd.Series(pd.NA, index=cell_ts[ok].index, dtype="Int64"),
                }
            )
        )
    if not parts:
        return pd.DataFrame(columns=["tag_id", "ts", "value", "quality", "quality_code"])
    return pd.concat(parts, ignore_index=True)


def _count_repeats(staged: pd.DataFrame, report: BackfillReport) -> None:
    """Carry each tag's repeats and runs over the chunks, in time order. A chunk that
    starts before a tag's last time restarts its run (the file is not in time order)."""
    valid = staged[staged["value"].notna()].sort_values(["tag_id", "ts"])
    for _, group in valid.groupby("tag_id", sort=False):
        r = report.repeats.setdefault(int(group["tag_id"].iloc[0]), Repeats())
        values = group["value"].to_numpy(dtype=float)
        times = group["ts"]
        if r.last_ts is not None and times.iloc[0] <= r.last_ts:
            r.run, r.last_value = 0, None
        # same[i]: values[i] repeats the value before it (for i = 0, the last chunk's)
        same = np.empty(len(values), dtype=bool)
        same[0] = r.last_value is not None and values[0] == r.last_value
        same[1:] = values[1:] == values[:-1]
        r.samples += len(values)
        r.repeats += int(same.sum())
        # run length ending at each sample: restarts at 1 wherever the value changes
        starts = np.flatnonzero(~same)
        if len(starts) == 0:  # the whole chunk continues the previous run
            r.run += len(values)
        else:
            lengths = np.diff(np.append(starts, len(values)))
            head = int(starts[0]) + (r.run if same[0] else 0)  # run carried into the chunk
            r.longest = max(r.longest, head, int(lengths.max()))
            r.run = int(lengths[-1])
        r.longest = max(r.longest, r.run)
        r.last_value = float(values[-1])
        r.last_ts = times.iloc[-1]


def _store_chunk(
    database: Database,
    staged: pd.DataFrame,
    options: BackfillOptions,
    report: BackfillReport,
    preview: bool,
) -> None:
    if staged.empty:
        return
    before = len(staged)
    staged = staged.drop_duplicates(subset=["tag_id", "ts"], keep="last")
    repeated = before - len(staged)  # the same tag and time twice in the file: last wins
    report.tags_found.update(int(t) for t in staged["tag_id"].unique())
    _count_repeats(staged, report)
    low: datetime = staged["ts"].min().to_pydatetime()
    high: datetime = staged["ts"].max().to_pydatetime()
    report.first_ts = min(report.first_ts, low) if report.first_ts else low
    report.last_ts = max(report.last_ts, high) if report.last_ts else high

    with database.session() as session:
        store = store_of(session)
        if preview:  # count what already exists; nothing is written
            report.overlap += repeated + store.existing(staged)
            return
        overwrite = options.mode is OverlapMode.OVERWRITE
        new, existing = store.write_frame(staged, overwrite=overwrite)
        if new or overwrite:
            times = staged.groupby("tag_id")["ts"].agg(["min", "max"])
            announce_written(
                session,
                {
                    int(tag): (low.to_pydatetime(), high.to_pydatetime())
                    for tag, low, high in times.itertuples()
                },
            )
    report.loaded += new
    report.duplicates += existing + repeated


# ------------------------------------------------------------------ background job

BACKFILL_JOB = "ingest.backfill"


def make_backfill_handler(
    database: Database, upload_dir: Path
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The worker's handler for history-import jobs (ARC §7.1.3: processed as a job).

    Payload: {"upload": file name in upload_dir, "options": {...}, "preview": bool}.
    The uploaded file is deleted after a successful import; previews keep it so the same
    upload can then be loaded without sending it again.
    """

    def handle(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        path = upload_dir / Path(str(payload["upload"])).name
        options = BackfillOptions.from_payload(payload["options"])
        preview = bool(payload.get("preview", False))
        try:
            report = run_backfill(database, path, options, preview=preview)
        except BackfillError as error:
            return {"error": str(error)}
        if not preview:
            path.unlink(missing_ok=True)
            path.with_suffix(".name").unlink(missing_ok=True)  # the original file name
        return report.as_dict()

    return handle
