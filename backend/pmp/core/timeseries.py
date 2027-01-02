"""The time-series store: Apache IoTDB 1.x (tree model) over its REST service (ADR-0001).

Every session of a Database from `open_database` carries it (`series_of`).

A write is not part of the PostgreSQL transaction. Writing the same series and time again
replaces the value, so callers write here first and commit afterwards: when the commit
fails, the sender tries again and nothing is counted twice.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cached_property
from typing import Any

from sqlalchemy.orm import Session

from pmp.core.config import Settings
from pmp.core.db import Database
from pmp.core.jsonhttp import JsonClient, RemoteError

_KEY = "time_series"
_OK = 200
_EXISTS = 501
_READY_WITHIN_S = 30
_MAX_ROWS = 100_000_000  # the service cuts answers at 10,000 rows unless told otherwise
_TICKS = {"ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_DATABASE = re.compile(r"root(\.[A-Za-z_][A-Za-z0-9_]*)+")


class TimeSeriesError(Exception):
    """The store cannot be read or written now. Statements and types are PMP's own, so the
    cause is the server or its settings: keep the data and try again."""


@dataclass(frozen=True)
class SeriesRows:
    """An answer in columns: `columns[name][i]` belongs to `times[i]` (if it has times)."""

    times: list[int] = field(default_factory=list)
    columns: dict[str, list[Any]] = field(default_factory=dict)


class TimeSeriesStore:
    def __init__(self, client: JsonClient, database: str) -> None:
        if not _DATABASE.fullmatch(database):
            raise ValueError(f"PMP_IOTDB_DATABASE {database!r} is not a path such as root.plant")
        self.client = client
        self.database = database

    # -------------------------------------------------------------- times

    @cached_property
    def ticks(self) -> int:
        """Time units per second: a server setting, milliseconds unless it was changed."""
        rows = self.query("show variables").columns
        values = dict(zip(rows.get("Variable", []), rows.get("Value", []), strict=True))
        try:
            return _TICKS[str(values["TimestampPrecision"])]
        except KeyError:
            raise TimeSeriesError("IoTDB does not say its timestamp precision") from None

    def tick(self, moment: datetime) -> int:
        """The stored time at or before `moment`."""
        return (moment - _EPOCH) // timedelta(microseconds=1) * self.ticks // 1_000_000

    def tick_after(self, moment: datetime) -> int:
        """The first stored time at or after `moment`, for the start of a period."""
        return -((_EPOCH - moment) // timedelta(microseconds=1) * self.ticks // 1_000_000)

    def moment(self, tick: int) -> datetime:
        return _EPOCH + timedelta(microseconds=tick * 1_000_000 // self.ticks)

    # -------------------------------------------------------------- statements

    def query(self, sql: str) -> SeriesRows:
        answer = self._send("/rest/v2/query", {"sql": sql, "row_limit": _MAX_ROWS})
        names = answer.get("expressions") or answer.get("column_names") or []
        values = answer.get("values") or []
        if len(names) != len(values):
            return SeriesRows()
        return SeriesRows(answer.get("timestamps") or [], dict(zip(names, values, strict=True)))

    def has(self, path: str) -> bool:
        """Whether any series matches the path (which may hold wildcards)."""
        found = self.query(f"count timeseries {path}").columns
        return any(int(n) > 0 for column in found.values() for n in column[:1])

    def execute(self, sql: str) -> None:
        self._send("/rest/v2/nonQuery", {"sql": sql})

    def insert(
        self,
        measurements: Sequence[tuple[str, str]],
        devices: Sequence[str],
        times: Sequence[int],
        values: Sequence[Sequence[Any]],
    ) -> None:
        """One row per device and time; `measurements` are (name, IoTDB type)."""
        if not devices:
            return
        names, types = [m[0] for m in measurements], [m[1] for m in measurements]
        self._send(
            "/rest/v2/insertRecords",
            {
                "devices": list(devices),
                "timestamps": list(times),
                "measurements_list": [names] * len(devices),
                "data_types_list": [types] * len(devices),
                "values_list": [list(v) for v in values],
                "is_aligned": True,
            },
        )

    def prepare(self) -> None:
        """Create PMP's database if the server does not have it yet, and wait until it takes a
        first value: for a moment after that the server has no place to keep one (error 305).
        An account that may only use the database, not create one, is enough when it exists."""
        if self.query(f"show databases {self.database}").columns.get("Database"):
            return
        answer = self._send(
            "/rest/v2/nonQuery", {"sql": f"create database {self.database}"}, accept=(_OK, _EXISTS)
        )
        if answer.get("code", _OK) == _EXISTS:
            return
        now = self.tick(datetime.now(UTC))
        for waited in range(_READY_WITHIN_S + 1):
            try:
                self.insert([("v", "DOUBLE")], [f"{self.database}.first_value"], [now], [[0.0]])
                break
            except TimeSeriesError:
                if waited == _READY_WITHIN_S:
                    raise
                time.sleep(1)
        self.execute(f"delete timeseries {self.database}.first_value.**")

    def check(self) -> str:
        """One line on what was reached. Raises TimeSeriesError when it is not usable."""
        version = self.query("show version").columns.get("Version") or ["?"]
        found = self.query(f"show databases {self.database}").columns
        if not found.get("Database"):
            raise TimeSeriesError(f"IoTDB has no database {self.database}; run `pmp migrate`")
        expiry = found["TTL(ms)"][0] if "TTL(ms)" in found else (found.get("TTL") or [None])[0]
        text = f"Apache IoTDB {version[0]}, database {self.database}"
        if str(expiry) not in ("None", "INF"):
            text += f"; the server itself deletes data after {expiry} ms (TTL)"
        return text

    def _send(self, path: str, body: dict[str, Any], accept: Sequence[int] = (_OK,)) -> Any:
        try:
            answer = self.client.post(path, body)
        except RemoteError as error:
            raise TimeSeriesError(str(error)) from None
        if not isinstance(answer, dict):
            raise TimeSeriesError(f"{self.client.name} did not answer as IoTDB does")
        if answer.get("code", _OK) not in accept:
            raise TimeSeriesError(
                f"IoTDB answered {answer['code']}: {str(answer.get('message'))[:300]}"
            )
        return answer


def open_database(settings: Settings) -> Database:
    """The database of these settings, with its time-series store."""
    url = settings.database_url.get_secret_value()
    return Database(url, info={_KEY: time_series_store(settings)})


def time_series_store(settings: Settings) -> TimeSeriesStore:
    password = settings.iotdb_password
    client = JsonClient(
        "IoTDB",
        settings.iotdb_url,
        username=settings.iotdb_username,
        password=password.get_secret_value() if password else None,
        ca_file=str(settings.iotdb_ca_file) if settings.iotdb_ca_file else None,
        allow_http=settings.iotdb_allow_http,
        keep_open=True,
    )
    return TimeSeriesStore(client, settings.iotdb_database)


def series_of(session: Session) -> TimeSeriesStore:
    store = session.info[_KEY]  # missing: opened with Database(), not open_database()
    assert isinstance(store, TimeSeriesStore)
    return store
