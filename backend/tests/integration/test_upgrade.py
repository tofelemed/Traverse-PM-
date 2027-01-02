"""An upgrade of an installation in use (NFR-MAIN-02; TEST-07).

The other tests migrate an empty database. Here a release's own backup, made by
`tools/keep_release.py` and kept in tests/reference_data, is restored as an operator would do it
and brought to the newest revision; and the migrations that change rows meet the rows they are for.
Needs the PostgreSQL client tools (pg_restore, version 16).
"""

from __future__ import annotations

import json
import shutil
import tarfile
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from pmp.api import create_app
from pmp.core import (
    Actor,
    Role,
    RoleAssignment,
    Settings,
    create_user,
    open_database,
    restore,
    run_migrations,
)
from pmp.core.migrate import alembic_config
from pmp.core.timeseries import TimeSeriesStore
from pmp.ingestion import Quality, SampleRow, write_samples
from pmp.registry import find_tag
from pmp.scoring import RuntimeStatus, Scheduler
from tests.integration.conftest import ADMIN_URL, TEST_DB
from tests.integration.stored import stored_scores

pytestmark = pytest.mark.integration
RELEASES = sorted((Path(__file__).parents[1] / "reference_data").glob("release-*.tar.xz"))
PASSWORD = "correct horse battery"
# Where a loss would hurt most: a release's data must have rows in them.
NOT_EMPTY = {
    *("asset", "tag", "app_user", "api_key", "audit_log", "failure_mode", "model"),
    *("model_version", "model_sensor", "alert_rule", "alert", "alert_event", "case"),
    *("case_activity", "case_alert", "forecast", "loop_result", "job", "sensor_status"),
}
# Tables whose number of rows a later migration changes on purpose, each with the new number and
# the migration that does it in a comment. None so far.
CHANGED: dict[str, int] = {}


@pytest.fixture
def old_url() -> Iterator[str]:
    """An empty database for the data of an older release."""
    name = f"{TEST_DB}_upgrade"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    yield make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
    admin.dispose()


def _all(url: str, query: str) -> Sequence[tuple[Any, ...]]:
    engine = create_engine(url)
    with engine.connect() as connection:
        rows = [tuple(row) for row in connection.execute(text(query))]
    engine.dispose()
    return rows


def _rows(url: str) -> dict[str, int]:
    tables = _all(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    return {table: _all(url, f'SELECT count(*) FROM "{table}"')[0][0] for (table,) in tables}


@pytest.mark.skipif(shutil.which("pg_restore") is None, reason="no PostgreSQL client tools")
@pytest.mark.parametrize("release", RELEASES, ids=lambda p: p.name.split(".")[0])
def test_an_installation_in_use_is_upgraded(
    release: Path, old_url: str, other: TimeSeriesStore, tmp_path: Path
) -> None:
    with tarfile.open(release) as tar:
        tar.extractall(tmp_path, filter="data")
    (dump,) = tmp_path.glob("pmp-*.dump")
    (packed,) = tmp_path.glob("pmp-*-artefacts.tar.gz")
    artefacts = tmp_path / "artefacts"
    other.prepare()
    restore(old_url, dump, packed, artefacts, other)
    expected = json.loads((tmp_path / "rows.json").read_text())
    assert _rows(old_url) == expected
    assert {table for table in NOT_EMPTY if not expected[table]} == set()

    run_migrations(old_url)

    after = _rows(old_url)
    assert {table: after.get(table) for table in expected} == expected | CHANGED

    settings = Settings(
        database_url=old_url,
        artefact_dir=artefacts,
        iotdb_database=other.database,
        _env_file=None,
    )
    db = open_database(settings)
    try:
        cycle = datetime(2026, 7, 1, 12, tzinfo=UTC)  # after the data of the release
        with db.session() as s:
            # A site restores to the folder the models were in; a test has another one.
            s.execute(
                text(
                    "UPDATE model_version SET artefact_path ="
                    " :folder || substring(artefact_path FROM '/models/.*')"
                ),
                {"folder": str(artefacts)},
            )
            level = {"EQ1.T1": 100.0, "EQ1.T2": 100.0, "EQ1.T3": 100.0, "EQ1.MOTOR": 150.0}
            tags = {name: find_tag(s, "gw-1", name) for name in level}
            write_samples(
                s,
                [
                    SampleRow(
                        tag.id, cycle - timedelta(minutes=m), level[n] + m % 7, Quality.GOOD, None
                    )
                    for n, tag in tags.items()
                    if tag is not None
                    for m in range(120)
                ],
            )
            create_user(
                s,
                Actor.system(),
                username="after-upgrade",
                display_name="After the upgrade",
                password=PASSWORD,
                assignments=[RoleAssignment(Role.ADMINISTRATOR, None)],
            )
        scheduler = Scheduler(db, clock=lambda: cycle + timedelta(seconds=30))
        (scored,) = scheduler.tick()
        assert (scored.status, scored.written) == (RuntimeStatus.RUNNING, True)
        latest = stored_scores(db)[-1]
        assert (latest.ts, len(latest.outputs)) == (cycle, len(level))
        assert latest.di is not None

        with TestClient(create_app(settings=settings, database=db), base_url="https://t") as web:
            signed_in = web.post(
                "/api/v1/auth/token", json={"username": "after-upgrade", "password": PASSWORD}
            )
            web.headers["Authorization"] = f"Bearer {signed_in.json()['access_token']}"
            for path, table in (("alerts", "alert"), ("cases", '"case"')):
                answer = web.get(f"/api/v1/{path}", params={"limit": 100})
                assert answer.status_code == 200, answer.text
                listed = {item["id"] for item in answer.json()["items"]}
                assert {row[0] for row in _all(old_url, f"SELECT id FROM {table}")} == listed
            seen: list[int] = []
            cursor: dict[str, int] = {}
            while True:
                page = web.get("/api/v1/audit", params={"limit": 100, **cursor}).json()
                seen += [item["id"] for item in page["items"]]
                if page["next_cursor"] is None:
                    break
                cursor = {"cursor": page["next_cursor"]}
            assert sorted(seen) == [
                row[0] for row in _all(old_url, "SELECT id FROM audit_log ORDER BY id")
            ]
            assert len(seen) > expected["audit_log"]
    finally:
        db.dispose()


def _to(url: str, revision: str, *rows: str) -> None:
    """Migrate to `revision` and add the rows an installation of then would hold."""
    command.upgrade(alembic_config(url), revision)
    engine = create_engine(url)
    with engine.begin() as connection:
        for statement in rows:
            connection.execute(text(statement))
    engine.dispose()


ALERT = (
    "INSERT INTO alert (model_id, kind, state, severity, priority, condition_active, raised_at,"
    " version_id, trace) VALUES (1, 'di', "
)


def test_the_migrations_that_change_rows_change_the_right_ones(old_url: str) -> None:
    """One database walks through every migration after 0026 that rewrites what it finds."""
    # 0027: one code for two quantities is split, with the failure modes and rules that use it.
    _to(
        old_url,
        "0026",
        "INSERT INTO asset_type (code, name) VALUES ('p1', 'P1'), ('p2', 'P2'), ('p3', 'P3')",
        "INSERT INTO type_role (asset_type_id, code, name, unit) VALUES"
        " (1, 'flow', 'Flow', 't/h'), (2, 'flow', 'Flow', 't/h'), (3, 'flow', 'Flow', 'm3/h')",
        "INSERT INTO failure_mode (asset_type_id, code, current_version) VALUES (3, 'seal', 1)",
        "INSERT INTO failure_mode_version (failure_mode_id, version, name, symptoms, tasks)"
        """ VALUES (1, 1, 'Seal', '[{"role": "flow", "direction": "down", "weight": 1}]', '[]')""",
        "INSERT INTO dq_rule (scope, scope_key, version, params) VALUES"
        """ ('role', 'p3/flow', 1, '{"spike_pct": 5000}'), ('role', 'p1/flow', 1, '{}'),"""
        """ ('role', 'p2/flow', 1, '{"spike_pct": 20}')""",
    )
    _to(old_url, "0027")
    codes = _all(
        old_url,
        "SELECT t.code, r.code FROM type_role tr JOIN asset_type t ON t.id = tr.asset_type_id"
        " JOIN role r ON r.id = tr.role_id ORDER BY 1",
    )
    assert codes[:2] == [("p1", "flow"), ("p2", "flow")]
    renamed = codes[2][1]
    assert renamed.startswith("flow_")
    assert _all(old_url, "SELECT symptoms->0->>'role' FROM failure_mode_version") == [(renamed,)]
    assert (f"p3/{renamed}",) in _all(old_url, "SELECT scope_key FROM dq_rule")

    # 0037: a warning that is over no longer waits for an acknowledgement; an alert still does.
    _to(
        old_url,
        "0036",
        "INSERT INTO asset (code, name, level, path) VALUES ('S', 'Site', 2, '1')",
        "INSERT INTO model (asset_id, name) VALUES (1, 'main')",
        f"{ALERT} 'RTN-Unacknowledged', 'Warning', 'P2', false, now(), 1, '{{}}')",
        f"{ALERT} 'RTN-Unacknowledged', 'Alert', 'P1', false, now(), 1, '{{}}')",
        f"{ALERT} 'Active-Unacknowledged', 'Warning', 'P2', true, now(), 1, '{{}}')",
    )
    _to(old_url, "0037")
    assert _all(old_url, "SELECT state, closed_at IS NOT NULL FROM alert ORDER BY id") == [
        ("Normal", True),
        ("RTN-Unacknowledged", False),
        ("Active-Unacknowledged", False),
    ]
    assert _all(old_url, "SELECT alert_id, action FROM alert_event") == [(1, "warning_over")]

    # 0042: an event was recorded when it happened; no spike limit is above what may be set now.
    _to(old_url, "0041", "UPDATE alert_event SET ts = '2026-05-01T00:00Z'")
    _to(old_url, "0042")
    assert _all(old_url, "SELECT recorded_at = ts FROM alert_event") == [(True,)]
    limits = _all(old_url, "SELECT (params->>'spike_pct')::float FROM dq_rule ORDER BY 1")
    assert limits == [(20.0,), (1000.0,), (None,)]

    # 0046: the newest outcome of a closed case is the judgement of its alerts.
    # 0048: each true finding becomes maintenance of its equipment.
    case = (
        'INSERT INTO "case" (asset_id, priority, snapshot, title, status, outcome,'
        " confirmed_mode_id, closed_at) VALUES (1, 'P2', '{}', "
    )
    _to(
        old_url,
        "0045",
        "UPDATE alert SET raised_at = '2026-05-01T00:00Z' WHERE id = 1",
        f"{case} 'First', 'Closed', 'false_alert', NULL, '2026-05-02T00:00Z')",
        f"{case} 'Repaired', 'Closed', 'true_finding', 1, '2026-05-09T00:00Z')",
        f"{case} 'Still open', 'Open', NULL, NULL, NULL)",
        f"{case} 'Failed later', 'Closed', 'true_finding', 1, '2026-05-09T00:00Z')",
        "UPDATE \"case\" SET functional_failure_at = '2026-05-07T00:00Z' WHERE id = 4",
        "INSERT INTO case_alert (case_id, alert_id, open) VALUES"
        " (1, 1, false), (2, 1, false), (1, 2, false), (3, 3, true)",
        "INSERT INTO case_activity (case_id, ts, type, data) SELECT i, now(), 'action',"
        """ '{"status": "done", "done_at": "2026-05-06T00:00:00+00:00"}'"""
        " FROM unnest(ARRAY[2, 4]) i",
    )
    _to(old_url, "0046")
    assert _all(old_url, "SELECT judgement FROM alert ORDER BY id") == [
        ("real",),
        ("false",),
        (None,),
    ]
    _to(old_url, "0048")
    moment = "to_char({} AT TIME ZONE 'UTC', 'DD')"
    times = ", ".join(moment.format(c) for c in ("fault_from", "start_at", "end_at"))
    work = f"SELECT case_id, kind, {times} FROM maintenance_event ORDER BY case_id"
    assert _all(old_url, work)[0] == (2, "repair", "01", "06", "06")

    # 0055: times outside the calendar, which nobody could read a list with, are corrected.
    far = "'0001-01-01T00:00:00+14:00'"
    _to(
        old_url,
        "0054",
        f"""UPDATE "case" SET dcs_alarm_at = {far},"""
        """ functional_failure_at = '2026-05-02T00:00Z' WHERE id = 2""",
        "INSERT INTO maintenance_event (asset_id, kind, fault_from, start_at, end_at, created_at)"
        f" VALUES (1, 'repair', {far}, {far}, '2026-05-10T00:00Z', '2026-05-11T00:00Z'),"
        f" (1, 'repair', NULL, {far}, {far}, '2026-05-12T00:00Z'),"
        f" (1, 'repair', {far}, '2026-05-13T00:00Z', NULL, '2026-05-14T00:00Z')",
        "INSERT INTO planned_outage (asset_id, start_at, end_at, reason) VALUES"
        " (1, '9999-12-31T10:00:00-14:00', '9999-12-31T11:00:00-14:00', 'x'),"
        " (1, '2026-05-20T00:00Z', '2026-05-21T00:00Z', 'y')",
        "INSERT INTO model_version (model_id, version, algorithm, params, status, training_def)"
        " VALUES (1, 1, 'pca', '{}', 'Draft', '{}')",
        "INSERT INTO training_period (version_id, kind, starts_at, ends_at)"
        f" VALUES (1, 'training', {far}, '2026-05-01T00:00Z')",
    )
    _to(old_url, "0055")
    day = "to_char({} AT TIME ZONE 'UTC', 'DD')"
    assert _all(
        old_url,
        'SELECT dcs_alarm_at IS NULL, functional_failure_at IS NULL FROM "case" WHERE id = 2',
    ) == [(True, False)]
    times = ", ".join(day.format(c) for c in ("fault_from", "start_at", "end_at"))
    corrected = f"SELECT {times} FROM maintenance_event WHERE case_id IS NULL ORDER BY id"
    assert _all(old_url, corrected) == [(None, "10", "10"), (None, "12", "12"), (None, "13", None)]
    assert _all(old_url, "SELECT reason FROM planned_outage") == [("y",)]
    assert _all(old_url, "SELECT starts_at FROM training_period") == [
        (datetime(1970, 1, 1, tzinfo=UTC),)
    ]
    assert _all(
        old_url,
        "SELECT entity, action, count(*) FROM audit_log WHERE action IN ('correct_times', 'delete')"
        " AND before_after->'before' IS NOT NULL GROUP BY 1, 2 ORDER BY 1",
    ) == [
        *(("case", "correct_times", 1), ("maintenance", "correct_times", 3)),
        ("planned_outage", "delete", 1),
    ]

    # 0057: work done before the failure did not repair it.
    _to(old_url, "0056")
    assert _all(old_url, work)[1] == (4, "repair", "06", "06", "06")
    _to(old_url, "0057")
    assert _all(old_url, work)[:2] == [
        (2, "repair", "01", "06", "06"),
        (4, "repair", "06", "07", "09"),
    ]

    run_migrations(old_url)
