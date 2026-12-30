"""Integration tests run against the development database (make db-up).

A fresh `pmp_test` database is created once per test run and migrated to head, so
tests exercise the real migrations, TimescaleDB extension and triggers.

With PMP_TEST_IOTDB_URL set, time series are kept in that IoTDB server instead, in the database
root.pmp_test, which is emptied before every test.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pmp.core import Database, Settings, open_database, run_migrations, series_of, time_series_store
from pmp.core.timeseries import TimeSeriesStore
from pmp.registry import sync_library

ADMIN_URL = os.environ.get(
    "PMP_TEST_DATABASE_URL", "postgresql+psycopg://pmp:pmp@localhost:5433/pmp"
)
TEST_DB = "pmp_test"
# Set for the code under test too, so that a developer's own .env never decides where the
# tests write.
os.environ["PMP_IOTDB_URL"] = os.environ.get("PMP_TEST_IOTDB_URL", "")
os.environ["PMP_IOTDB_DATABASE"] = "root.pmp_test"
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
    settings = Settings(database_url=SecretStr(database_url), secret_key=SecretStr("t"))
    store = time_series_store(settings)
    if store is not None:
        store.prepare()
    db = open_database(settings)
    yield db
    db.dispose()


@pytest.fixture
def clean_jobs(database: Database) -> Database:
    with database.session() as session:
        session.execute(text("TRUNCATE job RESTART IDENTITY"))
    return database


def clear_scores(session: Session) -> None:
    session.execute(text("TRUNCATE score, sensor_output"))
    if session.scalar(text("SELECT count(*) FROM pg_proc WHERE proname = 'drop_chunks'")):
        session.execute(text("TRUNCATE score_1h, sensor_output_1h"))
    series = series_of(session)
    if series is not None:
        for branch in ("score", "score_1h", "sensor_output", "sensor_output_1h"):
            _forget(series, f"{series.database}.{branch}.**")


def _forget(series: TimeSeriesStore, everything: str) -> None:
    if series.query(f"show devices {everything} limit 1").columns.get("Device"):
        series.execute(f"delete timeseries {everything}")


def clear_samples(session: Session) -> None:
    session.execute(text("TRUNCATE sample"))
    # TimescaleDB keeps the hours it has calculated when the samples go; a plain view does not.
    if session.scalar(text("SELECT count(*) FROM pg_proc WHERE proname = 'drop_chunks'")):
        session.execute(text("TRUNCATE sample_1h"))
    series = series_of(session)
    if series is None:
        return
    _forget(series, f"{series.database}.**")


REGISTRY_TABLES = "tag_role_map, tag, asset, type_role, role, asset_type, gateway_source"
# The gateways the tests' tags use; tags need a registered source (G3).
TEST_SOURCES = ("gw", "gw-1", "gw-2", "gw-site-a-01", "gw-site-b-01", "gw-site-b")


@pytest.fixture
def clean_registry(database: Database) -> Database:
    with database.session() as session:
        session.execute(text(f"TRUNCATE {REGISTRY_TABLES} RESTART IDENTITY CASCADE"))
        clear_samples(session)  # tag ids restart, so old history must go
        session.execute(text("DELETE FROM plant_setting"))  # the installation's default zone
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


INGESTION_TABLES = "unmapped_tag, ingest_source, api_key"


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
        session.execute(text("TRUNCATE model RESTART IDENTITY CASCADE"))
    return clean_registry
