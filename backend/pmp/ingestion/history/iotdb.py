"""Apache IoTDB 1.x (tree model) through its REST service, version 2.

A registry tag becomes a time series path through the connection's tag_pattern, such as
`root.plant.cpm.{device}.{item_lower}`. IoTDB stores no quality: every value is Good.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from pmp.ingestion.history.contract import (
    Connection,
    FoundTag,
    HistoryError,
    Reading,
    number,
)
from pmp.ingestion.history.http import client_for

INTERVALS = 5_000  # averages asked for at a time
_NODE = re.compile(r"[^`.\x00-\x1f]+")
_PATTERN_NODE = re.compile(r"[A-Za-z0-9_*]+")
_TICKS = {"ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}
_OK = 200


class IotdbSource:
    kind = "iotdb"

    def __init__(self, connection: Connection) -> None:
        self.client = client_for(connection)
        self.page = int(connection.options.get("page_size", 10_000))
        precision = connection.options.get("time_precision", "ms")
        if self.page < 1 or precision not in _TICKS:
            raise HistoryError(
                f"History connection {connection.name!r}: page_size must be positive and "
                "time_precision ms, us or ns"
            )
        self.ticks = _TICKS[precision]

    def check(self) -> str:
        answer = self._query("show version", 10)
        rows = answer.get("values") or []
        return f"Apache IoTDB {rows[0][0]}" if rows and rows[0] else "Apache IoTDB"

    def find(self, pattern: str, limit: int) -> list[FoundTag]:
        """A path with `*`, such as `root.plant.cpm.FIC10*.pv`; `**` spans several levels."""
        nodes = pattern.split(".")
        if nodes[0] != "root" or not all(_PATTERN_NODE.fullmatch(n) for n in nodes):
            raise HistoryError(f"Not an IoTDB path pattern: {pattern!r}")
        answer = self._query(f"show timeseries {pattern} limit {int(limit)}", limit + 1)
        columns = [str(c).lower() for c in answer.get("column_names") or []]
        rows = answer.get("values") or []
        if "timeseries" not in columns or not rows:
            return []
        return [FoundTag(str(name)) for name in rows[columns.index("timeseries")]]

    def read(
        self, name: str, start: datetime, end: datetime, every: timedelta | None
    ) -> Iterator[list[Reading]]:
        device, series = _quoted(name)
        first, stop = self._tick(start), self._tick(end)
        if every is not None:
            step = self._ticks(every)
            while first < stop:
                until = min(stop, first + INTERVALS * step)
                yield self._readings(
                    f"select avg({series}) from {device} "
                    f"group by ([{first}, {until}), {step}{self._unit()})",
                    INTERVALS + 1,
                )
                first = until
            return
        while True:
            readings = self._readings(
                f"select {series} from {device} where time >= {first} and time < {stop} "
                f"order by time asc limit {self.page}",
                self.page + 1,
            )
            if readings:
                yield readings
            if len(readings) < self.page:
                return
            first = self._tick(readings[-1].ts) + 1

    def _readings(self, sql: str, rows: int) -> list[Reading]:
        answer = self._query(sql, rows)
        if not answer.get("expressions"):
            if answer.get("timestamps"):
                raise HistoryError("IoTDB answered without the series")
            return []
        if len(answer["expressions"]) != 1:
            raise HistoryError("the path matches more than one series")
        return [
            Reading(self._moment(t), number(v))
            for t, v in zip(answer["timestamps"], answer["values"][0], strict=True)
        ]

    def _query(self, sql: str, rows: int) -> dict[str, Any]:
        answer = self.client.post("/rest/v2/query", {"sql": sql, "row_limit": rows})
        if not isinstance(answer, dict):
            raise HistoryError(f"{self.client.name} did not answer as IoTDB does")
        if answer.get("code", _OK) != _OK:
            message = f"IoTDB answered {answer['code']}: {str(answer.get('message'))[:300]}"
            raise HistoryError(message)
        return answer

    def _unit(self) -> str:
        return next(unit for unit, ticks in _TICKS.items() if ticks == self.ticks)

    def _ticks(self, span: timedelta) -> int:
        return span // timedelta(microseconds=1) * self.ticks // 1_000_000

    def _tick(self, moment: datetime) -> int:
        return self._ticks(moment - datetime(1970, 1, 1, tzinfo=UTC))

    def _moment(self, tick: int) -> datetime:
        micros = tick * 1_000_000 // self.ticks
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=micros)

    def close(self) -> None:
        pass


def _quoted(path: str) -> tuple[str, str]:
    """`root.plant.FIC-1.pv` -> (root.`plant`.`FIC-1`, `pv`). Quoted, a name is only ever a
    name: it cannot add to the statement or act as a wildcard."""
    # the tag search answers with special names already quoted
    nodes = [n[1:-1] if len(n) > 2 and n[0] == n[-1] == "`" else n for n in path.split(".")]
    if len(nodes) < 3 or nodes[0] != "root" or not all(_NODE.fullmatch(n) for n in nodes):
        raise HistoryError(f"{path}: not an IoTDB time series path")
    if any("*" in n for n in nodes):
        raise HistoryError(f"{path}: a wildcard is not one time series")
    quoted = [f"`{n}`" for n in nodes[1:]]
    return ".".join(["root", *quoted[:-1]]), quoted[-1]
