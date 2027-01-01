"""Web role basics: liveness and request IDs."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as PoolTimeout

from pmp.api import create_app
from pmp.core import Settings


def test_healthz_returns_ok() -> None:
    response = TestClient(create_app()).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_every_response_carries_a_request_id() -> None:
    response = TestClient(create_app()).get("/healthz")
    assert len(response.headers["X-Request-ID"]) == 32


def test_a_valid_supplied_request_id_is_kept() -> None:
    response = TestClient(create_app()).get("/healthz", headers={"X-Request-ID": "gw-abc.123"})
    assert response.headers["X-Request-ID"] == "gw-abc.123"


def test_an_unsafe_supplied_request_id_is_replaced() -> None:
    response = TestClient(create_app()).get(
        "/healthz", headers={"X-Request-ID": "bad id\nwith newline"}
    )
    assert response.headers["X-Request-ID"] != "bad id\nwith newline"


def test_openapi_document_is_published_under_api_v1() -> None:
    settings = Settings(database_url="x", secret_key="k", api_docs=True, _env_file=None)
    response = TestClient(create_app(settings=settings)).get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert response.json()["openapi"].startswith("3.1")


def test_no_free_database_connection_is_told_as_busy() -> None:
    app = create_app()

    @app.get("/slow")
    def slow() -> None:
        raise PoolTimeout("QueuePool limit of size 5 overflow 10 reached")

    app.router.routes.insert(0, app.router.routes.pop())  # before the screens' catch-all
    response = TestClient(app, raise_server_exceptions=False).get("/slow")
    assert (response.status_code, response.json()["code"]) == (503, "busy")
    assert response.headers["Retry-After"] == "5"
    assert "QueuePool" not in response.text
