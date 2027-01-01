"""The connection file (PMP_HISTORY_FILE), kept by the system administrator.

It is a file on the server, not a screen, because a connection decides which plant systems
PMP signs in to. Passwords are not in it: it names the environment variable holding each.

    [plant-pi]
    kind = "pi_web_api"
    source = "SITE-A"
    url = "https://pi.plant.example/piwebapi"
    data_server = "PISRV01"
    username = "pmp-reader"
    password_env = "PMP_HISTORY_PI_PASSWORD"
    tag_pattern = "{tag}"

    [plant-pi.tags]
    "FIC1001.PV" = "SITEA:FIC1001.PV"
"""

from __future__ import annotations

import tomllib
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

from pmp.ingestion.history.contract import Connection, HistoryError, HistorySource
from pmp.ingestion.history.iotdb import IotdbSource
from pmp.ingestion.history.pi import PiWebApiSource
from pmp.ingestion.history.sql import SqlSource

ENTRY_POINT_GROUP = "pmp.history_sources"
BUILT_IN: dict[str, type[Any]] = {
    PiWebApiSource.kind: PiWebApiSource,
    IotdbSource.kind: IotdbSource,
    SqlSource.kind: SqlSource,
}
# The environment variables the production stack gives to the worker (deploy/compose.yaml).
SECRET_VARIABLES = (
    "PMP_HISTORY_PI_PASSWORD",
    "PMP_HISTORY_IOTDB_PASSWORD",
    "PMP_HISTORY_SQL_URL",
    "PMP_HISTORY_SECRET_1",
    "PMP_HISTORY_SECRET_2",
    "PMP_HISTORY_SECRET_3",
    "PMP_HISTORY_SECRET_4",
)
_OWN = {"kind", "source", "tag_pattern", "tags"}


def load_connections(path: Path | None) -> dict[str, Connection]:
    """The connections by name; none when no file is configured."""
    if path is None:
        return {}
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise HistoryError(f"Cannot read the history connection file: {error.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise HistoryError(f"The history connection file is not valid TOML: {error}") from None
    return {name: _connection(name, entry) for name, entry in raw.items()}


def _connection(name: str, entry: object) -> Connection:
    if not isinstance(entry, dict):
        raise HistoryError(f"History connection {name!r} must be a [{name}] section")
    for key in ("kind", "source"):
        if not isinstance(entry.get(key), str) or not entry[key]:
            raise HistoryError(f"History connection {name!r} needs {key!r}")
    if "password" in entry or "token" in entry:
        raise HistoryError(
            f"History connection {name!r} holds a password: name an environment variable in "
            "password_env or token_env instead"
        )
    tags = entry.get("tags", {})
    if not isinstance(tags, dict) or not all(isinstance(v, str) and v for v in tags.values()):
        raise HistoryError(f"History connection {name!r}: tags must map names to names")
    pattern = entry.get("tag_pattern", "{tag}")
    connection = Connection(
        name=name,
        kind=entry["kind"],
        source=entry["source"],
        options={k: v for k, v in entry.items() if k not in _OWN},
        tag_pattern=pattern if isinstance(pattern, str) else "",
        tags=tags,
    )
    try:
        usable = connection.remote_name("A.B")
    except (KeyError, ValueError, IndexError, AttributeError):
        usable = ""
    if not usable:
        raise HistoryError(
            f"History connection {name!r}: tag_pattern may use {{tag}}, {{device}}, {{item}} "
            "and {item_lower}"
        )
    return connection


def withheld_secrets(path: Path | None) -> list[str]:
    """Variables the connections name and the production stack does not pass on."""
    return sorted(
        {
            str(value)
            for connection in load_connections(path).values()
            for option, value in connection.options.items()
            if option.endswith("_env") and value not in SECRET_VARIABLES
        }
    )


def find_connection(path: Path | None, name: str) -> Connection:
    connections = load_connections(path)
    if name not in connections:
        known = ", ".join(sorted(connections)) or "none"
        raise HistoryError(f"No history connection {name!r} is configured (configured: {known})")
    return connections[name]


def _plugins() -> list[EntryPoint]:
    return list(entry_points(group=ENTRY_POINT_GROUP))


def open_source(connection: Connection) -> HistorySource:
    """The system behind a connection. Built-in kinds cannot be replaced by a plug-in."""
    kind = BUILT_IN.get(connection.kind)
    if kind is None:
        point = next((p for p in _plugins() if p.name == connection.kind), None)
        if point is None:
            raise HistoryError(
                f"History connection {connection.name!r}: unknown kind {connection.kind!r} "
                f"(built in: {', '.join(sorted(BUILT_IN))})"
            )
        try:
            kind = point.load()
        except Exception as error:
            raise HistoryError(f"History plug-in {point.name!r} cannot load: {error}") from None
    source = kind(connection)
    if not isinstance(source, HistorySource):
        raise HistoryError(f"History plug-in {connection.kind!r} does not meet the contract")
    return source
