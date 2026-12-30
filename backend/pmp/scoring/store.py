"""Where scores, sensor outputs and their hourly roll-ups are kept (ADR-0001).

One interface with two implementations: PostgreSQL with TimescaleDB (here) and Apache IoTDB
(`series.py`) for sessions that carry a time-series store. `trends.py` and `runtime.py` do
not know which. Tables: migrations 0007 and 0011.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple, Protocol

from sqlalchemy import delete, func, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pmp.scoring.models import ScoreRow, SensorOutputRow

SCORE_SERIES = ("di", "health")
OUTPUT_SERIES = ("actual", "predicted", "residual", "q", "z")
RUNNING = "Running"

type Row = Mapping[str, Any]


@dataclass(frozen=True)
class OutputRecord:
    """One sensor's outputs at one cycle, with its data-quality state (UCS §6.1)."""

    tag_id: int
    actual: float | None
    predicted: float | None
    residual: float | None
    q: float | None
    z: float | None
    contribution: float | None
    dq_status: str
    dq_rule: str | None
    used: bool


@dataclass(frozen=True)
class ScoreRecord:
    """One version's cycle: the score and the outputs of its sensors."""

    model_id: int
    version_id: int
    ts: datetime
    status: str
    band: str
    di: float | None
    health: float | None
    coverage: float
    envelope_flag: bool | None
    reason: str | None
    outputs: tuple[OutputRecord, ...] = ()


class LatestScore(NamedTuple):
    band: str
    di: float | None
    health: float | None


class StatusRun(NamedTuple):
    """Consecutive cycles, `first` to `last`, with the same status; `outside` marks Running
    cycles outside the training envelope."""

    first: datetime
    last: datetime
    status: str
    reason: str | None
    outside: bool


class UnusedRun(NamedTuple):
    first: datetime
    last: datetime
    status: str
    rule: str | None


class ScoreStore(Protocol):
    # Writing. Cycles of one version are added oldest first, by one worker at a time.

    def is_new(self, model_id: int, version_id: int, ts: datetime) -> bool:
        """Whether the live cycle at `ts` has not been completed yet."""
        ...

    def add(self, record: ScoreRecord) -> bool:
        """Store a live cycle, once. False if it was completed before."""
        ...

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
        ...

    # Reading.

    def last_cycles(self) -> dict[int, datetime]:
        """The latest cycle per version."""
        ...

    def scores_at(
        self, cycles: Sequence[tuple[int, int, datetime]]
    ) -> dict[tuple[int, datetime], LatestScore]:
        """The scores of (model, version, time), by version and time."""
        ...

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
        ...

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
        ...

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
        ...

    def unused_runs(
        self,
        version_ids: Sequence[int],
        tag_ids: Sequence[int],
        start: datetime,
        end: datetime,
    ) -> dict[int, list[UnusedRun]]:
        """Per tag, the runs of cycles whose value was not used, oldest first."""
        ...

    def outputs_at(self, version_id: int, ts: datetime) -> list[OutputRecord]: ...

    def z_history(
        self, version_id: int, start: datetime, end: datetime, step_s: int
    ) -> list[tuple[datetime, int, float | None, bool]]:
        """(cycle, tag, z, used) at whole multiples of `step_s` in [start, end]."""
        ...

    def quarter_hours(
        self, version_id: int, column: str, tag_id: int | None, start: datetime, end: datetime
    ) -> list[tuple[datetime, float]]:
        """15-minute means over (start, end] of the DI, or of a sensor's actual or residual
        where the sensor was used."""
        ...

    def latest_cycle(self, version_id: int, at: datetime | None, with_di: bool) -> datetime | None:
        """The newest cycle, at or before `at`, and with a DI if `with_di`."""
        ...

    def running_cycles(self, start: datetime, end: datetime) -> dict[int, int]:
        """Running cycles in [start, end) per version."""
        ...

    def outside_share(self, version_id: int, start: datetime, end: datetime) -> float | None:
        """The share of cycles in [start, end] outside the envelope, of those judged."""
        ...


# ------------------------------------------------------------------ PostgreSQL


class PostgresScores:
    """The hypertables `score` and `sensor_output` with their continuous aggregates. Rows
    are part of the session's transaction; the score's key keeps a cycle from being stored
    twice."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def is_new(self, model_id: int, version_id: int, ts: datetime) -> bool:
        return self.session.get(ScoreRow, (version_id, ts)) is None

    def add(self, record: ScoreRecord) -> bool:
        inserted = self.session.execute(
            insert(ScoreRow)
            .values(_score_values(record))
            .on_conflict_do_nothing()
            .returning(ScoreRow.ts)
        ).first()
        if inserted is None:
            return False
        self._add_outputs([record])
        return True

    def replace(
        self,
        model_id: int,
        version_id: int,
        start: datetime,
        end: datetime,
        records: Sequence[ScoreRecord],
    ) -> int:
        self.session.execute(
            delete(SensorOutputRow).where(
                SensorOutputRow.version_id == version_id,
                SensorOutputRow.ts >= start,
                SensorOutputRow.ts < end,
            )
        )
        removed = self.session.scalars(
            delete(ScoreRow)
            .where(ScoreRow.version_id == version_id, ScoreRow.ts >= start, ScoreRow.ts < end)
            .returning(ScoreRow.ts)
        ).all()
        if records:
            self.session.execute(insert(ScoreRow), [_score_values(r) for r in records])
            self._add_outputs(records)
        return len(removed)

    def _add_outputs(self, records: Sequence[ScoreRecord]) -> None:
        rows = [
            {"version_id": r.version_id, "ts": r.ts, **vars(output)}
            for r in records
            for output in r.outputs
        ]
        if rows:
            self.session.execute(insert(SensorOutputRow).on_conflict_do_nothing(), rows)

    def last_cycles(self) -> dict[int, datetime]:
        rows = self.session.execute(
            select(ScoreRow.version_id, func.max(ScoreRow.ts)).group_by(ScoreRow.version_id)
        ).all()
        return {int(v): ts for v, ts in rows}

    def scores_at(
        self, cycles: Sequence[tuple[int, int, datetime]]
    ) -> dict[tuple[int, datetime], LatestScore]:
        if not cycles:
            return {}
        rows = self.session.scalars(
            select(ScoreRow).where(
                tuple_(ScoreRow.version_id, ScoreRow.ts).in_([(v, ts) for _, v, ts in cycles])
            )
        )
        return {(r.version_id, r.ts): LatestScore(r.band, r.di, r.health) for r in rows}

    def score_rows(
        self,
        model_id: int,
        version_id: int | None,
        start: datetime,
        end: datetime,
        bucket_s: float | None,
        hourly: bool,
    ) -> list[Row]:
        params: dict[str, object] = {"model_id": model_id, "start": start, "end": end}
        version_filter = ""
        if version_id is not None:
            params["version_id"] = version_id
            version_filter = " AND version_id = :version_id"
        if bucket_s is None:
            query = (
                "SELECT ts, di, health FROM score "
                f"WHERE model_id = :model_id{version_filter} AND ts >= :start AND ts < :end "
                "ORDER BY ts"
            )
        else:
            params["bucket"] = bucket_s
            table, ts, columns = (
                ("score_1h", "bucket", _extremes(SCORE_SERIES))
                if hourly
                else ("score", "ts", ", ".join(SCORE_SERIES))
            )
            query = (
                "SELECT :start + make_interval(secs => b * :bucket) AS ts, "
                f"{_aggregates(SCORE_SERIES, hourly)} "
                f"FROM (SELECT floor(extract(epoch FROM {ts} - :start) / :bucket) AS b, {columns} "
                f"      FROM {table} WHERE model_id = :model_id{version_filter} "
                f"      AND {ts} >= :start AND {ts} < :end) s "
                "GROUP BY b ORDER BY b"
            )
        return [dict(r) for r in self.session.execute(text(query), params).mappings()]

    def output_rows(
        self,
        version_ids: Sequence[int],
        tag_ids: Sequence[int],
        start: datetime,
        end: datetime,
        bucket_s: float | None,
        hourly: bool,
    ) -> dict[int, list[Row]]:
        params: dict[str, object] = {
            "versions": list(version_ids),
            "tags": list(tag_ids),
            "start": start,
            "end": end,
        }
        table, ts = ("sensor_output_1h", "bucket") if hourly else ("sensor_output", "ts")
        where = (
            "version_id = ANY(:versions) AND tag_id = ANY(:tags) "
            f"AND {ts} >= :start AND {ts} < :end"
        )
        if bucket_s is None:
            query = (
                f"SELECT tag_id, ts, {', '.join(OUTPUT_SERIES)} FROM sensor_output WHERE {where} "
                "ORDER BY tag_id, ts"
            )
        else:
            params["bucket"] = bucket_s
            columns = _extremes(OUTPUT_SERIES) if hourly else ", ".join(OUTPUT_SERIES)
            query = (
                f"SELECT tag_id, :start + make_interval(secs => b * :bucket) AS ts, "
                f"{_aggregates(OUTPUT_SERIES, hourly)} FROM ("
                f"  SELECT tag_id, floor(extract(epoch FROM {ts} - :start) / :bucket) AS b, "
                f"  {columns} FROM {table} WHERE {where}) s "
                "GROUP BY tag_id, b ORDER BY tag_id, b"
            )
        out: dict[int, list[Row]] = {t: [] for t in tag_ids}
        for row in self.session.execute(text(query), params).mappings():
            out[int(row["tag_id"])].append(dict(row))
        return out

    def status_runs(
        self,
        model_id: int,
        version_id: int | None,
        start: datetime,
        end: datetime,
        gap_s: int,
        limit: int,
    ) -> list[StatusRun]:
        version_filter = " AND version_id = :version_id" if version_id is not None else ""
        params = {
            "model_id": model_id,
            "version_id": version_id,
            "start": start,
            "end": end,
            "limit": limit,
            "gap": gap_s,
        }

        def runs(key: str, where: str, outside: bool) -> list[StatusRun]:
            rows = self.session.execute(
                text(
                    "WITH s AS ("
                    f"  SELECT ts, {key} AS k, status, reason, lag(ts) OVER w AS prev_ts,"
                    f"  lag({key}) OVER w AS prev_k"
                    f"  FROM score WHERE model_id = :model_id{version_filter}"
                    "  AND ts >= :start AND ts < :end WINDOW w AS (ORDER BY ts)),"
                    " r AS ("
                    "  SELECT *, sum(CASE WHEN prev_ts IS NULL OR k IS DISTINCT FROM prev_k"
                    "  OR ts - prev_ts > make_interval(secs => :gap) THEN 1 ELSE 0 END)"
                    "  OVER (ORDER BY ts) AS grp FROM s)"
                    " SELECT min(ts), max(ts), min(status), min(reason)"
                    f" FROM r WHERE {where} GROUP BY grp ORDER BY min(ts) LIMIT :limit"
                ),
                params,
            ).all()
            return [StatusRun(a, b, status, reason, outside) for a, b, status, reason in rows]

        return runs("status || '|' || coalesce(reason, '')", "status <> 'Running'", False) + runs(
            "(status = 'Running' AND coalesce(envelope_flag, false))::text", "k = 'true'", True
        )

    def unused_runs(
        self,
        version_ids: Sequence[int],
        tag_ids: Sequence[int],
        start: datetime,
        end: datetime,
    ) -> dict[int, list[UnusedRun]]:
        # Only the unused rows are read and ordered (few, normally); a run breaks where the
        # status or rule changes, or where a used cycle lies between two unused ones (plan
        # 9.2: numbering every cycle took 2.7 s for 30 days of 20 sensors).
        rows = self.session.execute(
            text(
                "WITH u AS ("
                "  SELECT tag_id, ts, dq_status, dq_rule,"
                "    lag(ts) OVER w AS prev_ts, lag(dq_status) OVER w AS prev_status,"
                "    lag(dq_rule) OVER w AS prev_rule"
                "  FROM sensor_output WHERE version_id = ANY(:versions) AND tag_id = ANY(:tags)"
                "  AND ts >= :start AND ts < :end AND used IS NOT TRUE"
                "  WINDOW w AS (PARTITION BY tag_id ORDER BY ts)"
                "), marked AS ("
                "  SELECT tag_id, ts, dq_status, dq_rule,"
                "    CASE WHEN prev_ts IS NULL OR prev_status IS DISTINCT FROM dq_status"
                "      OR prev_rule IS DISTINCT FROM dq_rule OR EXISTS ("
                "        SELECT 1 FROM sensor_output o WHERE o.version_id = ANY(:versions)"
                "        AND o.tag_id = u.tag_id AND o.ts > u.prev_ts AND o.ts < u.ts"
                "        AND o.used IS TRUE)"
                "    THEN 1 ELSE 0 END AS starts"
                "  FROM u"
                "), runs AS ("
                "  SELECT *, sum(starts) OVER (PARTITION BY tag_id ORDER BY ts) AS run FROM marked"
                ") "
                "SELECT tag_id, min(ts) AS first, max(ts) AS last, dq_status, dq_rule FROM runs "
                "GROUP BY tag_id, run, dq_status, dq_rule ORDER BY tag_id, first"
            ),
            {"versions": list(version_ids), "tags": list(tag_ids), "start": start, "end": end},
        ).all()
        out: dict[int, list[UnusedRun]] = {t: [] for t in tag_ids}
        for tag_id, first, last, status, rule in rows:
            out[int(tag_id)].append(UnusedRun(first, last, str(status), rule))
        return out

    def outputs_at(self, version_id: int, ts: datetime) -> list[OutputRecord]:
        rows = self.session.scalars(
            select(SensorOutputRow)
            .where(SensorOutputRow.version_id == version_id, SensorOutputRow.ts == ts)
            .order_by(SensorOutputRow.tag_id)
        )
        return [
            OutputRecord(
                r.tag_id,
                r.actual,
                r.predicted,
                r.residual,
                r.q,
                r.z,
                r.contribution,
                r.dq_status,
                r.dq_rule,
                bool(r.used),
            )
            for r in rows
        ]

    def z_history(
        self, version_id: int, start: datetime, end: datetime, step_s: int
    ) -> list[tuple[datetime, int, float | None, bool]]:
        rows = self.session.execute(
            text(
                "SELECT ts, tag_id, z, used FROM sensor_output WHERE version_id = :v "
                "AND ts >= :start AND ts <= :end "
                "AND CAST(extract(epoch FROM ts) AS bigint) % :step = 0 ORDER BY ts"
            ),
            {"v": version_id, "start": start, "end": end, "step": step_s},
        ).all()
        return [(ts, tag_id, z, bool(used)) for ts, tag_id, z, used in rows]

    def quarter_hours(
        self, version_id: int, column: str, tag_id: int | None, start: datetime, end: datetime
    ) -> list[tuple[datetime, float]]:
        table, where = (
            ("score", "") if tag_id is None else ("sensor_output", "AND tag_id = :tag AND used ")
        )
        rows = self.session.execute(
            text(
                "SELECT date_bin('15 minutes', ts, TIMESTAMPTZ '2000-01-01') AS bin, "
                f"avg({column}) FROM {table} WHERE version_id = :v AND ts > :start AND ts <= :end "
                f"{where}AND {column} IS NOT NULL GROUP BY bin ORDER BY bin"
            ),
            {"v": version_id, "start": start, "end": end}
            | ({} if tag_id is None else {"tag": tag_id}),
        ).all()
        return [(ts, float(value)) for ts, value in rows]

    def latest_cycle(self, version_id: int, at: datetime | None, with_di: bool) -> datetime | None:
        query = select(func.max(ScoreRow.ts)).where(ScoreRow.version_id == version_id)
        if at is not None:
            query = query.where(ScoreRow.ts <= at)
        if with_di:
            query = query.where(ScoreRow.di.is_not(None))
        return self.session.scalar(query)

    def running_cycles(self, start: datetime, end: datetime) -> dict[int, int]:
        rows = self.session.execute(
            select(ScoreRow.version_id, func.count())
            .where(ScoreRow.ts >= start, ScoreRow.ts < end, ScoreRow.status == RUNNING)
            .group_by(ScoreRow.version_id)
        ).all()
        return {int(v): int(n) for v, n in rows}

    def outside_share(self, version_id: int, start: datetime, end: datetime) -> float | None:
        share = self.session.scalar(
            text(
                "SELECT avg(CASE WHEN envelope_flag THEN 1.0 ELSE 0.0 END) FROM score "
                "WHERE version_id = :v AND ts BETWEEN :start AND :end "
                "AND envelope_flag IS NOT NULL"
            ),
            {"v": version_id, "start": start, "end": end},
        )
        return None if share is None else float(share)


def _score_values(record: ScoreRecord) -> dict[str, Any]:
    return {k: v for k, v in vars(record).items() if k != "outputs"}


def _extremes(series: Sequence[str]) -> str:
    return ", ".join(f"{n}_min, {n}_max" for n in series)


def _aggregates(series: Sequence[str], hourly: bool) -> str:
    """min and max per bucket: of the values, or of the hourly minima and maxima."""
    low, high = ("_min", "_max") if hourly else ("", "")
    return ", ".join(f"min({n}{low}) AS {n}_min, max({n}{high}) AS {n}_max" for n in series)
