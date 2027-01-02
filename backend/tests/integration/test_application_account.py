"""The application's own database account (SEC-10, IEC 62443-3-3 SR 6.1): it does everything PMP
does, and cannot touch the audit log. Every API route runs with it in test_api_contract.py."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError

from pmp import cli
from pmp.core import (
    RETENTION_JOB,
    ActorType,
    Base,
    Database,
    JobRegistry,
    Worker,
    enqueue,
    get_settings,
    record_audit,
    run_backup,
)
from pmp.core.events import EVENT_CHANNEL
from pmp.core.timeseries import TimeSeriesStore
from pmp.retained import retention_plan
from pmp.scoring import RETAINED_TABLES, Scheduler, make_retention_handler
from tests.integration.conftest import ADMIN_URL, TEST_DB
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    LIVE,
    Clock,
    _scores,
    deployed,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'x'",
        "DELETE FROM audit_log",
        "DELETE FROM audit_log WHERE ts < now() - interval '8 years'",
        "TRUNCATE audit_log",
        "DROP TABLE audit_log",
        "ALTER TABLE audit_log DISABLE TRIGGER ALL",
        "DROP TRIGGER audit_log_no_update_delete ON audit_log",
        "CREATE OR REPLACE FUNCTION pmp_audit_log_append_only() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN OLD; END $$",
        "ALTER FUNCTION pmp_remove_old_audit_entries(timestamptz) SECURITY INVOKER",
        "SET session_replication_role = replica",  # would switch the triggers off
        "INSERT INTO audit_log (ts, actor_type, entity, entity_id, action, before_after) "
        "VALUES (now() - interval '1 day', 'system', 'x', '1', 'back-dated', '{}')",
        "CREATE TABLE mine (id int)",
        "CREATE TEMPORARY TABLE mine (id int)",
        "CREATE ROLE another",
        "UPDATE alembic_version SET version_num = '0001'",
    ],
)
def test_the_application_cannot_alter_the_audit_log(application: Database, statement: str) -> None:
    # The switch the clean-up uses gives no right to a session that sets it.
    claimed = f"SET LOCAL pmp.retention = 'on'; {statement}"
    with application.engine.connect() as connection, pytest.raises(DBAPIError) as refused:
        connection.exec_driver_sql(claimed)
    assert getattr(refused.value.orig, "sqlstate", None) == "42501"  # insufficient privilege


def test_an_entry_has_the_time_it_was_written_at(application: Database) -> None:
    """Not that of the beginning of its transaction, which may have been open for hours."""
    with application.session() as s:
        began = s.scalar(text("SELECT now()"))
        s.execute(text("SELECT pg_sleep(0.5)"))
        record_audit(s, actor_type=ActorType.SYSTEM, entity="late", entity_id=1, action="x")
        s.flush()
        ts = s.scalar(text("SELECT ts FROM audit_log WHERE entity = 'late'"))
    assert began is not None
    assert ts is not None
    assert ts - began >= timedelta(seconds=0.5)


def test_only_entries_past_seven_years_can_be_removed(
    database: Database, application: Database
) -> None:
    with database.session() as s:
        s.execute(
            text(
                "INSERT INTO audit_log (ts, actor_type, entity, entity_id, action, before_after) "
                "SELECT now() - make_interval(years => y), 'system', 'seven', y::text, 'x', '{}' "
                "FROM unnest(ARRAY[6, 8, 12]) y"
            )
        )

    def left() -> set[str]:
        with application.session() as s:
            return set(s.scalars(text("SELECT entity_id FROM audit_log WHERE entity = 'seven'")))

    remove = text("SELECT pmp_remove_old_audit_entries(now() - make_interval(years => :years))")
    with application.session() as s:
        s.execute(remove, {"years": 10})
    assert left() == {"6", "8"}
    with application.session() as s:
        s.execute(remove, {"years": -1})
    assert left() == {"6"}


def test_every_table_has_a_model_which_gives_the_application_its_rights(
    database: Database, application: Database
) -> None:
    with application.session() as s:
        rights = {
            str(t): str(r)
            for t, r in s.execute(
                text(
                    "SELECT c.relname, concat_ws(' ', "
                    "CASE WHEN has_table_privilege(c.oid, 'SELECT') THEN 'S' END, "
                    "CASE WHEN has_any_column_privilege(c.oid, 'INSERT') THEN 'I' END, "
                    "CASE WHEN has_any_column_privilege(c.oid, 'UPDATE') THEN 'U' END, "
                    "CASE WHEN has_table_privilege(c.oid, 'DELETE') THEN 'D' END, "
                    "CASE WHEN has_table_privilege(c.oid, 'TRUNCATE, TRIGGER') THEN 'T' END) "
                    "FROM pg_class c WHERE relkind IN ('r', 'p') "
                    "AND relnamespace = 'public'::regnamespace"
                )
            )
        }
        owned = s.scalar(
            text("SELECT count(*) FROM pg_class WHERE relowner = current_user::regrole")
        )
    expected = dict.fromkeys(Base.metadata.tables, "S I U D")
    assert rights == expected | {"audit_log": "S I", "alembic_version": "S"}
    assert owned == 0


def test_the_application_scores_cleans_up_and_announces(
    deployed: Database,  # noqa: F811
    application: Database,
    application_url: str,
    tmp_path: Path,
) -> None:
    with deployed.session() as s:
        s.execute(text("TRUNCATE job"))
        s.execute(text("UPDATE retention_policy SET last_run_at = NULL"))
    dsn = make_url(application_url).set(drivername="postgresql").render_as_string(False)
    with psycopg.connect(dsn, autocommit=True) as listener:
        listener.execute(f"LISTEN {EVENT_CHANNEL}")
        # Takes the leader's advisory lock, writes scores and statuses, queues the clean-up.
        Scheduler(application, clock=Clock(LIVE + timedelta(minutes=10, seconds=5))).tick()
        heard = list(listener.notifies(timeout=5, stop_after=1))
    assert heard
    assert _scores(deployed)

    registry = JobRegistry()
    registry.register(RETENTION_JOB, make_retention_handler(application, retention_plan(tmp_path)))
    with application.session() as s:
        s.execute(text("DELETE FROM job"))
        enqueue(s, RETENTION_JOB, {})
    assert Worker(application, registry).run_once()
    with deployed.session() as s:
        assert s.scalars(text("SELECT status FROM job")).all() == ["succeeded"]
        assert s.scalar(text("SELECT last_result FROM retention_policy"))


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, database: Database) -> Iterator[URL]:
    """An installation with one account, as an earlier release left it, about to be upgraded."""
    name = f"{TEST_DB}_two"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    owner = make_url(ADMIN_URL).set(database=name)
    monkeypatch.setenv("PMP_OWNER_DATABASE_URL", owner.render_as_string(False))
    application = owner.set(username=f"{name}_app", password=None)
    monkeypatch.setenv("PMP_DATABASE_URL", application.render_as_string(False))
    monkeypatch.setenv("PMP_DATABASE_PASSWORD_FILE", str(tmp_path / "account" / "password"))
    get_settings.cache_clear()
    yield owner
    get_settings.cache_clear()
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        connection.execute(text(f"DROP ROLE IF EXISTS {name}_app"))
    admin.dispose()


@pytest.mark.skipif(shutil.which("pg_dump") is None, reason="no PostgreSQL client tools")
def test_the_first_migration_makes_the_account_and_the_owner_backs_up(
    fresh: URL,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    series: TimeSeriesStore,
    tmp_path: Path,
) -> None:
    file = tmp_path / "account" / "password"
    cli.main(["migrate"])
    made = file.read_text()
    assert len(made) == 64
    assert file.stat().st_mode & 0o777 == 0o400
    get_settings.cache_clear()
    cli.main(["migrate"])  # every start of the stack runs it again
    assert file.read_text() == made

    # Web and worker know only the application's account; the web role checks and goes on.
    monkeypatch.delenv("PMP_OWNER_DATABASE_URL")
    get_settings.cache_clear()
    served: list[object] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **_: served.append(app))
    cli.main(["web"])
    assert len(served) == 1
    cli.main(["migrate"])
    assert "migrate service" in capsys.readouterr().out
    application = Database(get_settings().database_url.get_secret_value())
    with application.session() as s:
        record_audit(s, actor_type=ActorType.SYSTEM, entity="x", entity_id=1, action="written")
    application.dispose()

    owner_url = fresh.render_as_string(False)
    owner = Database(owner_url)
    with owner.session() as s:
        s.execute(text("UPDATE alembic_version SET version_num = '0053'"))
    with pytest.raises(SystemExit):
        cli.main(["web"])
    assert len(served) == 1
    done = run_backup(
        owner, owner_url, tmp_path / "none", tmp_path / "b", store=series, tables=RETAINED_TABLES
    )
    assert done.dump.stat().st_size > 10_000
    owner.dispose()
