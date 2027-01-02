"""Backup and restore against PostgreSQL (plan 9.1, NFR-REL-03).

"Done when": a backup restores into an empty database with the same data and artefacts.
Needs the PostgreSQL client tools (pg_dump and pg_restore, version 16).
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from pmp.content import prepare_content
from pmp.core import (
    Actor,
    ApiKeyScope,
    BackupError,
    Database,
    issue_api_key,
    last_backup,
    restore,
    run_backup,
)
from pmp.core.retention import PERIOD
from pmp.core.timeseries import TimeSeriesStore
from pmp.registry import AssetLevel, AssetSpec, sync_library, upsert_asset
from pmp.scoring import RETAINED_TABLES
from tests.integration.conftest import ADMIN_URL
from tests.integration.test_retention import _write, plant  # noqa: F401  (a fixture)
from tests.integration.test_scoring_cycle import deployed  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("pg_dump") is None, reason="no PostgreSQL client tools"),
]
RESTORED = "pmp_restore_test"
# Where a loss would hurt most: the test must have rows in them to compare.
NOT_EMPTY = {
    *("asset", "tag", "app_user", "api_key", "audit_log", "failure_mode", "model"),
    *("model_version", "model_sensor", "alert_rule", "alert", "alert_event", "case"),
    *("case_activity", "case_alert", "forecast", "loop_result", "notification_log", "job"),
}


def _admin(statement: str) -> None:
    engine = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(statement))
    finally:
        engine.dispose()


@pytest.fixture
def empty_url() -> Iterator[str]:
    _admin(f"DROP DATABASE IF EXISTS {RESTORED} WITH (FORCE)")
    _admin(f"CREATE DATABASE {RESTORED}")
    yield make_url(ADMIN_URL).set(database=RESTORED).render_as_string(hide_password=False)
    _admin(f"DROP DATABASE IF EXISTS {RESTORED} WITH (FORCE)")


def _contents(url: str) -> dict[str, tuple[int, str]]:
    """Of every table, its rows and a checksum of them; and where each counter stands."""
    db = Database(url)
    found = {}
    try:
        with db.session() as s:
            tables = s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
            for table in tables.scalars().all():
                # The backup's own entry ends after the copy was made.
                row = "t.id::text" if table == "backup_run" else "t::text"
                checksum = f"md5(string_agg({row}, '|' ORDER BY {row}))"
                query = f'SELECT count(*), {checksum} FROM "{table}" t'
                found[table] = tuple(s.execute(text(query)).one())
            counters = s.execute(text("SELECT sequencename, last_value FROM pg_sequences"))
            found |= {name: (last, "") for name, last in counters.all()}
    finally:
        db.dispose()
    return found


def test_a_backup_restores_into_an_empty_database(
    plant: Database,  # noqa: F811
    database: Database,
    database_url: str,
    empty_url: str,
    series: TimeSeriesStore,
    other: TimeSeriesStore,
    tmp_path: Path,
) -> None:
    with database.session() as s:
        s.execute(text("TRUNCATE backup_run"))
        # Content another test left would keep the installation from being filled as a new one.
        s.execute(text("TRUNCATE standard_content, failure_mode, model_template CASCADE"))
        upsert_asset(s, Actor.system(), AssetSpec("BK-1", "Backup test", AssetLevel.SITE))
        issue_api_key(s, Actor.system(), name="backup-test", scope=ApiKeyScope.INGEST)
    now = datetime.now(UTC)
    ids = _write(plant, "kept", dict.fromkeys(PERIOD, timedelta(days=1)), now)
    with database.session() as s:
        sync_library(s)
        prepare_content(s)
        s.execute(text("INSERT INTO case_alert (case_id, alert_id) VALUES (:case, :alert)"), ids)
    artefacts = tmp_path / "artefacts"
    (artefacts / "models" / "7").mkdir(parents=True)
    (artefacts / "models" / "7" / "model.joblib").write_bytes(b"trained")

    result = run_backup(
        database,
        database_url,
        artefacts,
        tmp_path / "backups",
        store=series,
        tables=RETAINED_TABLES,
    )

    assert result.dump.stat().st_size > 0
    # For its owner only, the folders of the time series too: it holds the hashes of passwords.
    written = list((tmp_path / "backups").rglob("*"))
    assert any(path.suffix == ".parquet" for path in written)
    assert {path.stat().st_mode & 0o077 for path in written} == {0}
    with database.session() as s:
        run = last_backup(s)
    assert run is not None
    assert (run.status, run.name, run.error) == ("succeeded", result.name, None)
    before = _contents(database_url)
    assert {table for table in NOT_EMPTY if not before[table][0]} == set()

    target = tmp_path / "restored-artefacts"
    summary = restore(empty_url, result.dump, result.artefacts, target, other)

    assert _contents(empty_url) == before
    assert summary["artefact_files"] == 3  # two folders and the file
    assert (target / "models" / "7" / "model.joblib").read_bytes() == b"trained"
    restored = Database(empty_url)
    try:
        with restored.session() as s:
            assert s.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert s.execute(text("SELECT name FROM asset WHERE code = 'BK-1'")).scalar_one()
    finally:
        restored.dispose()

    # The way back from an upgrade: the application's data only, whatever IoTDB holds.
    _admin(f"DROP DATABASE {RESTORED} WITH (FORCE)")
    _admin(f"CREATE DATABASE {RESTORED}")
    summary = restore(empty_url, result.dump, result.artefacts, target, None)
    assert (_contents(empty_url), summary["series_rows"]) == (before, 0)

    with pytest.raises(BackupError, match="not empty"):
        restore(empty_url, result.dump, None, target, other)


def test_a_failed_backup_is_recorded(
    database: Database, series: TimeSeriesStore, tmp_path: Path
) -> None:
    wrong = make_url(ADMIN_URL).set(database="no_such_database").render_as_string(False)
    with pytest.raises(BackupError, match="pg_dump failed"):
        run_backup(database, wrong, tmp_path, tmp_path / "backups", store=series, tables=())
    with database.session() as s:
        run = last_backup(s)
    assert run is not None
    assert run.status == "failed"
    assert run.error is not None
    assert "no_such_database" in run.error
    assert list((tmp_path / "backups").iterdir()) == []  # no half-written copy left
