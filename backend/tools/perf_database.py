"""New, empty databases for one performance check: PostgreSQL's `<name>` and IoTDB's
`root.<name>`, on the development servers (`make db-up`) unless PMP_DATABASE_URL and
PMP_IOTDB_URL name others."""

from __future__ import annotations

import os

from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from pmp.core import Settings, run_migrations, time_series_store


def new_database(name: str) -> Settings:
    """Dropped first if they exist. A web role started from this process uses them too."""
    os.environ.setdefault("PMP_IOTDB_URL", "http://localhost:18080")
    os.environ.setdefault("PMP_IOTDB_PASSWORD", "root")
    os.environ.setdefault("PMP_IOTDB_ALLOW_HTTP", "true")
    os.environ["PMP_IOTDB_DATABASE"] = f"root.{name}"
    admin_url = os.environ.get(
        "PMP_DATABASE_URL", "postgresql+psycopg://pmp:pmp@localhost:5433/pmp"
    )
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    run_migrations(url)
    settings = Settings(database_url=SecretStr(url), secret_key=SecretStr("perf"), _env_file=None)
    store = time_series_store(settings)
    store.prepare()
    store.execute(f"delete database {store.database}")
    store.prepare()
    return settings
