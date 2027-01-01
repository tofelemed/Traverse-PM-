"""Scores and sensor outputs in Apache IoTDB (ADR-0001).

Under PMP's database, one aligned device per series:

- `score.m<model>.v<version>` and its hourly roll-up `score_1h.m<model>.v<version>`;
- `sensor_output.v<version>.t<tag>` and `sensor_output_1h.v<version>.t<tag>`;
- the same four with the prefix `shadow_` for a version scored in shadow (pmp.scoring.shadow).

A cycle is written here before the PostgreSQL transaction that holds its alerts and the
model's runtime status. That status is the record of completion: a cycle counts once it is
there. If the transaction fails, the cycle is scored again and what is here is replaced.

IoTDB keeps the old value where a null is written over it, so a row that may exist already
is deleted before it is written again.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence, Set
from datetime import datetime, timedelta
from itertools import groupby
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import Database, SeriesRows, TimeSeriesStore, series_of
from pmp.scoring.models import RuntimeStatusRow
from pmp.scoring.store import (
    OUTPUT_SERIES,
    RUNNING,
    SCORE_SERIES,
    LatestScore,
    OutputRecord,
    Row,
    ScoreRecord,
    StatusRun,
    UnusedRun,
)

_SCORE = (
    ("status", "TEXT"),
    ("band", "TEXT"),
    ("di", "DOUBLE"),
    ("health", "DOUBLE"),
    ("coverage", "DOUBLE"),
    ("envelope", "BOOLEAN"),
    ("reason", "TEXT"),
    ("state", "TEXT"),  # what a run of cycles has in common (_state)
)
_OUTPUT = (
    ("actual", "DOUBLE"),
    ("predicted", "DOUBLE"),
    ("residual", "DOUBLE"),
    ("q", "DOUBLE"),
    ("z", "DOUBLE"),
    ("contribution", "DOUBLE"),
    ("dq_status", "TEXT"),
    ("dq_rule", "TEXT"),
    ("used", "BOOLEAN"),
    ("state", "TEXT"),  # empty when used, else the status and rule that kept it out
)
_OUTSIDE = f"{RUNNING}|outside"
_ROWS = 20_000  # rows sent in one request
_NAMES = 500  # devices or times named in one statement
_SPAN = timedelta(days=1)  # rolled up in one statement: 7 million rows of 5,000 sensors
_HOUR_S = 3600
_QUARTER_S = 900


def score_store(session: Session, *, shadow: bool = False) -> SeriesScores:
    """The scores of versions in service, or those made in shadow. They are kept apart, so
    a shadow score never reaches a screen, an alert or a report of the version in service."""
    return SeriesScores(session, series_of(session), "shadow_" if shadow else "")


class SeriesScores:
    """Cycles of one version are added oldest first, by one worker at a time."""

    def __init__(self, session: Session, series: TimeSeriesStore, prefix: str = "") -> None:
        self.session = session
        self.series = series
        self.prefix = prefix
        self.scores = f"{series.database}.{prefix}score"
        self.outputs = f"{series.database}.{prefix}sensor_output"

    # -------------------------------------------------------------- writing

    def is_new(self, model_id: int, version_id: int, ts: datetime) -> bool:
        """Whether the live cycle at `ts` has not been completed yet."""
        return is_new(self.session.get(RuntimeStatusRow, model_id), version_id, ts)

    def left_over(self, ts: datetime) -> Set[int]:
        """The versions with a score at `ts`. Before a cycle is scored, there are some only
        after a failure; asked once for all models."""
        return {
            _id(names[-1])
            for _, names, _ in self._records(
                f"select status from {self.scores}.*.* "
                f"where time = {self.series.tick(ts)} align by device"
            )
        }

    def add(
        self, records: ScoreRecord | Sequence[ScoreRecord], left_over: Set[int] | None = None
    ) -> bool:
        """Store the live cycle of one version or of several, each once. False if all were
        completed before."""
        given = [records] if isinstance(records, ScoreRecord) else records
        new = [r for r in given if self.is_new(r.model_id, r.version_id, r.ts)]
        for r in new:
            at = f"time = {self.series.tick(r.ts)}"
            # The score goes first and the outputs after it, so a score that is not there says
            # that nothing of this cycle is.
            device = self._score(r.model_id, r.version_id)
            there = (
                r.version_id in left_over
                if left_over is not None
                else bool(self.series.query(f"select status from {device} where {at}").times)
            )
            if there:
                self._delete(r.model_id, r.version_id, at)
        self._insert(new)
        return bool(new)

    def replace(
        self,
        model_id: int,
        version_id: int,
        start: datetime,
        end: datetime,
        records: Sequence[ScoreRecord],
    ) -> int:
        """Put `records` in place of all the version has in [start, end); returns how many
        cycles were there."""
        period = self._period(start, end)
        found = self._records(
            f"select count(status) from {self._score(model_id, version_id)} "
            f"where {period} align by device"
        )
        self._delete(model_id, version_id, period)
        self._insert(records)
        return sum(int(r["count(status)"]) for _, _, r in found)

    def scored(
        self, model_id: int, version_id: int, start: datetime, end: datetime
    ) -> set[datetime]:
        """The cycles in [start, end) that have a score."""
        times = self.series.query(
            f"select status from {self._score(model_id, version_id)} "
            f"where {self._period(start, end)}"
        ).times
        return {self.series.moment(t) for t in times}

    def fill(
        self,
        model_id: int,
        version_id: int,
        start: datetime,
        end: datetime,
        records: Sequence[ScoreRecord],
    ) -> int:
        """Add those of `records`, all in [start, end), that have no score yet; returns how
        many. The score goes last here, so after a failure it says what is still to do."""
        there = self.scored(model_id, version_id, start, end)
        missing = [r for r in records if r.ts not in there]
        left_over = {
            tick
            for tick, _, _ in self._records(
                f"select used from {self.outputs}.v{int(version_id)}.* "
                f"where {self._period(start, end)} align by device"
            )
        } & {self.series.tick(r.ts) for r in missing}
        for tick in sorted(left_over):
            self._delete(model_id, version_id, f"time = {tick}")
        self._insert_outputs(missing)
        self._insert_scores(missing)
        return len(missing)

    def _delete(self, model_id: int, version_id: int, where: str) -> None:
        self.series.execute(
            f"delete from {self._score(model_id, version_id)}.*, "
            f"{self.outputs}.v{int(version_id)}.*.* where {where}"
        )

    def _insert(self, records: Sequence[ScoreRecord]) -> None:
        self._insert_scores(records)
        self._insert_outputs(records)

    def _insert_scores(self, records: Sequence[ScoreRecord]) -> None:
        for part in _chunks(records, _ROWS):
            self.series.insert(
                _SCORE,
                [self._score(r.model_id, r.version_id) for r in part],
                [self.series.tick(r.ts) for r in part],
                [
                    (
                        r.status,
                        r.band,
                        _finite(r.di),
                        _finite(r.health),
                        r.coverage,
                        r.envelope_flag,
                        r.reason,
                        _state(r),
                    )
                    for r in part
                ],
            )

    def _insert_outputs(self, records: Sequence[ScoreRecord]) -> None:
        rows = [(r, o) for r in records for o in r.outputs]
        for some in _chunks(rows, _ROWS):
            self.series.insert(
                _OUTPUT,
                [f"{self.outputs}.v{r.version_id}.t{o.tag_id}" for r, o in some],
                [self.series.tick(r.ts) for r, _ in some],
                [
                    (
                        *(_finite(getattr(o, name)) for name in (*OUTPUT_SERIES, "contribution")),
                        o.dq_status,
                        o.dq_rule,
                        o.used,
                        "" if o.used else f"{o.dq_status}|{o.dq_rule or ''}",
                    )
                    for _, o in some
                ],
            )

    def refresh(
        self, start: datetime, end: datetime, version: tuple[int, int] | None = None
    ) -> None:
        """Recalculate the roll-ups for the hours [start, end] touches, where there are
        cycles, of all versions or one. Roll-ups of older hours stay: they are kept longer
        than the cycles.

        A series without a single value does not exist in IoTDB (a version that never had
        enough data has no deviation index), and `select into` refuses one that is missing."""
        low = self._floor(start, _HOUR_S)
        high = self._floor(end, _HOUR_S) + _HOUR_S * self.series.ticks
        level = self.series.database.count(".") + 2  # the node after `score`
        scores, outputs = f"{self.scores}.*.*", f"{self.outputs}.*.*"
        if version is not None:
            scores, outputs = self._score(*version), f"{self.outputs}.v{int(version[1])}.*"
        for name, source, columns, counted in (
            ("score", scores, SCORE_SERIES, "coverage"),
            ("sensor_output", outputs, OUTPUT_SERIES, "used"),
        ):
            known = [c for c in columns if self.series.has(f"{source}.{c}")]
            if not self.series.has(f"{source}.{counted}"):
                continue
            values = ", ".join(
                [f"count({counted})", *(f"min_value({c}), max_value({c})" for c in known)]
            )
            targets = ", ".join(["n", *(f"{c}_min, {c}_max" for c in known)])
            self.series.query(
                f"select {values} "
                f"into {self.series.database}.{self.prefix}{name}_1h.${{{level}}}.::({targets}) "
                f"from {source} group by ([{low}, {high}), 1h) "
                f"having count({counted}) > 0 align by device"
            )
        if not self.prefix:
            self._count_running(scores, low, high)

    def _count_running(self, source: str, low: int, high: int) -> None:
        """Into the roll-up: how many cycles of each hour were scored normally."""
        if self.series.has(f"{source}.status"):
            level = self.series.database.count(".") + 2
            self.series.query(
                f"select count(status) into {self.scores}_1h.${{{level}}}.::(running) "
                f"from {source} where status = '{RUNNING}' "
                f"group by ([{low}, {high}), 1h) having count(status) > 0 align by device"
            )

    def _counted_hours(self) -> tuple[int, int] | None:
        """The first and the last hour `running` was counted for."""
        rows = self._records(
            f"select min_time(running), max_time(running) from {self.scores}_1h.*.* align by device"
        )
        first = [r["min_time(running)"] for _, _, r in rows if r["min_time(running)"] is not None]
        last = [r["max_time(running)"] for _, _, r in rows if r["max_time(running)"] is not None]
        return (min(first), max(last)) if first and last else None

    def count_older_hours(self) -> None:
        """Hours rolled up before `running` was counted (release 0.2) get it once."""
        known = self._counted_hours()
        rows = self._records(f"select min_time(status) from {self.scores}.*.* align by device")
        begins = [r["min_time(status)"] for _, _, r in rows if r["min_time(status)"] is not None]
        if known is None or not begins:
            return
        hour = _HOUR_S * self.series.ticks
        span = 30 * 24 * hour
        high, first = known[0], min(begins) // hour * hour
        while high > first:  # the newest first, so that what is counted stays in one piece
            low = max(first, high - span)
            self._count_running(f"{self.scores}.*.*", low, high)
            high = low

    def forget_hours(self, model_id: int, version_id: int, start: datetime, end: datetime) -> None:
        """Drop a version's roll-ups for the hours [start, end) touches, before they are
        recalculated from other cycles (a null would not replace a value)."""
        low, high = self._floor(start, _HOUR_S), self.series.tick_after(end)
        self.series.execute(
            f"delete from {self.scores}_1h.m{int(model_id)}.v{int(version_id)}.*, "
            f"{self.outputs}_1h.v{int(version_id)}.*.* where time >= {low} and time < {high}"
        )

    # -------------------------------------------------------------- reading

    def last_cycles(self) -> dict[int, datetime]:
        """The latest cycle per version."""
        rows = self.session.execute(
            select(RuntimeStatusRow.version_id, RuntimeStatusRow.last_cycle)
        )
        return {int(v): ts for v, ts in rows if v is not None and ts is not None}

    def scores_at(
        self, cycles: Sequence[tuple[int, int, datetime]]
    ) -> dict[tuple[int, datetime], LatestScore]:
        """The scores of (model, version, time), by version and time."""
        wanted = {(v, self.series.tick(ts)): (v, ts) for _, v, ts in cycles}
        out: dict[tuple[int, datetime], LatestScore] = {}
        for some in _chunks(list(cycles), _NAMES):
            devices = ", ".join(sorted({self._score(m, v) for m, v, _ in some}))
            times = " or ".join(
                f"time = {t}" for t in sorted({self.series.tick(ts) for *_, ts in some})
            )
            for tick, names, r in self._records(
                f"select band, di, health from {devices} where {times} align by device"
            ):
                key = wanted.get((_id(names[-1]), tick))
                if key is not None:
                    out[key] = LatestScore(r["band"], r["di"], r["health"])
        return out

    def score_rows(
        self,
        model_id: int,
        version_id: int | None,
        start: datetime,
        end: datetime,
        bucket_s: float | None,
        hourly: bool,
    ) -> list[Row]:
        """DI and Health in [start, end), oldest first: `ts` and the values, or with
        `bucket_s` the bucket's start and `<name>_min` and `<name>_max`, from the hourly
        roll-up if `hourly`. Buckets without a cycle are left out."""
        branch = f"{self.scores}_1h" if hourly else self.scores
        version = "*" if version_id is None else f"v{int(version_id)}"
        source = f"{branch}.m{int(model_id)}.{version}"
        rows = self._trend(source, SCORE_SERIES, "coverage", start, end, bucket_s, hourly)
        return _merged((r for _, r in rows), SCORE_SERIES, bucket_s is not None)

    def score_rows_of(
        self,
        model_ids: Sequence[int],
        start: datetime,
        end: datetime,
        bucket_s: float | None,
        hourly: bool,
    ) -> dict[int, list[Row]]:
        """The same for several models at once, each over all its versions."""
        branch = f"{self.scores}_1h" if hourly else self.scores
        found: dict[int, list[Row]] = {m: [] for m in model_ids}
        for models in _chunks(model_ids, _NAMES):
            source = ", ".join(f"{branch}.m{int(m)}.*" for m in models)
            for names, row in self._trend(
                source, SCORE_SERIES, "coverage", start, end, bucket_s, hourly
            ):
                found[_id(names[-2])].append(row)
        return {m: _merged(rows, SCORE_SERIES, bucket_s is not None) for m, rows in found.items()}

    def output_rows(
        self,
        version_ids: Sequence[int],
        tag_ids: Sequence[int],
        start: datetime,
        end: datetime,
        bucket_s: float | None,
        hourly: bool,
    ) -> dict[int, list[Row]]:
        """The same for OUTPUT_SERIES per tag."""
        found: dict[int, list[Row]] = {t: [] for t in tag_ids}
        branch = f"{self.outputs}_1h" if hourly else self.outputs
        for devices in _chunks(self._outputs(version_ids, tag_ids, branch), _NAMES):
            for names, row in self._trend(
                ", ".join(devices), OUTPUT_SERIES, "used", start, end, bucket_s, hourly
            ):
                found[_id(names[-1])].append(row)
        return {t: _merged(rows, OUTPUT_SERIES, bucket_s is not None) for t, rows in found.items()}

    def _trend(
        self,
        source: str,
        series: Sequence[str],
        counted: str,
        start: datetime,
        end: datetime,
        bucket_s: float | None,
        hourly: bool,
    ) -> Iterator[tuple[list[str], Row]]:
        if bucket_s is None:
            for tick, names, r in self._records(
                # A row whose fields are all empty is left out, hence the counted one.
                f"select {counted}, {', '.join(series)} from {source} "
                f"where {self._period(start, end)} align by device"
            ):
                yield names, {"ts": self.series.moment(tick), **{n: r[n] for n in series}}
            return
        low, high = ("_min", "_max") if hourly else ("", "")
        values = ", ".join(f"min_value({n}{low}), max_value({n}{high})" for n in series)
        first, last = self.series.tick_after(start), self.series.tick_after(end)
        for tick, names, r in self._records(
            f"select {values} from {source} "
            f"group by ([{first}, {last}), {round(bucket_s * 1000)}ms) "
            f"having count({'n' if hourly else counted}) > 0 align by device"
        ):
            row: dict[str, Any] = {"ts": self.series.moment(tick)}
            for n in series:
                row[f"{n}_min"] = r[f"min_value({n}{low})"]
                row[f"{n}_max"] = r[f"max_value({n}{high})"]
            yield names, row

    def status_runs(
        self,
        model_id: int,
        version_id: int | None,
        start: datetime,
        end: datetime,
        gap_s: int,
        limit: int,
    ) -> list[StatusRun]:
        """Runs that were not Running, and Running ones outside the envelope. More than
        `gap_s` between two cycles ends a run. At most `limit` of each, oldest first."""
        version = "*" if version_id is None else f"v{int(version_id)}"
        source = f"{self.scores}.m{int(model_id)}.{version}"
        period = self._period(start, end)
        runs = self._runs(source, period)
        # A long pause between two cycles also ends a run. Only runs that are shown need
        # it, so the pauses are looked for among their cycles.
        spells: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for _, names, r in self._records(
            f"select min_time(state), max_time(state) from {source} "
            f"where {period} and state != '{RUNNING}' group by session({gap_s}s) align by device"
        ):
            spells[names[-1]].append((r["min_time(state)"], r["max_time(state)"]))
        pieces: list[tuple[int, int, str]] = []
        for names, first, last, state in runs:
            if state == RUNNING:
                pieces.append((first, last, state))
                continue
            pieces += [
                (max(first, a), min(last, b), state)
                for a, b in spells[names[-1]]
                if a <= last and b >= first
            ]
        gap = gap_s * self.series.ticks
        shown = [
            _status_run(self.series.moment(first), self.series.moment(last), state)
            for first, last, state in _joined(pieces, gap)
            if state != RUNNING
        ]
        return [r for r in shown if not r.outside][:limit] + [r for r in shown if r.outside][:limit]

    def unused_runs(
        self,
        version_ids: Sequence[int],
        tag_ids: Sequence[int],
        start: datetime,
        end: datetime,
    ) -> dict[int, list[UnusedRun]]:
        """Per tag, the runs of cycles whose value was not used, oldest first."""
        found: dict[int, list[tuple[int, int, str]]] = {t: [] for t in tag_ids}
        for devices in _chunks(self._outputs(version_ids, tag_ids, self.outputs), _NAMES):
            for names, first, last, state in self._runs(
                ", ".join(devices), self._period(start, end)
            ):
                found[_id(names[-1])].append((first, last, state))
        out: dict[int, list[UnusedRun]] = {}
        for tag_id, runs in found.items():
            out[tag_id] = []
            for first, last, state in _joined(runs, None):
                if state:
                    status, _, rule = state.partition("|")
                    a, b = self.series.moment(first), self.series.moment(last)
                    out[tag_id].append(UnusedRun(a, b, status, rule or None))
        return out

    def _runs(self, source: str, period: str) -> Iterator[tuple[list[str], int, int, str]]:
        """Consecutive rows of each device with the same state: first, last, state."""
        for _, names, r in self._records(
            "select first_value(state), min_time(state), max_time(state) "
            f"from {source} where {period} group by variation(state) align by device"
        ):
            yield names, r["min_time(state)"], r["max_time(state)"], r["first_value(state)"]

    def outputs_at(self, version_id: int, ts: datetime) -> list[OutputRecord]:
        names = [n for n, _ in _OUTPUT if n != "state"]
        rows = self._records(
            f"select {', '.join(names)} from {self.outputs}.v{int(version_id)}.* "
            f"where time = {self.series.tick(ts)} align by device"
        )
        found = [OutputRecord(_id(device[-1]), *(r[n] for n in names)) for _, device, r in rows]
        return sorted(found, key=lambda o: o.tag_id)

    def z_history(
        self, version_id: int, start: datetime, end: datetime, step_s: int
    ) -> list[tuple[datetime, int, float | None, bool]]:
        """(cycle, tag, z, used) at whole multiples of `step_s` in [start, end]."""
        step = step_s * self.series.ticks
        low, high = -(-self.series.tick_after(start) // step) * step, self.series.tick(end) + 1
        if low >= high:
            return []
        rows = self._records(
            f"select first_value(z), first_value(used) from {self.outputs}.v{int(version_id)}.* "
            f"group by ([{low}, {high}), 1ms, {int(step_s)}s) "
            "having count(used) > 0 align by device"
        )
        found = [
            (self.series.moment(t), _id(d[-1]), r["first_value(z)"], bool(r["first_value(used)"]))
            for t, d, r in rows
        ]
        return sorted(found, key=lambda f: f[:2])

    def quarter_hours(
        self, version_id: int, column: str, tag_id: int | None, start: datetime, end: datetime
    ) -> list[tuple[datetime, float]]:
        """15-minute means over (start, end] of the DI, or of a sensor's actual or residual
        where the sensor was used."""
        if tag_id is None:
            source, used = f"{self.scores}.*.v{int(version_id)}", ""
        else:
            source = f"{self.outputs}.v{int(version_id)}.t{int(tag_id)}"
            used = " and used = true"
        low = self._floor(start, _QUARTER_S)
        high = self._floor(end, _QUARTER_S) + _QUARTER_S * self.series.ticks
        rows = self._records(
            f"select avg({column}) from {source} where time > {self.series.tick(start)} "
            f"and time <= {self.series.tick(end)}{used} "
            f"group by ([{low}, {high}), 15m) having count({column}) > 0 align by device"
        )
        return [(self.series.moment(t), float(r[f"avg({column})"])) for t, _, r in rows]

    def evaluated(
        self, model_id: int, version_id: int, tag_ids: Sequence[int]
    ) -> tuple[list[datetime], list[str], list[float], dict[int, list[float]]]:
        """Every cycle of a version, oldest first: its time, status and DI, and |z| per
        tag; NaN where there was nothing an alert rule could judge."""
        rows = self._records(
            f"select status, di from {self._score(model_id, version_id)} align by device"
        )
        place = {tick: i for i, (tick, _, _) in enumerate(rows)}
        nan = math.nan
        z = {t: [nan] * len(rows) for t in tag_ids}
        for devices in _chunks(self._outputs([version_id], tag_ids, self.outputs), _NAMES):
            for tick, names, r in self._records(
                f"select z from {', '.join(devices)} where used = true align by device"
            ):
                if tick in place and r["z"] is not None:
                    z[_id(names[-1])][place[tick]] = abs(r["z"])
        return (
            [self.series.moment(tick) for tick, _, _ in rows],
            [r["status"] for _, _, r in rows],
            [nan if r["di"] is None else float(r["di"]) for _, _, r in rows],
            z,
        )

    def conditions(
        self, model_id: int, version_id: int, start: datetime, end: datetime
    ) -> list[tuple[str, str | None, bool | None, float | None]]:
        """Status, reason, whether outside the envelope, and DI of each cycle in [start, end)."""
        return [
            (r["status"], r["reason"], r["envelope"], r["di"])
            for _, _, r in self._records(
                f"select status, reason, envelope, di from {self._score(model_id, version_id)} "
                f"where {self._period(start, end)} align by device"
            )
        ]

    def latest_cycle(self, version_id: int, at: datetime | None, with_di: bool) -> datetime | None:
        """The newest cycle, at or before `at`, and with a DI if `with_di`."""
        name = f"max_time({'di' if with_di else 'status'})"
        until = "" if at is None else f" where time <= {self.series.tick(at)}"
        rows = self._records(
            f"select {name} from {self.scores}.*.v{int(version_id)}{until} align by device"
        )
        found = [r[name] for _, _, r in rows if r[name] is not None]
        return self.series.moment(max(found)) if found else None

    def running_cycles(self, start: datetime, end: datetime) -> dict[int, int]:
        """Running cycles in [start, end) per version: whole hours from the roll-up, the rest
        and the hours it does not have yet from the cycles."""
        hour = _HOUR_S * self.series.ticks
        begin, stop = self.series.tick_after(start), self.series.tick_after(end)
        low = high = begin
        if known := self._counted_hours():
            # The last hour may still be going on.
            low = max(-(-begin // hour) * hour, known[0])
            high = min(stop // hour * hour, known[1])
            if high <= low:
                low = high = begin
        counts: Counter[int] = Counter()
        if high > low:
            for _, names, r in self._records(
                f"select sum(running) from {self.scores}_1h.*.* "
                f"where time >= {low} and time < {high} align by device"
            ):
                counts[_id(names[-1])] += int(r["sum(running)"] or 0)
        for a, b in ((begin, low), (high, stop)):
            if b > a:
                for _, names, r in self._records(
                    f"select count(status) from {self.scores}.*.* "
                    f"where time >= {a} and time < {b} and status = '{RUNNING}' align by device"
                ):
                    counts[_id(names[-1])] += int(r["count(status)"])
        return {v: n for v, n in counts.items() if n}

    def outside_share(self, version_id: int, start: datetime, end: datetime) -> float | None:
        """The share of cycles in [start, end] outside the envelope, of those judged."""
        source = f"{self.scores}.*.v{int(version_id)}"
        period = f"time >= {self.series.tick_after(start)} and time <= {self.series.tick(end)}"

        def count(condition: str) -> int:
            rows = self._records(
                f"select count(envelope) from {source} where {period}{condition} align by device"
            )
            return sum(int(r["count(envelope)"] or 0) for _, _, r in rows)

        judged = count("")
        return count(" and envelope = true") / judged if judged else None

    # -------------------------------------------------------------- names and times

    def _score(self, model_id: int, version_id: int) -> str:
        return f"{self.scores}.m{int(model_id)}.v{int(version_id)}"

    def _outputs(
        self, version_ids: Sequence[int], tag_ids: Sequence[int], branch: str
    ) -> list[str]:
        return [f"{branch}.v{int(v)}.t{int(t)}" for v in version_ids for t in tag_ids]

    def _period(self, start: datetime, end: datetime) -> str:
        return f"time >= {self.series.tick_after(start)} and time < {self.series.tick_after(end)}"

    def _floor(self, moment: datetime, seconds: int) -> int:
        step = seconds * self.series.ticks
        return self.series.tick(moment) // step * step

    def _records(self, sql: str) -> list[tuple[int, list[str], _Values]]:
        """The rows of an `align by device` query: time (0 if it has none), the device's
        path and its values. The answer leaves out a measurement no device ever had a value
        for, such as the envelope of detectors without one; it reads as None."""
        rows: SeriesRows = self.series.query(sql)
        devices = rows.columns.pop("Device", [])
        times = rows.times or [0] * len(devices)
        names = list(rows.columns)
        return [
            (tick, device.split("."), _Values((n, rows.columns[n][i]) for n in names))
            for i, (tick, device) in enumerate(zip(times, devices, strict=True))
        ]


class _Values(dict[str, Any]):
    def __missing__(self, name: str) -> None:
        return None


def refresh_scores(
    database: Database,
    start: datetime,
    end: datetime,
    version: tuple[int, int] | None = None,
    *,
    shadow: bool = False,
) -> None:
    """Bring the hourly roll-ups up to date for the hours from `start` to `end`: the
    worker's regular update, or after the cycles of `version` (model, version)
    were replaced."""
    with database.session() as session:
        store = score_store(session, shadow=shadow)
        # A long period without a version: the worker has just started.
        catch_up = version is None and not shadow and end - start >= timedelta(days=1)
        if version is not None:
            store.forget_hours(*version, start, end)
        while start <= end:
            store.refresh(start, min(end, start + _SPAN), version)
            start += _SPAN
        if catch_up:
            store.count_older_hours()


def is_new(row: RuntimeStatusRow | None, version_id: int, ts: datetime) -> bool:
    """Whether the cycle at `ts` is not completed, by the model's status row."""
    return (
        row is None or row.version_id != version_id or row.last_cycle is None or row.last_cycle < ts
    )


def _state(record: ScoreRecord) -> str:
    if record.status == RUNNING:
        return _OUTSIDE if record.envelope_flag else RUNNING
    return f"{record.status}|{record.reason or ''}"


def _status_run(first: datetime, last: datetime, state: str) -> StatusRun:
    if state == _OUTSIDE:
        return StatusRun(first, last, RUNNING, None, True)
    status, _, reason = state.partition("|")
    return StatusRun(first, last, status, reason or None, False)


def _joined(
    runs: Iterable[tuple[int, int, str]], gap: int | None
) -> Iterator[tuple[int, int, str]]:
    """Runs in order of time. Those that follow each other with the same state, as when a
    new version takes over, are one, unless they are more than `gap` apart."""
    current: tuple[int, int, str] | None = None
    for first, last, state in sorted(runs):
        if (
            current is not None
            and state == current[2]
            and (gap is None or first - current[1] <= gap)
        ):
            current = current[0], max(current[1], last), state
            continue
        if current is not None:
            yield current
        current = first, last, state
    if current is not None:
        yield current


def _merged(rows: Iterable[Row], series: Sequence[str], buckets: bool) -> list[Row]:
    """Rows of several versions in order of time; a bucket they share becomes one."""
    ordered = sorted(rows, key=lambda r: r["ts"])
    if not buckets:
        return ordered
    out: list[Row] = []
    for ts, group in groupby(ordered, key=lambda r: r["ts"]):
        same = list(group)
        row: dict[str, Any] = {"ts": ts}
        for name in series:
            for key, pick in ((f"{name}_min", min), (f"{name}_max", max)):
                row[key] = pick((r[key] for r in same if r[key] is not None), default=None)
        out.append(row)
    return out


def _id(name: str) -> int:
    return int(name[1:])


def _finite(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def _chunks[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for first in range(0, len(items), size):
        yield items[first : first + size]
