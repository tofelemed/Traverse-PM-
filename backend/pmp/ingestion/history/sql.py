"""History in a SQL database: the administrator writes the statement, PMP binds the tag and
the period. PostgreSQL works as installed; another database needs its SQLAlchemy driver.

    [plant-sql]
    kind = "sql"
    source = "SITE-A"
    url_env = "PMP_HISTORY_SQL_URL"      # postgresql+psycopg://reader:...@host/historian
    query = '''SELECT ts, value, quality FROM history
               WHERE tag = :tag AND ts >= :start AND ts < :end ORDER BY ts'''
    find_query = "SELECT tag, unit, description FROM tags WHERE tag LIKE :pattern ORDER BY tag"
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import islice
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection as DbConnection
from sqlalchemy.exc import (
    ArgumentError,
    DBAPIError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
)

from pmp.ingestion.history.contract import (
    Connection,
    FoundTag,
    HistoryError,
    HistoryUnavailableError,
    Reading,
    averages,
    number,
    secret,
)

_QUALITY = {"GOOD": "Good", "UNCERTAIN": "Uncertain", "BAD": "Bad"}


class SqlSource:
    kind = "sql"

    def __init__(self, connection: Connection) -> None:
        self.name = connection.name
        self.query = connection.text("query")
        missing = [p for p in (":tag", ":start", ":end") if p not in self.query]
        if missing:
            raise HistoryError(f"History connection {self.name!r}: query lacks {missing}")
        find = connection.options.get("find_query")
        self.find_query = str(find) if find else None
        self.page = int(connection.options.get("page_size", 10_000))
        url = secret(connection, "url_env")
        if url is None:
            raise HistoryError(f"History connection {self.name!r} needs 'url_env'")
        try:
            self.engine = create_engine(url, pool_pre_ping=True)
        except (ArgumentError, ImportError, SQLAlchemyError) as error:
            # the message may repeat the URL, and with it the password
            raise HistoryError(
                f"History connection {self.name!r}: the database URL or its driver is not "
                f"usable ({type(error).__name__})"
            ) from None

    def check(self) -> str:
        self._rows_once(text("SELECT 1"), {})
        return f"{self.engine.dialect.name} database"

    def find(self, pattern: str, limit: int) -> list[FoundTag]:
        if self.find_query is None:
            raise HistoryError(f"History connection {self.name!r} has no find_query")
        like = pattern.replace("*", "%")
        rows = self._rows_once(text(self.find_query), {"pattern": like}, limit)
        return [FoundTag(*(str(c or "") for c in row[:3])) for row in rows]

    def read(
        self, name: str, start: datetime, end: datetime, every: timedelta | None
    ) -> Iterator[list[Reading]]:
        pages = self._pages(name, start, end)
        return pages if every is None else averages(pages, start, every)

    def _pages(self, name: str, start: datetime, end: datetime) -> Iterator[list[Reading]]:
        parameters = {"tag": name, "start": start, "end": end}
        try:
            with self._connect() as db:
                rows = db.execution_options(stream_results=True, max_row_buffer=self.page)
                result = rows.execute(text(self.query), parameters)
                while page := list(islice(result, self.page)):
                    yield [_reading(row) for row in page]
        except SQLAlchemyError as error:
            raise self._problem(error) from None

    def _rows_once(self, statement: Any, parameters: dict[str, Any], limit: int = 1) -> list[Any]:
        try:
            with self._connect() as db:
                return list(islice(db.execute(statement, parameters), limit))
        except SQLAlchemyError as error:
            raise self._problem(error) from None

    def _connect(self) -> DbConnection:
        db = self.engine.connect()
        if self.engine.dialect.name == "postgresql":
            return db.execution_options(postgresql_readonly=True)
        return db

    def _problem(self, error: SQLAlchemyError) -> HistoryError:
        detail = str(error.orig).splitlines()[0] if isinstance(error, DBAPIError) else str(error)
        if isinstance(error, OperationalError | InterfaceError):
            return HistoryUnavailableError(f"{self.name} cannot be read: {detail[:300]}")
        return HistoryError(f"{self.name} refused the query: {detail[:300]}")

    def close(self) -> None:
        self.engine.dispose()


def _reading(row: Any) -> Reading:
    ts, value = row[0], row[1]
    if not isinstance(ts, datetime):
        raise HistoryError("the query's first column must be a date and time")
    if ts.tzinfo is None:
        raise HistoryError(
            "the query returns times without a time zone: convert them in the query, "
            "e.g. ts AT TIME ZONE 'UTC'"
        )
    if isinstance(value, Decimal):
        value = float(value)
    raw = row[2] if len(row) > 2 else None
    quality = "Good" if raw is None else _QUALITY.get(str(raw).strip().upper(), "Bad")
    return Reading(ts.astimezone(UTC), number(value), quality)
