"""A value the database refuses is the request's fault: 400 or 409, never 500."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp.api import create_app
from pmp.api.deps import database_of
from pmp.core import Database, Settings

pytestmark = pytest.mark.integration


@pytest.fixture
def client(database: Database, database_url: str, tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        database_url=database_url, secret_key="t", artefact_dir=tmp_path, _env_file=None
    )
    app = create_app(settings=settings, database=database)

    @app.get("/test/divide")
    def divide(request: Request) -> None:
        with database_of(request).session() as s:
            s.execute(text("SELECT 1 / 0"))

    @app.get("/test/duplicate")
    def duplicate(request: Request) -> None:
        with database_of(request).session() as s:
            s.execute(text("CREATE TEMP TABLE t (id int PRIMARY KEY)"))
            s.execute(text("INSERT INTO t VALUES (1), (1)"))

    with TestClient(app, base_url="https://t", raise_server_exceptions=False) as c:
        yield c


def test_a_bad_value_is_a_400(client: TestClient) -> None:
    response = client.get("/test/divide")
    assert (response.status_code, response.json()["code"]) == (400, "invalid_value")
    assert response.json()["detail"] == "division by zero"


def test_a_duplicate_is_a_409(client: TestClient) -> None:
    response = client.get("/test/duplicate")
    assert (response.status_code, response.json()["code"]) == (409, "exists")
    assert "duplicate key" in response.json()["detail"]
