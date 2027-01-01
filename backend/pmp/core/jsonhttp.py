"""JSON over HTTP(S) for the servers PMP reads from: historians and the time-series store."""

from __future__ import annotations

import base64
import http.client
import io
import json
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlencode, urlparse

ATTEMPTS = 3
BACK_OFF_S = 1.0


class RemoteError(Exception):
    """The server refused the request or answered something unusable; asking again will not
    help. The message is for the user."""


class RemoteUnavailableError(RemoteError):
    """The server cannot be reached now; trying again later may help."""


class RemoteNotFoundError(RemoteError):
    """The server answered 404."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the password to an address nobody configured."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


class _KeptConnections:
    """One open connection per thread, for a server asked many times a minute: opening one,
    with TLS above all, takes longer than most answers. Redirects are not followed."""

    def __init__(self, scheme: str, netloc: str, context: ssl.SSLContext, timeout: float) -> None:
        self.scheme, self.netloc, self.context = scheme, netloc, context
        self.timeout = timeout
        self._of_thread = threading.local()

    def _connect(self) -> http.client.HTTPConnection:
        if self.scheme == "https":
            return http.client.HTTPSConnection(
                self.netloc, timeout=self.timeout, context=self.context
            )
        return http.client.HTTPConnection(self.netloc, timeout=self.timeout)

    def send(self, request: urllib.request.Request) -> bytes:
        kept: http.client.HTTPConnection | None = getattr(self._of_thread, "connection", None)
        if kept is not None:
            try:
                return self._send(kept, request)
            except (TimeoutError, urllib.error.HTTPError):
                raise
            except OSError:
                pass  # the server closed it in the meantime: once more on a new one
        return self._send(self._connect(), request)

    def _send(
        self, connection: http.client.HTTPConnection, request: urllib.request.Request
    ) -> bytes:
        self._of_thread.connection = None  # until the whole answer has been read
        try:
            connection.request(
                request.get_method(), request.selector, request.data, dict(request.header_items())
            )
            response = connection.getresponse()
            body = response.read()
        except http.client.HTTPException as error:
            connection.close()
            raise ConnectionError(f"{type(error).__name__}: {error}") from error
        except OSError:
            connection.close()
            raise
        self._of_thread.connection = connection
        if response.status >= 300:
            raise urllib.error.HTTPError(
                request.full_url, response.status, response.reason, response.headers,
                io.BytesIO(body),
            )  # fmt: skip
        return body


class JsonClient:
    def __init__(
        self,
        name: str,
        url: str,
        *,
        token: str | None = None,
        username: str = "",
        password: str | None = None,
        ca_file: str | None = None,
        allow_http: bool = False,
        timeout_s: float = 60,
        keep_open: bool = False,
    ) -> None:
        """`keep_open`: for a server asked many times a minute."""
        self.name = name
        self.base = url.rstrip("/")
        parts = urlparse(self.base)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise RemoteError(f"{name}: url must be http(s)://host")
        if parts.username or parts.password:
            raise RemoteError(f"{name}: no sign-in inside the url")
        if parts.scheme == "http" and not allow_http:
            raise RemoteError(
                f"{name} would send its password unencrypted: use https, or set allow_http = "
                "true on a trusted network"
            )
        self.timeout = timeout_s
        self.headers = {"Accept": "application/json", "X-Requested-With": "pmp"}
        if token is not None:
            self.headers["Authorization"] = f"Bearer {token}"
        elif password is not None:
            pair = f"{username}:{password}".encode()
            self.headers["Authorization"] = f"Basic {base64.b64encode(pair).decode()}"
        try:
            context = ssl.create_default_context(cafile=ca_file)
        except OSError as error:
            raise RemoteError(f"{name}: cannot read ca_file {ca_file}: {error}") from None
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context), _NoRedirect()
        )
        self._kept: _KeptConnections | None = None
        proxied = parts.scheme in urllib.request.getproxies()
        if keep_open and (not proxied or urllib.request.proxy_bypass(parts.hostname)):
            self._kept = _KeptConnections(parts.scheme, parts.netloc, context, timeout_s)

    def get(self, path: str, params: Sequence[tuple[str, str]] = ()) -> Any:
        query = f"?{urlencode(params)}" if params else ""
        return self._send(urllib.request.Request(f"{self.base}{path}{query}"))

    def post(self, path: str, body: object) -> Any:
        return self._send(
            urllib.request.Request(
                f"{self.base}{path}",
                data=json.dumps(body, allow_nan=False).encode(),
                headers={"Content-Type": "application/json"},
            )
        )

    def _answer(self, request: urllib.request.Request) -> bytes:
        if self._kept is not None:
            return self._kept.send(request)
        with self._opener.open(request, timeout=self.timeout) as response:
            body: bytes = response.read()
            return body

    def _send(self, request: urllib.request.Request) -> Any:
        for name, value in self.headers.items():
            request.add_header(name, value)
        problem = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(BACK_OFF_S * 2 ** (attempt - 1))
            try:
                return json.loads(self._answer(request))
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    raise RemoteNotFoundError(f"{self.name}: not found") from None
                if error.code in (401, 403):
                    raise RemoteError(f"{self.name} refused the sign-in ({error.code})") from None
                if error.code != 429 and error.code < 500:
                    detail = error.read(300).decode("utf-8", "replace")
                    raise RemoteError(f"{self.name} answered {error.code}: {detail}") from None
                problem = f"answered {error.code}"
            except ValueError:
                raise RemoteError(f"{self.name} did not answer with JSON") from None
            except urllib.error.URLError as error:
                if isinstance(error.reason, ssl.SSLCertVerificationError):
                    raise RemoteError(
                        f"{self.name}: the server's certificate is not trusted; set ca_file"
                    ) from None
                problem = str(error.reason)
            except ssl.SSLCertVerificationError:
                raise RemoteError(
                    f"{self.name}: the server's certificate is not trusted; set ca_file"
                ) from None
            except OSError as error:  # a time-out or a lost connection while reading
                problem = str(error) or type(error).__name__
        raise RemoteUnavailableError(f"{self.name} cannot be reached: {problem}")
