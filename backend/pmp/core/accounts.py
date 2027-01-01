"""The application's own database account (IEC 62443-3-3 SR 2.1 and SR 6.1, ASVS 13.2.2).

Two accounts reach the database of an installation. The owner (PMP_OWNER_DATABASE_URL) runs
migrations, backups and restores. The application (PMP_DATABASE_URL: web and worker) reads and
writes rows and nothing else: it owns nothing, creates nothing, and cannot change, remove or
back-date an entry of the audit log.

`pmp migrate` makes the application's account and gives it its rights after every migration, so
the tables of a new release are covered. With one account only, as in development, nothing
happens here.
"""

from __future__ import annotations

import logging
import os
import secrets
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import make_url

from pmp.core.db import Base, LockKey, advisory_lock

logger = logging.getLogger(__name__)

AUDIT_TABLE = "audit_log"
# The server sets the number and the time of an entry.
AUDIT_COLUMNS = ("user_id", "actor_type", "entity", "entity_id", "action", "before_after", "ip")
AUDIT_CLEAN_UP = "pmp_remove_old_audit_entries(timestamptz)"
READ_ONLY = ("alembic_version",)


class AccountError(RuntimeError):
    """The application's account cannot be made from these settings."""


def application_password(file: Path) -> str:
    """The password in `file`, which only PMP's services can read. The first `pmp migrate` makes
    it, so an installation that had one account gets the second without a setting."""
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        new = file.with_suffix(".new")
        new.unlink(missing_ok=True)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "w") as target:
            target.write(secrets.token_hex(32))
        new.rename(file)
    found = file.read_text().strip()
    if not found:
        raise AccountError(f"{file} holds no password. Delete it and run `pmp migrate` again")
    return found


def prepare_application_account(owner_url: str, application_url: str) -> None:
    """Make the account of `application_url`, or bring its password and rights up to date."""
    account = make_url(application_url)
    name, password = account.username, account.password
    if not name or not password:
        raise AccountError("PMP_DATABASE_URL names no account or no password")
    engine = create_engine(owner_url)
    try:
        with engine.connect() as connection, advisory_lock(connection, LockKey.MIGRATIONS):
            if connection.scalar(text("SELECT current_user")) == name:
                raise AccountError(
                    "PMP_OWNER_DATABASE_URL and PMP_DATABASE_URL name the same account"
                )
            for statement in [
                *_make_account(connection, name, str(password)),
                *_rights(connection, name),
            ]:
                connection.exec_driver_sql(statement)
            connection.commit()
    finally:
        engine.dispose()
    logger.info("Database account of the application: %s", name)


def _quoted(connection: Connection, name: str) -> str:
    return connection.dialect.identifier_preparer.quote_identifier(name)


def _make_account(connection: Connection, name: str, password: str) -> list[str]:
    role = _quoted(connection, name)
    known = connection.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": name})
    # Hashed here, so that the server's log of statements never holds the password.
    driver = connection.connection.driver_connection
    assert driver is not None
    hashed = driver.pgconn.encrypt_password(password.encode(), name.encode(), b"scram-sha-256")
    return [
        *([] if known else [f"CREATE ROLE {role}"]),
        f"ALTER ROLE {role} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
        f"NOBYPASSRLS PASSWORD '{hashed.decode()}'",
    ]


def _rights(connection: Connection, name: str) -> list[str]:
    """Rows of the tables PMP has a model for, and no more than that."""
    role = _quoted(connection, name)
    database = _quoted(connection, str(connection.scalar(text("SELECT current_database()"))))
    there = set(
        connection.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    )
    tables = sorted((set(Base.metadata.tables) & there) - {AUDIT_TABLE, *READ_ONLY})

    def listed(names: Sequence[str]) -> str:
        return ", ".join(f"public.{_quoted(connection, n)}" for n in names)

    return [
        f"REVOKE ALL ON DATABASE {database} FROM PUBLIC",  # also temporary tables
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}",
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role}",
        f"REVOKE ALL ON SCHEMA public FROM {role}",
        f"GRANT CONNECT ON DATABASE {database} TO {role}",
        f"GRANT USAGE ON SCHEMA public TO {role}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {listed(tables)} TO {role}",
        f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {role}",
        f"GRANT SELECT ON {listed([AUDIT_TABLE, *READ_ONLY])} TO {role}",
        f"GRANT INSERT ({', '.join(AUDIT_COLUMNS)}) ON public.{AUDIT_TABLE} TO {role}",
        f"GRANT EXECUTE ON FUNCTION public.{AUDIT_CLEAN_UP} TO {role}",
    ]
