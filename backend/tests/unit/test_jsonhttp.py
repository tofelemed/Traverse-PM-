"""The connection PMP keeps open to the time-series store."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from pmp.core import JsonClient
from pmp.core.jsonhttp import RemoteError, RemoteNotFoundError, RemoteUnavailableError

Answer = Callable[[int], tuple[int, Any]]


class Server:
    """Counts connections, and hangs up after `hang_up_after` answers without saying so."""

    def __init__(self) -> None:
        self.answer: Answer = lambda n: (200, {"n": n})
        self.hang_up_after = 1_000
        self.delay_s = 0.0
        self.connections = self.requests = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                outer.connections += 1
                self.answered = 0
                super().setup()

            def _handle(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests += 1
                time.sleep(outer.delay_s)
                status, answer = outer.answer(outer.requests)
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                self.answered += 1
                if self.answered >= outer.hang_up_after:
                    self.wfile.flush()
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.close_connection = True

            do_GET = do_POST = _handle  # noqa: N815

            def log_message(self, *_args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def client(self, **options: Any) -> JsonClient:
        url = f"http://127.0.0.1:{self.http.server_port}"
        return JsonClient("Store", url, allow_http=True, keep_open=True, **options)


def _refuse(status: int, _request: int) -> tuple[int, Any]:
    return status, {"message": "no such field"}


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.setattr("pmp.core.jsonhttp.BACK_OFF_S", 0)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    running = Server()
    yield running
    running.http.shutdown()
    running.http.server_close()


def test_one_connection_serves_many_requests(server: Server) -> None:
    client = server.client()
    assert [client.post("/query", {"q": i})["n"] for i in range(4)] == [1, 2, 3, 4]
    assert client.get("/ping", [("a", "b")]) == {"n": 5}
    assert server.connections == 1


def test_each_thread_has_its_own_connection(server: Server) -> None:
    client = server.client()
    client.get("/")
    other = threading.Thread(target=client.get, args=("/",))
    other.start()
    other.join()
    assert server.connections == 2


def test_a_connection_the_server_closed_is_opened_again(server: Server) -> None:
    server.hang_up_after = 1
    client = server.client()
    for i in range(1, 4):
        assert client.get("/") == {"n": i}
        time.sleep(0.05)
    assert (server.requests, server.connections) == (3, 3)


def test_errors_are_told_apart_and_keep_the_connection(server: Server) -> None:
    client = server.client()
    for status, kind in ((400, RemoteError), (401, RemoteError), (404, RemoteNotFoundError)):
        server.answer = partial(_refuse, status)
        with pytest.raises(kind) as caught:
            client.get("/")
        assert not isinstance(caught.value, RemoteUnavailableError)
        if status == 400:
            assert "no such field" in str(caught.value)
    assert server.connections == 1
    server.answer = lambda n: (503 if n < 6 else 200, {"n": n})
    assert client.get("/") == {"n": 6}  # the third attempt


def test_a_redirect_is_refused(server: Server) -> None:
    server.answer = lambda _n: (302, {})
    with pytest.raises(RemoteError, match="answered 302"):
        server.client().get("/")


def test_a_server_that_does_not_answer_in_time(server: Server) -> None:
    server.delay_s = 0.5
    client = server.client(timeout_s=0.1)
    with pytest.raises(RemoteUnavailableError, match="cannot be reached"):
        client.get("/")
    server.delay_s = 0
    assert client.get("/")["n"] > 1


def test_nothing_listens(server: Server) -> None:
    client = JsonClient("Store", "http://127.0.0.1:1", allow_http=True, keep_open=True)
    with pytest.raises(RemoteUnavailableError, match="Store cannot be reached"):
        client.get("/")
