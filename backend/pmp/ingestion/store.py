"""Where raw samples and their hourly roll-ups are kept (ADR-0001).

Two implementations of one interface: PostgreSQL with TimescaleDB, and Apache IoTDB for
sessions that carry a time-series store. The rest of the module does not know which.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from pmp.core import RetainedTable, SeriesRows, TimeSeriesStore, series_of
from pmp.ingestion.domain import Quality

SAMPLES = RetainedTable("sample", "sample_1h", counted="value")  # the module's time series

type Point = tuple[datetime, float, Quality]


@dataclass(frozen=True)
class SampleRow:
    tag_id: int
    ts: datetime
    value: float
    quality: Quality
    quality_code: int | None


@dataclass(frozen=True)
class TagCoverage:
    """How much stored data one tag has: the span, the number of samples and the gaps
    longer than an hour (whole hours with no sample, such as a shutdown or an outage)."""

    tag_id: int
    first_ts: datetime
    last_ts: datetime
    samples: int
    gaps: int


class SampleStore(Protocol):
    def write(self, rows: Sequence[SampleRow], *, overwrite: bool = True) -> None:
        """Store rows keyed on (tag_id, ts); the last of two equal keys wins."""
        ...

    def write_frame(self, frame: pd.DataFrame, *, overwrite: bool) -> tuple[int, int]:
        """Store a frame of FRAME_COLUMNS, unique on (tag_id, ts). Returns how many were
        new and how many existed; those are replaced with `overwrite`, else left alone."""
        ...

    def existing(self, frame: pd.DataFrame) -> int:
        """How many of the frame's (tag_id, ts) are stored. Writes nothing."""
        ...

    def read(self, tag_id: int, start: datetime, end: datetime) -> list[Point]:
        """One tag in [start, end), oldest first."""
        ...

    def last(self, tag_id: int, at: datetime, limit: int) -> list[Point]:
        """The latest `limit` samples at or before `at`, oldest first."""
        ...

    def last_many(self, tag_ids: Sequence[int], at: datetime, limit: int) -> dict[int, list[Point]]:
        """`last` for many tags; every tag asked for has an entry."""
        ...

    def counts(self, since: datetime, until: datetime | None = None) -> dict[int, int]:
        """Samples per tag from `since` up to and including `until`."""
        ...

    def total(self, tag_ids: Sequence[int] | None) -> int: ...

    def newest(self) -> datetime | None: ...

    def with_history(self, tag_ids: Sequence[int]) -> set[int]: ...

    def trend(
        self, tag_id: int, start: datetime, end: datetime, hours: int
    ) -> list[tuple[datetime, float]]:
        """Means over `hours` hours from the hourly roll-up, for hours in [start, end)."""
        ...

    def coverage(self) -> list[TagCoverage]:
        """Read from the hourly roll-up, so it stays quick however much is stored."""
        ...


FRAME_COLUMNS = ["tag_id", "ts", "value", "quality", "quality_code"]


def store_of(session: Session) -> SampleStore:
    series = series_of(session)
    return PostgresSamples(session) if series is None else IotdbSamples(series)


# ------------------------------------------------------------------ PostgreSQL


class PostgresSamples:
    """The hypertable `sample` and its continuous aggregate `sample_1h`.

    Rows are bulk-loaded with COPY into a staging table and then upserted, which keeps
    10,000-sample batches fast. They are part of the session's transaction."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def write(self, rows: Sequence[SampleRow], *, overwrite: bool = True) -> None:
        self._stage()
        with self._copy() as copy:
            for r in rows:
                copy.write_row((r.tag_id, r.ts, r.value, int(r.quality), r.quality_code))
        self._merge(overwrite)

    def write_frame(self, frame: pd.DataFrame, *, overwrite: bool) -> tuple[int, int]:
        self._stage_frame(frame)
        found = self._staged_existing()
        self._merge(overwrite)
        return len(frame) - found, found

    def existing(self, frame: pd.DataFrame) -> int:
        self._stage_frame(frame)
        return self._staged_existing()

    def _stage(self) -> None:
        self.session.execute(
            text(
                "CREATE TEMP TABLE IF NOT EXISTS sample_stage "
                "(tag_id integer, ts timestamptz, value double precision, quality smallint, "
                "quality_code bigint) ON COMMIT DELETE ROWS"
            )
        )
        self.session.execute(text("TRUNCATE sample_stage"))

    def _copy(self) -> Any:
        raw = self.session.connection().connection.driver_connection
        assert raw is not None
        return raw.cursor().copy(f"COPY sample_stage ({', '.join(FRAME_COLUMNS)}) FROM STDIN")

    def _stage_frame(self, frame: pd.DataFrame) -> None:
        buffer = io.StringIO()
        frame.to_csv(
            buffer, sep="\t", header=False, index=False, na_rep="\\N", columns=FRAME_COLUMNS
        )
        self._stage()
        with self._copy() as copy:
            copy.write(buffer.getvalue())

    def _staged_existing(self) -> int:
        """Staged rows already stored.

        Each staged row is looked up on the sample key. Rows written earlier in the same
        import are not yet in the table statistics, so a join over the time range can be
        planned as if the range were empty and rescan the staging table for every stored
        row; an EXISTS lookup per staged row keeps the cost to the size of the batch. The
        time bounds let TimescaleDB look only at the chunks the batch touches.
        """
        self.session.execute(text("ANALYZE sample_stage"))
        low, high = self.session.execute(text("SELECT min(ts), max(ts) FROM sample_stage")).one()
        return int(
            self.session.scalar(
                text(
                    "SELECT count(*) FROM sample_stage s WHERE EXISTS ("
                    "SELECT 1 FROM sample t WHERE t.tag_id = s.tag_id AND t.ts = s.ts "
                    "AND t.ts BETWEEN :low AND :high)"
                ),
                {"low": low, "high": high},
            )
            or 0
        )

    def _merge(self, overwrite: bool) -> None:
        action = (
            "DO UPDATE SET value = EXCLUDED.value, quality = EXCLUDED.quality, "
            "quality_code = EXCLUDED.quality_code"
            if overwrite
            else "DO NOTHING"
        )
        self.session.execute(
            text(
                "INSERT INTO sample (tag_id, ts, value, quality, quality_code) "
                "SELECT tag_id, ts, value, quality, quality_code FROM sample_stage "
                f"ON CONFLICT (tag_id, ts) {action}"
            )
        )

    def read(self, tag_id: int, start: datetime, end: datetime) -> list[Point]:
        rows = self.session.execute(
            text(
                "SELECT ts, value, quality FROM sample "
                "WHERE tag_id = :tag AND ts >= :start AND ts < :end ORDER BY ts"
            ),
            {"tag": tag_id, "start": start, "end": end},
        )
        return [(ts, value, Quality(q)) for ts, value, q in rows]

    def last(self, tag_id: int, at: datetime, limit: int) -> list[Point]:
        return self.last_many([tag_id], at, limit)[tag_id]

    def last_many(self, tag_ids: Sequence[int], at: datetime, limit: int) -> dict[int, list[Point]]:
        result: dict[int, list[Point]] = {t: [] for t in tag_ids}
        if not tag_ids:
            return result
        rows = self.session.execute(
            text(
                "SELECT t.tag_id, s.ts, s.value, s.quality "
                "FROM unnest(CAST(:ids AS integer[])) AS t(tag_id) "
                "CROSS JOIN LATERAL (SELECT ts, value, quality FROM sample "
                "  WHERE sample.tag_id = t.tag_id AND ts <= :at ORDER BY ts DESC LIMIT :limit) s "
                "ORDER BY t.tag_id, s.ts"
            ),
            {"ids": list(tag_ids), "at": at, "limit": limit},
        )
        for tag_id, ts, value, quality in rows:
            result[int(tag_id)].append((ts, value, Quality(quality)))
        return result

    def counts(self, since: datetime, until: datetime | None = None) -> dict[int, int]:
        rows = self.session.execute(
            text(
                "SELECT tag_id, count(*) FROM sample WHERE ts >= :since "
                "AND ts <= coalesce(:until, 'infinity'::timestamptz) GROUP BY tag_id"
            ),
            {"since": since, "until": until},
        )
        return {int(tag_id): int(n) for tag_id, n in rows}

    def total(self, tag_ids: Sequence[int] | None) -> int:
        where = "" if tag_ids is None else " WHERE tag_id = ANY(:ids)"
        params = {} if tag_ids is None else {"ids": list(tag_ids)}
        return int(self.session.scalar(text(f"SELECT count(*) FROM sample{where}"), params) or 0)

    def newest(self) -> datetime | None:
        found: datetime | None = self.session.scalar(text("SELECT max(ts) FROM sample"))
        return found

    def with_history(self, tag_ids: Sequence[int]) -> set[int]:
        rows = self.session.execute(
            text(
                "SELECT t.id FROM unnest(CAST(:ids AS integer[])) AS t(id) "
                "WHERE EXISTS (SELECT 1 FROM sample WHERE tag_id = t.id)"
            ),
            {"ids": list(tag_ids)},
        )
        return {int(r[0]) for r in rows}

    def trend(
        self, tag_id: int, start: datetime, end: datetime, hours: int
    ) -> list[tuple[datetime, float]]:
        rows = self.session.execute(
            text(
                "SELECT date_bin(make_interval(hours => :h), bucket, "
                "TIMESTAMPTZ '2000-01-01') AS t, "
                "sum(value_mean * n) / nullif(sum(n), 0) FROM sample_1h "
                "WHERE tag_id = :tag AND bucket >= :start AND bucket < :end GROUP BY t ORDER BY t"
            ),
            {"h": hours, "tag": tag_id, "start": start, "end": end},
        ).all()
        return [(r[0], float(r[1])) for r in rows if r[1] is not None]

    def coverage(self) -> list[TagCoverage]:
        rows = self.session.execute(
            text(
                "SELECT tag_id, min(bucket), max(bucket) + interval '1 hour', sum(n), "
                "count(*) FILTER (WHERE gap > interval '1 hour') FROM ("
                "  SELECT tag_id, bucket, n, bucket - lag(bucket) OVER "
                "  (PARTITION BY tag_id ORDER BY bucket) - interval '1 hour' AS gap "
                "  FROM sample_1h) AS hours GROUP BY tag_id"
            )
        ).all()
        return [TagCoverage(int(r[0]), r[1], r[2], int(r[3]), int(r[4])) for r in rows]


# ------------------------------------------------------------------ Apache IoTDB

MEASUREMENTS = (("value", "DOUBLE"), ("quality", "INT32"), ("code", "INT64"))
HOUR = timedelta(hours=1)
_BINS_FROM = datetime(2000, 1, 1, tzinfo=UTC)  # where multi-hour trend bins are counted from
_ROWS = 20_000  # rows sent in one request
_TAGS = 500  # tags named in one statement
# How far back to look for the last samples, per sample asked for: enough for a tag every
# 10 s, then every minute, then every 6 minutes. Slower or silent tags are read one by one.
_REACH = (timedelta(seconds=10), timedelta(minutes=1), timedelta(minutes=6))
_READERS = 8


class IotdbSamples:
    """One aligned device per tag: `<database>.sample.t<tag id>` with value, quality and
    code, and `<database>.sample_1h.t<tag id>` with the hourly roll-up.

    Times are kept to the server's precision, normally the millisecond."""

    def __init__(self, series: TimeSeriesStore) -> None:
        self.series = series
        self.raw = f"{series.database}.sample"
        self.hourly = f"{series.database}.sample_1h"

    # -------------------------------------------------------------- writing

    def write(self, rows: Sequence[SampleRow], *, overwrite: bool = True) -> None:
        frame = pd.DataFrame(
            {
                "tag_id": [r.tag_id for r in rows],
                "tick": [self.series.tick(r.ts) for r in rows],
                "value": [r.value for r in rows],
                "quality": [int(r.quality) for r in rows],
                "quality_code": pd.array([r.quality_code for r in rows], dtype="Int64"),
            }
        ).drop_duplicates(["tag_id", "tick"], keep="last")
        self._insert(frame if overwrite else frame[~self._stored(frame)])

    def write_frame(self, frame: pd.DataFrame, *, overwrite: bool) -> tuple[int, int]:
        ticked = self._ticked(frame)
        stored = self._stored(ticked)
        self._insert(ticked if overwrite else ticked[~stored])
        new = int((~stored).sum())
        return new, len(frame) - new

    def existing(self, frame: pd.DataFrame) -> int:
        ticked = self._ticked(frame)
        return len(frame) - int((~self._stored(ticked)).sum())

    def _ticked(self, frame: pd.DataFrame) -> pd.DataFrame:
        """With stored times; samples closer together than those can tell apart are one."""
        utc = frame["ts"].dt.tz_convert("UTC").dt.as_unit("us").astype("int64")
        ticks = utc * self.series.ticks // 1_000_000
        return frame.assign(tick=ticks).drop_duplicates(["tag_id", "tick"], keep="last")

    def _stored(self, frame: pd.DataFrame) -> pd.Series:
        """Whether each row's tag and time are stored already."""
        out = pd.Series(False, index=frame.index)
        for ids in _chunks(sorted(int(t) for t in frame["tag_id"].unique()), _TAGS):
            part = frame[frame["tag_id"].isin(ids)]
            found = self.series.query(
                f"select value from {self._devices(ids)} where time >= {part['tick'].min()} "
                f"and time <= {part['tick'].max()} align by device"
            )
            keys = pd.MultiIndex.from_arrays([self._tags(found), found.times])
            out[part.index] = pd.MultiIndex.from_frame(part[["tag_id", "tick"]]).isin(keys)
        return out

    def _insert(self, frame: pd.DataFrame) -> None:
        for first in range(0, len(frame), _ROWS):
            part = frame.iloc[first : first + _ROWS]
            codes = [None if pd.isna(c) else int(c) for c in part["quality_code"]]
            self.series.insert(
                MEASUREMENTS,
                [f"{self.raw}.t{t}" for t in part["tag_id"]],
                [int(t) for t in part["tick"]],
                list(
                    zip(
                        (float(v) for v in part["value"]),
                        (int(q) for q in part["quality"]),
                        codes,
                        strict=True,
                    )
                ),
            )

    def refresh(self, start: datetime, end: datetime) -> None:
        """Recalculate the hourly roll-up for the hours [start, end] touches. Hours without
        raw samples are left as they are: the roll-up is kept longer than the samples."""
        low = self.series.tick(_hour(start))
        high = self.series.tick(_hour(end) + HOUR)
        self.series.query(
            "select count(value), avg(value), min_value(value), max_value(value) "
            f"into {self.hourly}.::(n, value_mean, value_min, value_max) "
            f"from {self.raw}.* group by ([{low}, {high}), 1h) "
            "having count(value) > 0 align by device"
        )

    # -------------------------------------------------------------- reading

    def read(self, tag_id: int, start: datetime, end: datetime) -> list[Point]:
        low, high = self.series.tick_after(start), self.series.tick_after(end)
        return self._points(tag_id, f"time >= {low} and time < {high}")

    def last(self, tag_id: int, at: datetime, limit: int) -> list[Point]:
        where = f"time <= {self.series.tick(at)} order by time desc limit {int(limit)}"
        return self._points(tag_id, where)[::-1]

    def _points(self, tag_id: int, where: str) -> list[Point]:
        rows = self.series.query(
            f"select value, quality from {self.raw}.t{int(tag_id)} where {where}"
        )
        if not rows.times:
            return []
        value, quality = (rows.columns[f"{self.raw}.t{tag_id}.{c}"] for c in ("value", "quality"))
        return [
            (self.series.moment(t), float(v), Quality(q))
            for t, v, q in zip(rows.times, value, quality, strict=True)
        ]

    def last_many(self, tag_ids: Sequence[int], at: datetime, limit: int) -> dict[int, list[Point]]:
        result: dict[int, list[Point]] = {t: [] for t in tag_ids}
        if limit == 1:
            for ids in _chunks(tag_ids, _TAGS):
                result |= self._latest(ids, at)
            return result
        high = self.series.tick(at)
        short = list(tag_ids)
        for reach in _REACH:
            low = self.series.tick(at - limit * reach)
            for ids in _chunks(short, _TAGS):
                rows = self.series.query(
                    f"select value, quality from {self._devices(ids)} "
                    f"where time > {low} and time <= {high} align by device"
                )
                for tag_id, points in self._grouped(rows).items():
                    result[tag_id] = points[-limit:]
            short = [t for t in short if len(result[t]) < limit]
            if not short:
                return result
        # Tags that never had a sample are common (registered, not yet connected).
        slow = [t for ids in _chunks(short, _TAGS) for t in self._latest(ids, at)]
        with ThreadPoolExecutor(_READERS) as pool:
            result |= zip(slow, pool.map(lambda t: self.last(t, at, limit), slow), strict=True)
        return result

    def _latest(self, tag_ids: Sequence[int], at: datetime) -> dict[int, list[Point]]:
        """The last sample of each tag that has one, from the files' statistics."""
        rows = self.series.query(
            "select last_value(value), last_value(quality), max_time(value) "
            f"from {self._devices(tag_ids)} where time <= {self.series.tick(at)} align by device"
        )
        c = rows.columns
        return {
            tag: [(self.series.moment(t), float(v), Quality(q))]
            for tag, v, q, t in zip(
                self._tags(rows),
                c.get("last_value(value)", []),
                c.get("last_value(quality)", []),
                c.get("max_time(value)", []),
                strict=True,
            )
            if t is not None
        }

    def _grouped(self, rows: SeriesRows) -> dict[int, list[Point]]:
        out: dict[int, list[Point]] = {}
        columns = rows.columns.get("value", []), rows.columns.get("quality", [])
        for tag, t, v, q in zip(self._tags(rows), rows.times, *columns, strict=True):
            out.setdefault(tag, []).append((self.series.moment(t), float(v), Quality(q)))
        return out

    def counts(self, since: datetime, until: datetime | None = None) -> dict[int, int]:
        where = f"time >= {self.series.tick_after(since)}"
        if until is not None:
            where += f" and time <= {self.series.tick(until)}"
        return self._counts(f"{self.raw}.* where {where}")

    def total(self, tag_ids: Sequence[int] | None) -> int:
        if tag_ids is None:
            return sum(self._counts(f"{self.raw}.*").values())
        return sum(
            sum(self._counts(self._devices(ids)).values()) for ids in _chunks(tag_ids, _TAGS)
        )

    def _counts(self, source: str) -> dict[int, int]:
        rows = self.series.query(f"select count(value) from {source} align by device")
        counts = rows.columns.get("count(value)", [])
        return {t: int(n) for t, n in zip(self._tags(rows), counts, strict=True) if n}

    def newest(self) -> datetime | None:
        rows = self.series.query(f"select max_time(value) from {self.raw}.* align by device")
        found = [t for t in rows.columns.get("max_time(value)", []) if t is not None]
        return self.series.moment(max(found)) if found else None

    def with_history(self, tag_ids: Sequence[int]) -> set[int]:
        found: set[int] = set()
        for ids in _chunks(tag_ids, _TAGS):
            names = self.series.query(f"select last value from {self._devices(ids)}").columns
            found |= {int(name.rsplit(".", 2)[1][1:]) for name in names.get("Timeseries", [])}
        return found

    def trend(
        self, tag_id: int, start: datetime, end: datetime, hours: int
    ) -> list[tuple[datetime, float]]:
        device = f"{self.hourly}.t{int(tag_id)}"
        low, high = self.series.tick_after(start), self.series.tick_after(end)
        rows = self.series.query(
            f"select n, value_mean from {device} where time >= {low} and time < {high}"
        )
        if not rows.times:
            return []
        step = timedelta(hours=hours)
        sums: dict[datetime, tuple[float, int]] = {}
        columns = rows.columns[f"{device}.n"], rows.columns[f"{device}.value_mean"]
        for t, n, mean in zip(rows.times, *columns, strict=True):
            bucket = _BINS_FROM + (self.series.moment(t) - _BINS_FROM) // step * step
            total, count = sums.get(bucket, (0.0, 0))
            sums[bucket] = total + mean * n, count + n
        return [(bucket, total / n) for bucket, (total, n) in sorted(sums.items())]

    def coverage(self) -> list[TagCoverage]:
        # Hours more than two apart have at least two whole hours without a sample between.
        rows = self.series.query(
            f"select sum(n), min_time(n), max_time(n) from {self.hourly}.* "
            "group by session(2h) align by device"
        )
        c = rows.columns
        out: dict[int, TagCoverage] = {}
        for tag, n, first, last in zip(
            self._tags(rows),
            c.get("sum(n)", []),
            c.get("min_time(n)", []),
            c.get("max_time(n)", []),
            strict=True,
        ):
            until, seen = self.series.moment(last) + HOUR, out.get(tag)
            if seen is None:
                out[tag] = TagCoverage(tag, self.series.moment(first), until, int(n), 0)
            else:
                out[tag] = TagCoverage(
                    tag, seen.first_ts, until, seen.samples + int(n), seen.gaps + 1
                )
        return list(out.values())

    # -------------------------------------------------------------- names

    def _devices(self, tag_ids: Iterable[int]) -> str:
        return ", ".join(f"{self.raw}.t{int(t)}" for t in tag_ids)

    def _tags(self, rows: SeriesRows) -> list[int]:
        return [int(name.rsplit(".", 1)[1][1:]) for name in rows.columns.get("Device", [])]


def _hour(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _chunks(items: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for first in range(0, len(items), size):
        yield items[first : first + size]
