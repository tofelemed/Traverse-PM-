"""Run Alembic migrations (ARC-001 §10.4, NFR-MAIN-02).

Migrations are forward-only. When several web processes start together, the
advisory lock makes them run one at a time; the later ones find nothing to do.
"""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from sqlalchemy import create_engine

from pmp.core.db import LockKey, advisory_lock

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def alembic_config(database_url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


class NewerDatabaseError(RuntimeError):
    """The database was migrated by a later release than this one."""


def pending_migrations(database_url: str) -> list[str]:
    """The migrations this release would run, oldest first. Changes nothing."""
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()
    scripts = ScriptDirectory.from_config(alembic_config(database_url))
    try:
        found = [s.revision for s in scripts.iterate_revisions("heads", current or "base")]
    except RevisionError:
        raise NewerDatabaseError(
            f"The database is at migration {current}, which this release does not have"
        ) from None
    return found[::-1]


def run_migrations(database_url: str) -> None:
    """Upgrade the database to the latest migration, holding the migrations lock."""
    engine = create_engine(database_url, connect_args={"options": "-c timezone=UTC"})
    try:
        with engine.connect() as connection, advisory_lock(connection, LockKey.MIGRATIONS):
            logger.info("Running database migrations")
            command.upgrade(alembic_config(database_url), "head")
            logger.info("Database migrations complete")
    finally:
        engine.dispose()
