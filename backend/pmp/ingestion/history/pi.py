"""AVEVA PI through PI Web API: recorded values, and time-weighted averages.

Sign-in is Basic or a bearer token over HTTPS. Kerberos is not supported: the PI Web API
instance needs Basic authentication enabled for a read-only account.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

from pmp.core import RemoteNotFoundError
from pmp.ingestion.history.contract import (
    Connection,
    FoundTag,
    HistoryError,
    Reading,
    number,
    utc_text,
)
from pmp.ingestion.history.http import client_for

INTERVALS = 5_000  # averages asked for at a time


class PiWebApiSource:
    kind = "pi_web_api"

    def __init__(self, connection: Connection) -> None:
        self.client = client_for(connection)
        self.server = connection.text("data_server")
        # PI Web API refuses more than its configured maximum (150,000 as installed)
        self.page = int(connection.options.get("page_size", 10_000))
        if self.page < 2:
            raise HistoryError(f"History connection {connection.name!r}: page_size is too small")
        self._ids: dict[str, str] = {}

    def check(self) -> str:
        server = self._server()
        version = server.get("ServerVersion")
        return f"PI Data Archive {self.server}" + (f" {version}" if version else "")

    def _server(self) -> dict[str, Any]:
        try:
            found: dict[str, Any] = self.client.get("/dataservers", [("name", self.server)])
        except RemoteNotFoundError:
            raise HistoryError(f"PI Web API does not know data server {self.server!r}") from None
        if not found.get("WebId"):
            raise HistoryError(f"PI Web API does not know data server {self.server!r}")
        return found

    def find(self, pattern: str, limit: int) -> list[FoundTag]:
        server = quote(self._server()["WebId"], safe="")
        found = self.client.get(
            f"/dataservers/{server}/points", [("nameFilter", pattern), ("maxCount", str(limit))]
        )
        return [
            FoundTag(
                str(p.get("Name", "")),
                str(p.get("EngineeringUnits") or ""),
                str(p.get("Descriptor") or ""),
            )
            for p in found.get("Items", [])
        ]

    def read(
        self, name: str, start: datetime, end: datetime, every: timedelta | None
    ) -> Iterator[list[Reading]]:
        stream = f"/streams/{quote(self._point(name), safe='')}"
        if every is None:
            yield from self._recorded(stream, start, end)
        else:
            yield from self._averages(stream, start, end, every)

    def _point(self, name: str) -> str:
        if name not in self._ids:
            path = f"\\\\{self.server}\\{name}"
            try:
                self._ids[name] = str(self.client.get("/points", [("path", path)])["WebId"])
            except RemoteNotFoundError:
                raise HistoryError(f"{name}: not a PI point on {self.server}") from None
        return self._ids[name]

    def _recorded(self, stream: str, start: datetime, end: datetime) -> Iterator[list[Reading]]:
        cursor = start
        last: datetime | None = None
        while True:
            items = self.client.get(
                f"{stream}/recorded",
                [
                    ("startTime", utc_text(cursor)),
                    ("endTime", utc_text(end)),
                    ("boundaryType", "Inside"),
                    ("maxCount", str(self.page)),
                ],
            ).get("Items", [])
            # Pages overlap by the last time stamp, because PI may hold several events on
            # one; the time stamp limits are inclusive, so the end is cut off here.
            read = [_reading(item["Timestamp"], item) for item in items]
            fresh = [r for r in read if r.ts < end and (last is None or r.ts > last)]
            if fresh:
                yield fresh
                last = fresh[-1].ts
            if len(items) < self.page:
                return
            if fresh:
                cursor = fresh[-1].ts
            elif read and read[-1].ts >= end:
                return
            else:
                raise HistoryError(
                    f"{self.page} events on one time stamp ({utc_text(cursor)}): raise page_size"
                )

    def _averages(
        self, stream: str, start: datetime, end: datetime, every: timedelta
    ) -> Iterator[list[Reading]]:
        while start < end:
            stop = min(end, start + INTERVALS * every)
            items = self.client.get(
                f"{stream}/summary",
                [
                    ("startTime", utc_text(start)),
                    ("endTime", utc_text(stop)),
                    ("summaryType", "Average"),
                    ("calculationBasis", "TimeWeighted"),
                    ("summaryDuration", f"{every.total_seconds():g}s"),
                    ("timeType", "EarliestTime"),
                ],
            ).get("Items", [])
            values = [item["Value"] for item in items]
            yield [r for r in (_reading(v["Timestamp"], v) for v in values) if start <= r.ts < stop]
            start = stop

    def close(self) -> None:
        pass


def _reading(ts: str, item: dict[str, Any]) -> Reading:
    raw = item.get("Value")
    if isinstance(raw, dict):  # a digital state; a system state such as I/O Timeout is no value
        raw = None if raw.get("IsSystem") else raw.get("Value")
    good, doubtful = item.get("Good", True), item.get("Questionable", False)
    quality = "Bad" if not good else "Uncertain" if doubtful else "Good"
    return Reading(datetime.fromisoformat(ts), number(raw), quality)
