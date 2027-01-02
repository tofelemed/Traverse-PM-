"""Import history from a connection: read each tag into a temporary Parquet file, then load
that file as an uploaded one (pmp.ingestion.backfill), with the same checks, the same
report and the same harmless re-runs.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from pmp.core import Database, report_progress, time_problem
from pmp.ingestion.backfill import (
    BackfillOptions,
    BackfillReport,
    Layout,
    OverlapMode,
    run_backfill,
)
from pmp.ingestion.history.connections import find_connection, open_source
from pmp.ingestion.history.contract import (
    Connection,
    HistoryError,
    HistorySource,
    HistoryUnavailableError,
    Reading,
)
from pmp.registry import is_calculated_source, list_tags

HISTORY_JOB = "ingest.history"
MIN_INTERVAL = timedelta(seconds=1)
READING_SHARE = 50.0  # percent of the progress bar for reading; the rest is loading
_SCHEMA = pa.schema(
    [
        ("ts", pa.timestamp("us", tz="UTC")),
        ("tag", pa.string()),
        ("value", pa.float64()),
        ("quality", pa.string()),
    ]
)


@dataclass(frozen=True)
class HistoryRequest:
    connection: str
    start: datetime
    end: datetime
    tags: tuple[str, ...] = ()  # registry names; empty: every tag of the connection's source
    every: timedelta | None = None  # None: values as recorded
    mode: OverlapMode = OverlapMode.SKIP

    def __post_init__(self) -> None:
        problem = time_problem(self.start, "the start") or time_problem(self.end, "the end")
        if problem is not None:
            raise HistoryError(problem)
        if self.start >= self.end:
            raise HistoryError("The start must be before the end")
        if self.every is not None and self.every < MIN_INTERVAL:
            raise HistoryError("Averages need an interval of at least 1 second")

    def to_payload(self) -> dict[str, Any]:
        return {
            "connection": self.connection,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "tags": list(self.tags),
            "every_s": self.every.total_seconds() if self.every else None,
            "mode": self.mode.value,
        }

    @property
    def first(self) -> datetime:
        """Where reading starts: for averages, the start of the interval that holds it, so
        that intervals fall on whole minutes or hours."""
        if self.every is None:
            return self.start
        return self.start - (self.start - datetime(1970, 1, 1, tzinfo=UTC)) % self.every

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> HistoryRequest:
        every = payload.get("every_s")
        return cls(
            str(payload["connection"]),
            datetime.fromisoformat(payload["start"]),
            datetime.fromisoformat(payload["end"]),
            tuple(payload.get("tags") or ()),
            timedelta(seconds=every) if every else None,
            OverlapMode(payload.get("mode", OverlapMode.SKIP)),
        )


@dataclass
class HistoryReport:
    connection: str
    tags: int = 0
    readings: int = 0
    without_value: int = 0  # gaps and system states: nothing to store
    empty_tags: list[str] = field(default_factory=list)
    failed_tags: dict[str, str] = field(default_factory=dict)
    load: BackfillReport | None = None

    def as_dict(self) -> dict[str, Any]:
        history = {
            "connection": self.connection,
            "tags": self.tags,
            "readings": self.readings,
            "without_value": self.without_value,
            "empty_tags": self.empty_tags[:100],
            "failed_tags": dict(list(self.failed_tags.items())[:100]),
        }
        return {**(self.load.as_dict() if self.load else {}), "history": history}

    def summary(self) -> str:
        lines = [
            f"Read {self.readings} values of {self.tags} tags from {self.connection}; "
            f"{self.without_value} entries held no number."
        ]
        if self.empty_tags:
            lines.append(f"No history in the period: {', '.join(self.empty_tags[:20])}")
        lines += [
            f"Not read, or not completely: {tag}: {why}"
            for tag, why in list(self.failed_tags.items())[:20]
        ]
        if self.load:
            lines.append(self.load.summary())
        return "\n".join(lines)


def run_history_import(
    database: Database,
    connections_file: Path | None,
    request: HistoryRequest,
    *,
    preview: bool = False,
    on_progress: Callable[[float], None] | None = None,
) -> HistoryReport:
    """Read and load (or preview) one period. A system that refuses the sign-in or cannot be
    reached stops the import before anything is stored; a tag that cannot be read is
    reported and the others load."""
    connection = find_connection(connections_file, request.connection)
    names = _tag_names(database, connection, request.tags)
    report = HistoryReport(connection.name, tags=len(names))

    def progress(percent: float) -> None:
        report_progress(percent)
        if on_progress is not None:
            on_progress(percent)

    with tempfile.TemporaryDirectory(prefix="pmp-history-") as directory:
        path = Path(directory) / "history.parquet"
        source = open_source(connection)
        try:
            source.check()
            with pq.ParquetWriter(path, _SCHEMA) as writer:
                for done, tag in enumerate(names):
                    _read_tag(source, connection, tag, request, writer, report)
                    progress(READING_SHARE * (done + 1) / len(names))
        finally:
            source.close()
        if report.readings:
            report.load = run_backfill(
                database,
                path,
                BackfillOptions(connection.source, Layout.LONG, request.mode),
                preview=preview,
                on_progress=on_progress,
                progress_from=READING_SHARE,
            )
    return report


def _tag_names(database: Database, connection: Connection, wanted: Iterable[str]) -> list[str]:
    source = connection.source.lower()
    if is_calculated_source(source):
        raise HistoryError(f"The tags of {connection.source} are calculated; choose another source")
    with database.session() as session:
        known = {t.source_name for t in list_tags(session) if t.source.lower() == source}
    unknown = sorted(set(wanted) - known)
    if unknown:
        raise HistoryError(f"Not registered for source {connection.source}: {', '.join(unknown)}")
    names = sorted(set(wanted) or known)
    if not names:
        raise HistoryError(f"Source {connection.source} has no registered tags to import")
    return names


def _read_tag(
    source: HistorySource,
    connection: Connection,
    tag: str,
    request: HistoryRequest,
    writer: pq.ParquetWriter,
    report: HistoryReport,
) -> None:
    before = report.readings
    try:
        for page in source.read(
            connection.remote_name(tag), request.first, request.end, request.every
        ):
            held = [r for r in page if r.value is not None]
            report.without_value += len(page) - len(held)
            report.readings += len(held)
            if held:
                writer.write_table(_table(tag, held))
    except HistoryUnavailableError:
        raise
    except HistoryError as error:
        report.failed_tags[tag] = str(error)
        return
    if report.readings == before:
        report.empty_tags.append(tag)


def _table(tag: str, readings: list[Reading]) -> pa.Table:
    return pa.table(
        {
            "ts": [r.ts.astimezone(UTC) for r in readings],
            "tag": [tag] * len(readings),
            "value": [r.value for r in readings],
            "quality": [r.quality for r in readings],
        },
        schema=_SCHEMA,
    )


def make_history_handler(
    database: Database, connections_file: Path | None
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The worker's handler for history jobs. An unreachable system fails the attempt, so
    the job is tried again; any other problem is the job's answer."""

    def handle(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            request = HistoryRequest.from_payload(payload)
            report = run_history_import(
                database, connections_file, request, preview=bool(payload.get("preview"))
            )
        except HistoryUnavailableError:
            raise
        except HistoryError as error:
            return {"error": str(error)}
        return report.as_dict()

    return handle
