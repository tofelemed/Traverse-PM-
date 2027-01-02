"""Migration 0001 against a real PostgreSQL (ARC-001 §10.4, §12.1)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from pmp import cli
from pmp.core import (
    Database,
    NewerDatabaseError,
    get_settings,
    pending_migrations,
    run_migrations,
)
from pmp.core.migrate import alembic_config
from tests.integration.conftest import ADMIN_URL, TEST_DB

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("extension", ["ltree"])
def test_extensions_are_installed(database: Database, extension: str) -> None:
    with database.session() as session:
        installed = session.execute(
            text("SELECT count(*) FROM pg_extension WHERE extname = :name"), {"name": extension}
        ).scalar_one()
    assert installed == 1


def test_core_tables_exist(database: Database) -> None:
    tables = set(inspect(database.engine).get_table_names())
    assert {"job", "audit_log", "alembic_version"} <= tables
    assert {"asset", "tag", "asset_type", "type_role", "tag_role_map"} <= tables
    assert {"api_key", "unmapped_tag", "ingest_source"} <= tables
    assert {"dq_rule", "sensor_status", "sensor_exclusion"} <= tables
    assert {"model", "model_version", "model_sensor", "training_period", "mode_filter"} <= tables
    assert {"alert_rule", "model_comparison", "standard_content"} <= tables
    assert "runtime_status" in tables
    assert not {"sample", "score", "sensor_output"} & tables  # in IoTDB since 0034
    assert {"alert", "alert_event", "alert_rule_state", "priority_matrix"} <= tables


def test_database_is_at_the_latest_revision(database: Database) -> None:
    with database.session() as session:
        version = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "0057"


def test_running_migrations_again_is_harmless(database_url: str) -> None:
    run_migrations(database_url)


@pytest.fixture
def old_url() -> Iterator[str]:
    """A database as a release before the register of gateway sources left it."""
    name = f"{TEST_DB}_old"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    url = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    command.upgrade(alembic_config(url), "0027")
    yield url
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
    admin.dispose()


def test_gateway_sources_that_differ_only_in_capitals_are_listed(old_url: str) -> None:
    engine = create_engine(old_url)
    heard = "INSERT INTO ingest_source (source, last_received_at) VALUES (:s, now())"
    with engine.begin() as connection:
        for source in ("GW-1", "gw-1", "GW-2"):
            connection.execute(text(heard), {"s": source})
    with pytest.raises(RuntimeError, match=r"gateway sources: (GW-1, gw-1|gw-1, GW-1)"):
        command.upgrade(alembic_config(old_url), "0028")

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM ingest_source WHERE source = 'gw-1'"))
    run_migrations(old_url)
    with engine.connect() as connection:
        found = connection.execute(text("SELECT code FROM gateway_source ORDER BY code")).scalars()
        assert list(found) == ["GW-1", "GW-2"]
    engine.dispose()


@pytest.fixture
def at_revision(database: Database) -> Iterator[Callable[[str], None]]:
    """Says the database is at another revision, and puts the right one back."""

    def say(revision: str) -> None:
        with database.session() as session:
            session.execute(text("UPDATE alembic_version SET version_num = :r"), {"r": revision})

    with database.session() as session:
        actual = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    yield say
    say(actual)


def test_pending_migrations_are_listed_oldest_first(
    database_url: str, at_revision: Callable[[str], None]
) -> None:
    assert pending_migrations(database_url) == []
    at_revision("0037")
    assert pending_migrations(database_url) == [
        "0038",
        "0039",
        "0040",
        "0041",
        "0042",
        "0043",
        "0044",
        "0045",
        "0046",
        "0047",
        "0048",
        "0049",
        "0050",
        "0051",
        "0052",
        "0053",
        "0054",
        "0055",
        "0056",
        "0057",
    ]


def test_a_release_refuses_the_database_of_a_later_one(
    database: Database,
    database_url: str,
    at_revision: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("PMP_DATABASE_URL", database_url)
    history = tmp_path / "history.toml"
    history.write_text('[b]\nkind = "pi_web_api"\nsource = "B"\ntoken_env = "SITE_B_TOKEN"\n')
    monkeypatch.setenv("PMP_HISTORY_FILE", str(history))
    get_settings.cache_clear()
    monkeypatch.setattr(cli, "outside_library", lambda session: ["type HOME_MADE"])
    at_revision("9999")
    with pytest.raises(NewerDatabaseError):
        pending_migrations(database_url)

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["upgrade-check"])

    get_settings.cache_clear()
    assert exit_info.value.code == 1
    problems = capsys.readouterr().err
    assert "at migration 9999" in problems
    assert "type HOME_MADE" in problems
    assert "SITE_B_TOKEN, which the stack does not pass on" in problems
