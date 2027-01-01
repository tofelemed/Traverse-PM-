"""Keep the data of a release, for the test that upgrades it (tests/integration/test_upgrade.py).

An installation in use has rows in every table; the migrations of the other tests run on an empty
database and say nothing about it. This keeps what a release leaves behind in a backup of its own:

    make db-up
    python tools/keep_release.py f3e3a52

Run it once for every release, on its commit, before the first migration after it is merged, and
commit the new file in tests/reference_data/. The test takes every file it finds there.

The release's own code does the work, in a folder and databases of its own: its contract test
calls every operation of the API on simulated equipment, which fills nearly every table, and its
own `pmp backup` copies the result. No data of a plant is involved.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from pmp.core import Settings, TimeSeriesError, time_series_store

BACKEND = Path(__file__).resolve().parents[1]
REFERENCE = BACKEND / "tests" / "reference_data"
ADMIN_URL = os.environ.get(
    "PMP_TEST_DATABASE_URL", "postgresql+psycopg://pmp:pmp@localhost:5433/pmp"
)
IOTDB_URL = os.environ.get("PMP_TEST_IOTDB_URL", "http://localhost:18080")
NAME = "pmp_keep_release"
FLOW = (
    "tests/integration/test_api_contract.py"
    "::test_every_operation_is_exercised_and_matches_its_schema"
)
MAX_BYTES = 300_000


def _run(release: Path, *command: str, **variables: str) -> None:
    environment = {**os.environ, **variables, "PYTHONPATH": str(release)}
    subprocess.run([sys.executable, "-m", *command], cwd=release, env=environment, check=True)


def _prepare(settings: Settings) -> None:
    """A new IoTDB database refuses its first series until it has a place to keep them."""
    store = time_series_store(settings)
    store.prepare()
    for seconds_left in reversed(range(30)):
        try:
            store.execute(f"create timeseries {store.database}.place.v1 double")
            break
        except TimeSeriesError:
            if not seconds_left:
                raise
            time.sleep(1)
    store.execute(f"delete timeseries {store.database}.**")


def _rows(url: str) -> tuple[str, dict[str, int]]:
    engine = create_engine(url)
    try:
        with engine.connect() as c:
            revision = c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            tables = c.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
            ).scalars()
            rows = {
                table: c.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one()
                for table in tables.all()
            }
    finally:
        engine.dispose()
    return revision, rows


def _forget(settings: Settings) -> None:
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
    admin.dispose()
    store = time_series_store(settings)
    store.execute(f"delete database {store.database}")


def keep(commit: str) -> Path:
    url = make_url(ADMIN_URL).set(database=NAME).render_as_string(hide_password=False)
    variables = {
        "PMP_TEST_NAME": NAME,
        "PMP_TEST_IOTDB_URL": IOTDB_URL,
        "PMP_DATABASE_URL": url,
        "PMP_SECRET_KEY": "simulated",
        "PMP_IOTDB_URL": IOTDB_URL,
        "PMP_IOTDB_DATABASE": f"root.{NAME}",
        "PMP_IOTDB_USERNAME": "root",
        "PMP_IOTDB_PASSWORD": "root",
        "PMP_IOTDB_ALLOW_HTTP": "true",
    }
    os.environ.update(variables)
    settings = Settings(_env_file=None)
    with tempfile.TemporaryDirectory(prefix="pmp-release-") as folder:
        root = Path(folder)
        source = subprocess.run(
            ["git", "-C", str(BACKEND.parent), "archive", commit, "backend", "data"],
            check=True,
            capture_output=True,
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(source)) as tar:
            tar.extractall(root, filter="data")
        release, backup = root / "backend", root / "backup"
        _prepare(settings)
        try:
            quiet = ("-q", "--no-cov", "-p", "no:cacheprovider", f"--basetemp={root / 'run'}")
            _run(release, "pytest", *quiet, FLOW)
            (artefacts,) = (root / "run").glob("test_*0")  # what its models were written to
            _run(
                release, "pmp.cli", "backup", "--dir", str(backup), PMP_ARTEFACT_DIR=str(artefacts)
            )
            revision, rows = _rows(url)
        finally:
            _forget(settings)
        (backup / "rows.json").write_text(json.dumps(rows, indent=1))
        kept = REFERENCE / f"release-{revision}.tar.xz"
        kept.parent.mkdir(exist_ok=True)
        with tarfile.open(kept, "w:xz") as tar:
            for path in sorted(backup.iterdir()):
                if not path.name.startswith("."):
                    tar.add(path, path.name)
    empty = [table for table, count in rows.items() if not count]
    print(f"{kept}: {kept.stat().st_size} bytes; no rows in {', '.join(empty)}")
    if kept.stat().st_size > MAX_BYTES:
        raise SystemExit(f"More than {MAX_BYTES} bytes: too large to keep in the repository")
    return kept


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("commit", help="the commit or tag of the release")
    keep(parser.parse_args().commit)
