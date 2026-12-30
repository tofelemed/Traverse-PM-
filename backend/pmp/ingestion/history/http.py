"""The HTTP client of a history connection, set up from its options."""

from __future__ import annotations

from pmp.core import JsonClient
from pmp.ingestion.history.contract import Connection, secret


def client_for(connection: Connection) -> JsonClient:
    token = secret(connection, "token_env")
    password = None if token else secret(connection, "password_env")
    ca_file = connection.options.get("ca_file")
    return JsonClient(
        connection.name,
        connection.text("url"),
        token=token,
        username=connection.text("username") if password else "",
        password=password,
        ca_file=str(ca_file) if ca_file else None,
        allow_http=connection.options.get("allow_http") is True,
        timeout_s=float(connection.options.get("timeout_s", 60)),
    )
