"""Where raw samples and their hourly roll-ups are kept (ADR-0001).

One aligned device per tag in Apache IoTDB: `<database>.sample.t<tag id>` with value, quality
and code, and `<database>.sample_1h.t<tag id>` with the hourly roll-up.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
import numpy.typing as npt
import pandas as pd
from sqlalchemy.orm import Session

from pmp.core import RetainedTable, SeriesRows, TimeSeriesStore, series_of
from pmp.ingestion.domain import Quality

SAMPLES = RetainedTable("sample", "sample_1h", counted="value")  # the module's time series


def series_name(tag_id: int) -> str:
    """The device that holds a tag, in both branches of SAMPLES."""
    return f"t{int(tag_id)}"


type Point = tuple[datetime, float, Quality]
type Mean = tuple[datetime, float, int]  # start, mean, samples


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


@dataclass(frozen=True)
class LatestSamples:
    """The latest samples of many tags side by side, for rules that judge all of them at once:
    a row per tag, its newest sample in the last column. Where a tag has fewer samples than
    there are columns, the first ones are empty: no number, and the time 0."""

    row_of: Mapping[int, int]  # by tag ID
    ts: npt.NDArray[np.int64]  # nanoseconds since 1970, exact to the microsecond
    value: npt.NDArray[np.float64]
    quality: npt.NDArray[np.int8]
    count: npt.NDArray[np.int64]  # how many samples each tag has


FRAME_COLUMNS = ["tag_id", "ts", "value", "quality", "quality_code"]


def store_of(session: Session) -> Samples:
    return Samples(series_of(session))


MEASUREMENTS = (("value", "DOUBLE"), ("quality", "INT32"), ("code", "INT64"))
HOUR = timedelta(hours=1)
_BINS_FROM = datetime(2000, 1, 1, tzinfo=UTC)  # where multi-hour trend bins are counted from
_ROWS = 20_000  # rows sent in one request
_TAGS = 500  # tags named in one statement
# How far back to look for the last samples, per sample asked for: enough for a tag every
# 10 s, then every minute, then every 6 minutes.
_REACH = (timedelta(seconds=10), timedelta(minutes=1), timedelta(minutes=6))
_ORDINARY = _REACH[1]  # what has fewer samples than asked for so far back is slow, silent or new
_READERS = 8
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)


class Samples:
    """Times are kept to the server's precision, normally the millisecond."""

    def __init__(self, series: TimeSeriesStore) -> None:
        self.series = series
        self.raw = f"{series.database}.sample"
        self.hourly = f"{series.database}.sample_1h"

    # -------------------------------------------------------------- writing

    def write(self, rows: Sequence[SampleRow], *, overwrite: bool = True) -> None:
        """Store rows keyed on (tag_id, ts); the last of two equal keys wins."""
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
        """Store a frame of FRAME_COLUMNS, unique on (tag_id, ts). Returns how many were
        new and how many existed; those are replaced with `overwrite`, else left alone."""
        ticked = self._ticked(frame)
        stored = self._stored(ticked)
        self._insert(ticked if overwrite else ticked[~stored])
        new = int((~stored).sum())
        return new, len(frame) - new

    def existing(self, frame: pd.DataFrame) -> int:
        """How many of the frame's (tag_id, ts) are stored. Writes nothing."""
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

    def replace(
        self, tag_id: int, start: datetime, end: datetime, rows: Sequence[SampleRow]
    ) -> None:
        """Make `rows` all there is of one tag in [start, end), its roll-up included."""
        device = f"{self.raw}.t{int(tag_id)}"
        low, high = self.series.tick_after(start), self.series.tick_after(end)
        kept = {self.series.tick(r.ts) for r in rows}
        stored = self.series.query(
            f"select value from {device} where time >= {low} and time < {high}"
        ).times
        if not kept.issuperset(stored):
            self.series.execute(f"delete from {device}.* where time >= {low} and time < {high}")
            first, last = self.series.tick(_hour(start)), self.series.tick_after(end)
            self.series.execute(
                f"delete from {self.hourly}.t{int(tag_id)}.* "
                f"where time >= {first} and time < {last}"
            )
        if rows:
            self.write(rows)
        self.refresh(start, end - timedelta(microseconds=1), tag_id)

    def erase(self, tag_id: int, before: datetime | None = None) -> None:
        """Forget one tag's samples and roll-up, or those before a time."""
        where = f" where time < {self.series.tick_after(before)}" if before else ""
        for branch in (self.raw, self.hourly):
            series = f"{branch}.t{int(tag_id)}.*"
            if self.series.has(series):
                what = "timeseries" if before is None else "from"
                self.series.execute(f"delete {what} {series}{where}")

    def refresh(self, start: datetime, end: datetime, tag_id: int | None = None) -> None:
        """Recalculate the hourly roll-up for the hours [start, end] touches, of every tag or
        of one. Hours without raw samples are left as they are: the roll-up is kept longer
        than the samples."""
        low = self.series.tick(_hour(start))
        high = self.series.tick(_hour(end) + HOUR)
        device = "*" if tag_id is None else f"t{int(tag_id)}"
        self.series.query(
            "select count(value), avg(value), min_value(value), max_value(value) "
            f"into {self.hourly}.::(n, value_mean, value_min, value_max) "
            f"from {self.raw}.{device} group by ([{low}, {high}), 1h) "
            "having count(value) > 0 align by device"
        )

    # -------------------------------------------------------------- reading

    def read(self, tag_id: int, start: datetime, end: datetime) -> list[Point]:
        """One tag in [start, end), oldest first."""
        low, high = self.series.tick_after(start), self.series.tick_after(end)
        return self._points(tag_id, f"time >= {low} and time < {high}")

    def last(self, tag_id: int, at: datetime, limit: int) -> list[Point]:
        """The latest `limit` samples at or before `at`, oldest first."""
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
        """`last` for many tags; every tag asked for has an entry."""
        result: dict[int, list[Point]] = {t: [] for t in tag_ids}
        if limit == 1:
            for ids in _chunks(tag_ids, _TAGS):
                result |= self._latest(ids, at)
            return result
        high = self.series.tick(at)
        short = list(tag_ids)
        for reach in _REACH:
            since = at - limit * reach
            for ids in _chunks(short, _TAGS):
                rows = self.series.query(
                    f"select value, quality from {self._devices(ids)} "
                    f"where time > {self.series.tick(since)} and time <= {high} align by device"
                )
                for tag_id, points in self._grouped(rows).items():
                    result[tag_id] = points[-limit:]
            short = [t for t in short if len(result[t]) < limit]
            if reach == _ORDINARY:
                short = self._begun_before(short, since)
            if not short:
                return result
        return result | self._last_apart(short, at, limit)

    def _begun_before(self, tag_ids: Sequence[int], since: datetime) -> list[int]:
        """Those that have samples from `since` or before. New ones, and those that never had a
        sample (registered, not yet connected), have no more than what was read after it."""
        begins = self.first(tag_ids)
        return [t for t in tag_ids if t in begins and begins[t] <= since]

    def _last_apart(
        self, tag_ids: Sequence[int], at: datetime, limit: int
    ) -> dict[int, list[Point]]:
        """`last` for tags that are silent or slow. A gateway that stops makes all its tags
        silent at once, so they are looked for together, back from the last sample each of them
        has; only what sends rarely is read one by one."""
        newest = {
            t: points[0][0]
            for ids in _chunks(tag_ids, _TAGS)
            for t, points in self._latest(ids, at).items()
        }
        short = sorted(newest, key=lambda t: newest[t])
        found: dict[int, list[Point]] = {}
        for reach in _REACH if len(short) > _READERS else ():
            for ids in _near(short, newest, limit * reach):
                rows = self.series.query(
                    f"select value, quality from {self._devices(ids)} "
                    f"where time > {self.series.tick(newest[ids[0]] - limit * reach)} "
                    f"and time <= {self.series.tick(newest[ids[-1]])} align by device"
                )
                found |= {t: points[-limit:] for t, points in self._grouped(rows).items()}
            short = [t for t in short if len(found.get(t, ())) < limit]
        with ThreadPoolExecutor(_READERS) as pool:
            return found | dict(
                zip(short, pool.map(lambda t: self.last(t, at, limit), short), strict=True)
            )

    def last_side_by_side(self, tag_ids: Sequence[int], at: datetime, limit: int) -> LatestSamples:
        """The same as `last_many`, without an object for each sample."""
        size = (len(tag_ids), limit)
        found = LatestSamples(
            {t: i for i, t in enumerate(tag_ids)},
            np.zeros(size, dtype=np.int64),
            np.full(size, np.nan),
            np.zeros(size, dtype=np.int8),
            np.zeros(len(tag_ids), dtype=np.int64),
        )
        high = self.series.tick(at)
        short = list(tag_ids)
        for reach in _REACH:
            since = at - limit * reach
            for ids in _chunks(short, _TAGS):
                self._put_latest(
                    found,
                    self.series.query(
                        f"select value, quality from {self._devices(ids)} "
                        f"where time > {self.series.tick(since)} and time <= {high} align by device"
                    ),
                )
            short = [t for t in short if found.count[found.row_of[t]] < limit]
            if reach == _ORDINARY:
                short = self._begun_before(short, since)
            if not short:
                return found
        for tag_id, points in self._last_apart(short, at, limit).items():
            row, n = found.row_of[tag_id], len(points)
            if n:
                found.ts[row, -n:] = [(t - _EPOCH) // _MICROSECOND * 1000 for t, _, _ in points]
                found.value[row, -n:] = [v for _, v, _ in points]
                found.quality[row, -n:] = [int(q) for _, _, q in points]
                found.count[row] = n
        return found

    def _put_latest(self, found: LatestSamples, rows: SeriesRows) -> None:
        if not rows.times:
            return
        limit = found.ts.shape[1]
        per_tick = 1_000_000_000 // self.series.ticks
        ts = np.array(rows.times, dtype=np.int64) * per_tick // 1000 * 1000
        value = np.array(rows.columns["value"], dtype=np.float64)
        quality = np.array(rows.columns["quality"], dtype=np.int8)
        end = 0
        for device, n in Counter(rows.columns["Device"]).items():  # in blocks, as asked for
            end += n
            row, kept = found.row_of[int(device.rsplit(".", 1)[1][1:])], min(n, limit)
            found.ts[row, -kept:] = ts[end - kept : end]
            found.value[row, -kept:] = value[end - kept : end]
            found.quality[row, -kept:] = quality[end - kept : end]
            found.count[row] = kept

    def after(
        self, tag_ids: Sequence[int], after: datetime, until: datetime
    ) -> dict[int, list[Point]]:
        """Many tags after `after` up to and including `until`, oldest first. Tags without
        a sample there are left out."""
        found: dict[int, list[Point]] = {}
        for ids in _chunks(tag_ids, _TAGS):
            found |= self._grouped(
                self.series.query(
                    f"select value, quality from {self._devices(ids)} where "
                    f"time > {self.series.tick(after)} and time <= {self.series.tick(until)} "
                    "align by device"
                )
            )
        return found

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
        """Samples per tag from `since` up to and including `until`."""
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

    def total_since(self, since: datetime) -> int:
        """Samples of all tags together from `since` on."""
        rows = self.series.query(
            f"select count(value) from {self.raw}.* where time >= {self.series.tick_after(since)} "
            f"group by level = {self.raw.count('.')}"
        )
        return sum(int(n) for column in rows.columns.values() for n in column if n)

    def first(self, tag_ids: Sequence[int]) -> dict[int, datetime]:
        """When each tag's raw samples begin, for those that have any."""
        out: dict[int, datetime] = {}
        for ids in _chunks(tag_ids, _TAGS):
            rows = self.series.query(
                f"select min_time(value) from {self._devices(ids)} align by device"
            )
            times = rows.columns.get("min_time(value)", [])
            out |= {
                tag: self.series.moment(t)
                for tag, t in zip(self._tags(rows), times, strict=True)
                if t is not None
            }
        return out

    def newest(self) -> datetime | None:
        return max(self.newest_by_tag().values(), default=None)

    def newest_by_tag(self) -> dict[int, datetime]:
        """When each tag last sent, from IoTDB's cache of last values: one quick question for
        thousands of tags."""
        rows = self.series.query(f"select last value from {self.raw}.*")
        names = rows.columns.get("Timeseries", [])
        return {
            int(name.rsplit(".", 2)[1][1:]): self.series.moment(t)
            for name, t in zip(names, rows.times, strict=True)
        }

    def with_history(self, tag_ids: Sequence[int]) -> set[int]:
        found: set[int] = set()
        for ids in _chunks(tag_ids, _TAGS):
            names = self.series.query(f"select last value from {self._devices(ids)}").columns
            found |= {int(name.rsplit(".", 2)[1][1:]) for name in names.get("Timeseries", [])}
        return found

    def trend(
        self, tag_id: int, start: datetime, end: datetime, hours: int
    ) -> list[tuple[datetime, float]]:
        """Means over `hours` hours from the hourly roll-up, for hours in [start, end)."""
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

    def means(
        self, tag_ids: Sequence[int], start: datetime, end: datetime, step_s: int | None
    ) -> dict[int, list[Mean]]:
        """Means over `step_s` seconds from `start` of what is not Bad; None: the whole hours
        of the roll-up, which has every sample in it. Steps without a sample are left out."""
        low, high = self.series.tick_after(start), self.series.tick_after(end)
        found: dict[int, list[Mean]] = {t: [] for t in tag_ids}
        names = ("value_mean", "n") if step_s is None else ("avg(value)", "count(value)")
        for ids in _chunks(tag_ids, _TAGS):
            if step_s is None:
                devices = ", ".join(f"{self.hourly}.t{int(t)}" for t in ids)
                how = f"where time >= {low} and time < {high}"
            else:
                devices = self._devices(ids)
                how = (
                    f"where quality != {Quality.BAD.value} "
                    f"group by ([{low}, {high}), {int(step_s)}s) having count(value) > 0"
                )
            rows = self.series.query(
                f"select {', '.join(names)} from {devices} {how} align by device"
            )
            columns = (rows.columns.get(n, []) for n in names)
            for tag, t, mean, n in zip(self._tags(rows), rows.times, *columns, strict=True):
                found[tag].append((self.series.moment(t), float(mean), int(n)))
        return found

    def coverage(self, tag_ids: Sequence[int] | None = None) -> list[TagCoverage]:
        """Counted from the hourly roll-up, for every tag or for these. The time it takes
        grows with what is stored: pages read `tag_coverage`, which is kept."""
        if tag_ids is None:
            return self._coverage(f"{self.hourly}.*")
        return [
            c
            for ids in _chunks(tag_ids, _TAGS)
            for c in self._coverage(", ".join(f"{self.hourly}.t{int(t)}" for t in ids))
        ]

    def _coverage(self, devices: str) -> list[TagCoverage]:
        # Hours more than two apart have at least two whole hours without a sample between.
        rows = self.series.query(
            f"select sum(n), min_time(n), max_time(n) from {devices} "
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


def _near(
    tag_ids: Sequence[int], newest: Mapping[int, datetime], within: timedelta
) -> Iterator[Sequence[int]]:
    """Runs of two and more tags, given by their newest sample, whose newest samples lie
    `within` of each other: one period that is not much longer than what each of them needs."""
    first = 0
    for i, tag_id in enumerate([*tag_ids, None]):
        full = i - first == _TAGS
        if tag_id is None or full or newest[tag_id] - newest[tag_ids[first]] > within:
            if i - first > 1:
                yield tag_ids[first:i]
            first = i
