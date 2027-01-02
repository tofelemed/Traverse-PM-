"""Integration tests run against the development database (make db-up).

A fresh `pmp_test` database is created once per test run and migrated to head, so
tests exercise the real migrations and triggers. Time series go to the IoTDB server at
PMP_TEST_IOTDB_URL (the development one by default), into the database root.pmp_test, which is
emptied before every test. PMP_TEST_NAME gives both databases another name, so that parts of
the suite can run at the same time.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pmp.core import (
    Database,
    Settings,
    open_database,
    prepare_application_account,
    run_migrations,
    series_of,
    time_series_store,
)
from pmp.core.timeseries import TimeSeriesStore
from pmp.registry import sync_library

ADMIN_URL = os.environ.get(
    "PMP_TEST_DATABASE_URL", "postgresql+psycopg://pmp:pmp@localhost:5433/pmp"
)
TEST_DB = os.environ.get("PMP_TEST_NAME", "pmp_test")
# Set for the code under test too, so that a developer's own .env never decides where the
# tests write.
os.environ["PMP_IOTDB_URL"] = os.environ.get("PMP_TEST_IOTDB_URL", "http://localhost:18080")
os.environ["PMP_IOTDB_DATABASE"] = f"root.{TEST_DB}"
os.environ["PMP_IOTDB_USERNAME"] = "root"
os.environ["PMP_IOTDB_PASSWORD"] = "root"
os.environ["PMP_IOTDB_ALLOW_HTTP"] = "true"


@pytest.fixture(scope="session")
def database_url() -> str:
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
            connection.execute(text(f"CREATE DATABASE {TEST_DB}"))
    except OperationalError as error:
        pytest.fail(
            f"Cannot reach the development database at {make_url(ADMIN_URL).render_as_string()}. "
            f"Start it with `make db-up`.\n{error}",
            pytrace=False,
        )
    finally:
        admin.dispose()

    url = make_url(ADMIN_URL).set(database=TEST_DB).render_as_string(hide_password=False)
    run_migrations(url)
    return url


@pytest.fixture(scope="session")
def database(database_url: str) -> Iterator[Database]:
    settings = Settings(database_url=SecretStr(database_url))
    time_series_store(settings).prepare()
    db = open_database(settings)
    yield db
    db.dispose()


@pytest.fixture(scope="session")
def application_url(database_url: str) -> Iterator[str]:
    """The test database as web and worker reach it in an installation: with the account that
    `pmp migrate` makes for them, which is not the owner."""
    name = f"{TEST_DB}_app"
    url = make_url(database_url).set(username=name, password="p:w/d%40'").render_as_string(False)
    prepare_application_account(database_url, url)
    yield url
    owner = create_engine(database_url)
    with owner.begin() as connection:
        connection.execute(text(f"DROP OWNED BY {name}"))
        connection.execute(text(f"DROP ROLE {name}"))
    owner.dispose()


@pytest.fixture(scope="session")
def application(application_url: str, database: Database) -> Iterator[Database]:
    db = open_database(Settings(database_url=SecretStr(application_url)))
    yield db
    db.dispose()


@pytest.fixture
def clean_jobs(database: Database) -> Database:
    with database.session() as session:
        session.execute(text("TRUNCATE job RESTART IDENTITY"))
    return database


@contextmanager
def statements(db: Database) -> Iterator[list[str]]:
    """What is sent to PostgreSQL meanwhile: to check that it does not grow with the plant."""
    sent: list[str] = []

    def executed(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        sent.append(statement)

    event.listen(db.engine, "before_cursor_execute", executed)
    try:
        yield sent
    finally:
        event.remove(db.engine, "before_cursor_execute", executed)


def clear_scores(session: Session) -> None:
    series = series_of(session)
    for branch in ("score", "score_1h", "sensor_output", "sensor_output_1h"):
        _forget(series, f"{series.database}.{branch}.**")
        _forget(series, f"{series.database}.shadow_{branch}.**")


def _forget(series: TimeSeriesStore, everything: str) -> None:
    if series.query(f"show devices {everything} limit 1").columns.get("Device"):
        series.execute(f"delete timeseries {everything}")


def clear_samples(session: Session) -> None:
    series = series_of(session)
    _forget(series, f"{series.database}.**")


@pytest.fixture
def series(database: Database) -> TimeSeriesStore:
    with database.session() as session:
        return series_of(session)


@pytest.fixture
def other(series: TimeSeriesStore) -> Iterator[TimeSeriesStore]:
    """A second, empty database on the same server, to restore into."""
    target = TimeSeriesStore(series.client, f"{series.database}_restored")
    target.prepare()
    target.execute(f"delete database {target.database}")
    yield target
    target.prepare()
    target.execute(f"delete database {target.database}")


REGISTRY_TABLES = "tag_role_map, tag, asset, type_role, role, asset_type, gateway_source"
# The gateways the tests' tags use; tags need a registered source (G3).
TEST_SOURCES = ("gw", "gw-1", "gw-2", "gw-site-a-01", "gw-site-b-01", "gw-site-b")


@pytest.fixture
def clean_registry(database: Database) -> Database:
    with database.session() as session:
        session.execute(text(f"TRUNCATE {REGISTRY_TABLES} RESTART IDENTITY CASCADE"))
        # Names its models by ID without a foreign key, so the cascade leaves it behind.
        session.execute(text("TRUNCATE model_comparison"))
        clear_samples(session)  # tag ids restart, so old history must go
        session.execute(text("DELETE FROM plant_setting"))  # the installation's default zone
        session.execute(text("TRUNCATE api_key RESTART IDENTITY"))  # names are unique
        for source in TEST_SOURCES:
            session.execute(
                text("INSERT INTO gateway_source (code, name) VALUES (:c, :c)"), {"c": source}
            )
    return database


@pytest.fixture
def equipment_library(clean_registry: Database) -> Database:
    """An empty registry with the equipment library PMP ships, as `pmp migrate` leaves it
    (data governance G14)."""
    with clean_registry.session() as session:
        sync_library(session)
    return clean_registry


INGESTION_TABLES = "unmapped_tag, ingest_source, ingest_minute"


@pytest.fixture
def clean_ingestion(clean_registry: Database) -> Database:
    with clean_registry.session() as session:
        clear_samples(session)
        session.execute(text(f"TRUNCATE {INGESTION_TABLES} RESTART IDENTITY"))
    return clean_registry


DQ_TABLES = "dq_rule, sensor_status, sensor_exclusion"


@pytest.fixture
def clean_dq(clean_ingestion: Database) -> Database:
    with clean_ingestion.session() as session:
        session.execute(text(f"TRUNCATE {DQ_TABLES} RESTART IDENTITY"))
    return clean_ingestion


@pytest.fixture
def clean_models(clean_registry: Database) -> Database:
    """Models and alert rules (also emptied with the registry, through CASCADE)."""
    with clean_registry.session() as session:
        session.execute(text("TRUNCATE model, model_comparison RESTART IDENTITY CASCADE"))
    return clean_registry
