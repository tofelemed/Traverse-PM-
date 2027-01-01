"""Migration 0001 against a real PostgreSQL (ARC-001 §10.4, §12.1)."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import inspect, text

from pmp import cli
from pmp.core import (
    Database,
    NewerDatabaseError,
    get_settings,
    pending_migrations,
    run_migrations,
)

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
    assert version == "0046"


def test_running_migrations_again_is_harmless(database_url: str) -> None:
    run_migrations(database_url)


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
    ]


def test_a_release_refuses_the_database_of_a_later_one(
    database: Database,
    database_url: str,
    at_revision: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PMP_DATABASE_URL", database_url)
    monkeypatch.setenv("PMP_SECRET_KEY", "k")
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
