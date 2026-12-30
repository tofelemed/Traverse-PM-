"""JSON over HTTP(S) for the historians that have a web interface."""

from __future__ import annotations

import base64
import json
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlencode, urlparse

from pmp.ingestion.history.contract import (
    Connection,
    HistoryError,
    HistoryUnavailableError,
    secret,
)

ATTEMPTS = 3
BACK_OFF_S = 1.0


class NotFoundError(HistoryError):
    """The server answered 404."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the password to an address nobody configured."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


class JsonClient:
    def __init__(self, connection: Connection) -> None:
        self.name = connection.name
        self.base = connection.text("url").rstrip("/")
        parts = urlparse(self.base)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise HistoryError(f"History connection {self.name!r}: url must be http(s)://host")
        if parts.username or parts.password:
            raise HistoryError(f"History connection {self.name!r}: no sign-in inside the url")
        if parts.scheme == "http" and connection.options.get("allow_http") is not True:
            raise HistoryError(
                f"History connection {self.name!r} would send its password unencrypted: use "
                "https, or set allow_http = true on a trusted network"
            )
        self.timeout = float(connection.options.get("timeout_s", 60))
        self.headers = {"Accept": "application/json", "X-Requested-With": "pmp"}
        token = secret(connection, "token_env")
        password = secret(connection, "password_env")
        if token is not None:
            self.headers["Authorization"] = f"Bearer {token}"
        elif password is not None:
            pair = f"{connection.text('username')}:{password}".encode()
            self.headers["Authorization"] = f"Basic {base64.b64encode(pair).decode()}"
        ca_file = connection.options.get("ca_file")
        try:
            context = ssl.create_default_context(cafile=str(ca_file) if ca_file else None)
        except OSError as error:
            raise HistoryError(f"Cannot read ca_file {ca_file}: {error}") from None
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context), _NoRedirect()
        )

    def get(self, path: str, params: Sequence[tuple[str, str]] = ()) -> Any:
        query = f"?{urlencode(params)}" if params else ""
        return self._send(urllib.request.Request(f"{self.base}{path}{query}"))

    def post(self, path: str, body: object) -> Any:
        return self._send(
            urllib.request.Request(
                f"{self.base}{path}",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
        )

    def _send(self, request: urllib.request.Request) -> Any:
        for name, value in self.headers.items():
            request.add_header(name, value)
        problem = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(BACK_OFF_S * 2 ** (attempt - 1))
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    raise NotFoundError(f"{self.name}: not found") from None
                if error.code in (401, 403):
                    raise HistoryError(f"{self.name} refused the sign-in ({error.code})") from None
                if error.code != 429 and error.code < 500:
                    detail = error.read(300).decode("utf-8", "replace")
                    raise HistoryError(f"{self.name} answered {error.code}: {detail}") from None
                problem = f"answered {error.code}"
            except ValueError:
                raise HistoryError(f"{self.name} did not answer with JSON") from None
            except urllib.error.URLError as error:
                if isinstance(error.reason, ssl.SSLCertVerificationError):
                    raise HistoryError(
                        f"{self.name}: the server's certificate is not trusted; set ca_file"
                    ) from None
                problem = str(error.reason)
            except OSError as error:  # a time-out or a lost connection while reading
                problem = str(error) or type(error).__name__
        raise HistoryUnavailableError(f"{self.name} cannot be reached: {problem}")
