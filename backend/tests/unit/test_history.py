"""Direct history retrieval (gateway ICD §4.1): the connection file and each system's
protocol, against a small HTTP server that answers as PI Web API and IoTDB do."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from pmp.ingestion import (
    Connection,
    HistoryError,
    HistoryRequest,
    HistoryUnavailableError,
    Reading,
    load_connections,
    open_source,
)
from pmp.ingestion.history import connections as connections_module
from pmp.ingestion.history.contract import averages
from pmp.ingestion.history.iotdb import _quoted

T0 = datetime(2026, 12, 1, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
Answer = Callable[[str, dict[str, str], Any], tuple[int, Any]]


class Server:
    def __init__(self) -> None:
        self.answer: Answer = lambda _path, _query, _body: (404, {})
        self.requests: list[tuple[str, dict[str, str], Any]] = []
        self.authorization: str | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                url = urlparse(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                outer.authorization = self.headers.get("Authorization")
                outer.requests.append((url.path, query, body))
                status, answer = outer.answer(url.path, query, body)
                data = json.dumps(answer).encode()
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "http://elsewhere.test/")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _handle  # noqa: N815

            def log_message(self, *_args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.setattr("pmp.core.jsonhttp.BACK_OFF_S", 0)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("HISTORY_PW", "s3cret")
    running = Server()
    yield running
    running.http.shutdown()
    running.http.server_close()


def _connection(server: Server, kind: str, **options: Any) -> Connection:
    return Connection(
        "plant",
        kind,
        "SITE-A",
        {
            "url": server.url,
            "allow_http": True,
            "username": "reader",
            "password_env": "HISTORY_PW",
            **options,
        },
    )


def _all(pages: Iterator[list[Reading]]) -> list[Reading]:
    return [reading for page in pages for reading in page]


# --- PI Web API ----------------------------------------------------------------------------


def _pi(events: list[dict[str, Any]]) -> Answer:
    """Recorded values as PI Web API pages them: limits inclusive, at most maxCount."""

    def answer(path: str, query: dict[str, str], _body: Any) -> tuple[int, Any]:
        if path == "/dataservers":
            return 200, {"WebId": "SRV", "ServerVersion": "3.4.445.688"}
        if path == "/dataservers/SRV/points":
            return 200, {
                "Items": [{"Name": "FIC1001.PV", "EngineeringUnits": "t/h", "Descriptor": "Feed"}]
            }
        if path == "/points":
            if query["path"] == "\\\\PISRV\\FIC1001.PV":
                return 200, {"WebId": "P1"}
            return 404, {"Errors": ["not found"]}
        assert path == "/streams/P1/recorded"
        low, high = (datetime.fromisoformat(query[k]) for k in ("startTime", "endTime"))
        held = [e for e in events if low <= datetime.fromisoformat(e["Timestamp"][:26] + "Z")]
        held = [e for e in held if datetime.fromisoformat(e["Timestamp"][:26] + "Z") <= high]
        return 200, {"Items": held[: int(query["maxCount"])]}

    return answer


def _event(minute: float, value: Any, **flags: bool) -> dict[str, Any]:
    ts = (T0 + minute * MINUTE).strftime("%Y-%m-%dT%H:%M:%S.%f") + "0Z"  # PI writes 7 digits
    return {"Timestamp": ts, "Value": value, "Good": True, "Questionable": False, **flags}


def test_pi_pages_overlap_without_repeating_or_losing_events(server: Server) -> None:
    events = [_event(m, float(m)) for m in range(10)]
    server.answer = _pi(events)
    source = open_source(_connection(server, "pi_web_api", data_server="PISRV", page_size=4))
    read = _all(source.read("FIC1001.PV", T0, T0 + 9 * MINUTE, None))
    assert [r.value for r in read] == [float(m) for m in range(9)]  # the end is excluded
    assert server.authorization == "Basic cmVhZGVyOnMzY3JldA=="


def test_pi_states_and_flags_become_qualities(server: Server) -> None:
    server.answer = _pi(
        [
            _event(0, {"Name": "I/O Timeout", "Value": 246, "IsSystem": True}, Good=False),
            _event(1, {"Name": "AUTO", "Value": 1, "IsSystem": False}),
            _event(2, 5, Questionable=True),
            _event(3, "text"),
        ]
    )
    source = open_source(_connection(server, "pi_web_api", data_server="PISRV"))
    read = _all(source.read("FIC1001.PV", T0, T0 + 9 * MINUTE, None))
    assert [(r.value, r.quality) for r in read] == [
        (None, "Bad"),
        (1.0, "Good"),
        (5.0, "Uncertain"),
        (None, "Good"),
    ]


def test_pi_refuses_to_skip_events_it_cannot_page_over(server: Server) -> None:
    server.answer = _pi([_event(1, float(n)) for n in range(5)])
    source = open_source(_connection(server, "pi_web_api", data_server="PISRV", page_size=2))
    with pytest.raises(HistoryError, match="page_size"):
        _all(source.read("FIC1001.PV", T0, T0 + 9 * MINUTE, None))


def test_pi_asks_for_time_weighted_averages(server: Server) -> None:
    base = _pi([])

    def answer(path: str, query: dict[str, str], body: Any) -> tuple[int, Any]:
        if path != "/streams/P1/summary":
            return base(path, query, body)
        no_data = {"Name": "No Data", "Value": 248, "IsSystem": True}
        return 200, {
            "Items": [
                {"Type": "Average", "Value": _event(0, 4.5)},
                {"Type": "Average", "Value": _event(1, no_data, Good=False)},
            ]
        }

    server.answer = answer
    source = open_source(_connection(server, "pi_web_api", data_server="PISRV"))
    read = _all(source.read("FIC1001.PV", T0, T0 + 2 * MINUTE, MINUTE))
    assert [(r.ts, r.value) for r in read] == [(T0, 4.5), (T0 + MINUTE, None)]
    asked = server.requests[-1][1]
    assert (asked["calculationBasis"], asked["summaryDuration"]) == ("TimeWeighted", "60s")


def test_pi_tag_search_and_unknown_tag(server: Server) -> None:
    server.answer = _pi([])
    source = open_source(_connection(server, "pi_web_api", data_server="PISRV"))
    assert source.check() == "PI Data Archive PISRV 3.4.445.688"
    assert [(t.name, t.unit) for t in source.find("FIC*", 10)] == [("FIC1001.PV", "t/h")]
    with pytest.raises(HistoryError, match="not a PI point"):
        _all(source.read("NOPE", T0, T0 + MINUTE, None))


# --- IoTDB ---------------------------------------------------------------------------------


def test_iotdb_reads_a_series_in_pages(server: Server) -> None:
    start = int(T0.timestamp() * 1000)
    pages = [([start, start + 1000], [1.0, None]), ([start + 2000], [3.0])]

    def answer(_path: str, _query: dict[str, str], _body: Any) -> tuple[int, Any]:
        stamps, values = pages.pop(0)
        return 200, {"expressions": ["x"], "timestamps": stamps, "values": [values]}

    server.answer = answer
    source = open_source(_connection(server, "iotdb", page_size=2))
    read = _all(source.read("root.plant.FIC-1.pv", T0, T0 + MINUTE, None))
    assert [r.value for r in read] == [1.0, None, 3.0]
    first, second = (body["sql"] for _, _, body in server.requests)
    assert first == (
        f"select `pv` from root.`plant`.`FIC-1` where time >= {start} and "
        f"time < {start + 60_000} order by time asc limit 2"
    )
    assert f"time >= {start + 1001} " in second


def test_iotdb_reports_the_servers_refusal(server: Server) -> None:
    server.answer = lambda *_: (200, {"code": 701, "message": "SQL_PARSE_ERROR"})
    source = open_source(_connection(server, "iotdb"))
    with pytest.raises(HistoryError, match="701"):
        source.check()


@pytest.mark.parametrize(
    "path", ["plant.a.pv", "root.pv", "root.a.*.pv", "root.a`b.x.pv", "root..x.pv", "root.a\n.x.pv"]
)
def test_an_iotdb_name_cannot_change_the_statement(path: str) -> None:
    with pytest.raises(HistoryError):
        _quoted(path)


def test_an_iotdb_name_from_the_search_can_be_read() -> None:
    assert _quoted("root.plant.`FIC-1`.pv") == ("root.`plant`.`FIC-1`", "`pv`")


# --- the connection ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"), [(401, HistoryError), (302, HistoryError), (503, HistoryUnavailableError)]
)
def test_an_http_problem_is_told_apart(
    server: Server, status: int, error: type[HistoryError]
) -> None:
    server.answer = lambda *_: (status, {})
    with pytest.raises(HistoryError) as raised:
        open_source(_connection(server, "iotdb")).check()
    assert type(raised.value) is error
    assert "s3cret" not in str(raised.value)
    assert len(server.requests) == (3 if status == 503 else 1)


def test_a_password_is_not_sent_unencrypted_by_accident(server: Server) -> None:
    with pytest.raises(HistoryError, match="allow_http"):
        open_source(_connection(server, "iotdb", allow_http=False))


def test_a_missing_password_variable_is_named(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HISTORY_PW")
    with pytest.raises(HistoryError, match="HISTORY_PW is not set"):
        open_source(_connection(server, "iotdb"))


def _file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "history.toml"
    path.write_text(text)
    return path


def test_the_connection_file_maps_names(tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        """
[loops]
kind = "iotdb"
source = "SITE-A"
url = "https://iotdb.test"
tag_pattern = "root.plant.{device}.{item_lower}"
[loops.tags]
"P101.FLOW" = "root.other.flow"
""",
    )
    loops = load_connections(path)["loops"]
    assert loops.remote_name("FIC1001.PV") == "root.plant.FIC1001.pv"
    assert loops.remote_name("P101.FLOW") == "root.other.flow"
    assert loops.options == {"url": "https://iotdb.test"}
    assert load_connections(None) == {}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[a]\nkind = 'sql'", "source"),
        ("[a]\nkind = 'sql'\nsource = 'S'\npassword = 'x'", "environment variable"),
        ("[a]\nkind = 'sql'\nsource = 'S'\ntag_pattern = '{nope}'", "tag_pattern"),
        ("[a]\nkind = 'sql'\nsource = 'S'\ntag_pattern = '{tag.__class__.x}'", "tag_pattern"),
        ("not toml", "TOML"),
    ],
)
def test_a_wrong_connection_file_is_refused(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(HistoryError, match=message):
        load_connections(_file(tmp_path, text))


def test_secrets_the_stack_does_not_pass_on_are_named(tmp_path: Path) -> None:
    file = tmp_path / "history.toml"
    file.write_text(
        '[pi]\nkind = "pi_web_api"\nsource = "A"\npassword_env = "PMP_HISTORY_PI_PASSWORD"\n'
        '[other]\nkind = "pi_web_api"\nsource = "B"\ntoken_env = "SITE_B_TOKEN"\n'
    )
    assert connections_module.withheld_secrets(file) == ["SITE_B_TOKEN"]
    assert connections_module.withheld_secrets(None) == []


def test_another_system_is_added_as_a_plug_in(monkeypatch: pytest.MonkeyPatch) -> None:
    class Dcs:
        def __init__(self, connection: Connection) -> None:
            self.connection = connection

        def check(self) -> str:
            return "DCS archive"

        def find(self, _pattern: str, _limit: int) -> list[Any]:
            return []

        def read(self, *_args: Any) -> Iterator[list[Reading]]:
            return iter(())

        def close(self) -> None: ...

    class Point:
        name = "dcs"

        def load(self) -> type[Any]:
            return Dcs

    monkeypatch.setattr(connections_module, "_plugins", lambda: [Point()])
    assert open_source(Connection("a", "dcs", "S")).check() == "DCS archive"
    with pytest.raises(HistoryError, match="unknown kind"):
        open_source(Connection("a", "other", "S"))


def test_averages_use_good_values_only() -> None:
    pages = [
        [Reading(T0, 1.0), Reading(T0 + MINUTE / 2, 3.0), Reading(T0 + MINUTE / 2, 99.0, "Bad")],
        [Reading(T0 + 3 * MINUTE, 7.0), Reading(T0 + 3 * MINUTE, None)],
    ]
    assert _all(averages(pages, T0, MINUTE)) == [
        Reading(T0, 2.0),
        Reading(T0 + 3 * MINUTE, 7.0),
    ]


def test_a_request_is_checked_and_survives_the_queue() -> None:
    wanted = HistoryRequest("a", T0, T0 + MINUTE, ("X.PV",), timedelta(seconds=10))
    assert HistoryRequest.from_payload(json.loads(json.dumps(wanted.to_payload()))) == wanted
    with pytest.raises(HistoryError):
        HistoryRequest("a", T0, T0)
    with pytest.raises(HistoryError):
        HistoryRequest("a", T0.replace(tzinfo=None), T0)
    with pytest.raises(HistoryError, match="before 1970"):
        HistoryRequest("a", datetime(1899, 12, 31, tzinfo=UTC), T0)
