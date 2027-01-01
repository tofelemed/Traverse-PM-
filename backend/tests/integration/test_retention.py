"""The daily clean-up as the worker runs it: every kind of record, with what hangs on it."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from pmp.core import Actor, Database, set_retention_days
from pmp.core.retention import PERIOD, PERIODS, get_retention
from pmp.retained import retention_plan
from pmp.scoring import make_retention_handler
from tests.integration.test_scoring_cycle import deployed  # noqa: F401  (a fixture)

pytestmark = pytest.mark.integration
MODEL = "(SELECT min(id) FROM model)"
VERSION = "(SELECT min(id) FROM model_version)"
ASSET = "(SELECT min(id) FROM asset)"
# Kind, table, column with the time, and the other columns of one record. `:n` is its name.
RECORDS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "forecasts",
        "forecast",
        "created_at",
        "model_id, version_id, target, threshold_kind, threshold, direction, window_days, at, "
        "params, points, valid, urgency, reason, series",
        f"{MODEL}, {VERSION}, 'di', 'di_alert', 1, 1, 14, :ts, '{{}}', 0, false, 'Low', :n, '{{}}'",
    ),
    (
        "alerts",
        "alert",
        "closed_at",
        "model_id, version_id, kind, state, severity, priority, condition_active, raised_at, "
        "trace, shelve_reason",
        f"{MODEL}, {VERSION}, 'di', 'Normal', 'Alert', 'P2', false, :ts, '{{}}', :n",
    ),
    (
        "cases",
        "case",
        "closed_at",
        "title, status, priority, asset_id, snapshot, outcome",
        f":n, 'Closed', 'P3', {ASSET}, '{{}}', 'false_alert'",
    ),
    (
        "loops",
        "loop_result",
        "window_end",
        "site, loop_id, window_start, recalculated, diagnosis, severity, confidence, grade, "
        "recommendation, detail, received_at",
        "'S', :n, :ts, false, 'NO_CALL', 'OK', 1, 'ACCEPTABLE', '', '{}', :ts",
    ),
    (
        "loops",
        "instrument_condition",
        "ended_at",
        "site, device_id, diagnostic_id, source, flags, code, message, cause, remedy, "
        "measurement_impact, started_at, close_reason",
        "'S', :n, 'd', 's', '{}', 'F', '', '', '', '', :ts, 'cleared'",
    ),
    (
        "notifications",
        "notification_log",
        "created_at",
        "user_id, event, recipient, subject, body, status",
        "(SELECT min(id) FROM app_user), 'alert_raised', 'a@b.test', :n, '', 'sent'",
    ),
    ("rejects", "reject_log", "received_at", "source, transport, reason", ":n, 'rest', 'x'"),
    ("work", "job", "finished_at", "type, status", ":n, 'succeeded'"),
    (
        "work",
        "unmapped_tag",
        "last_seen",
        "source, source_name, first_seen, count",
        "'S', :n, :ts, 1",
    ),
    ("work", "backup_run", "finished_at", "started_at, status, name", ":ts, 'failed', :n"),
    (
        "work",
        "user_session",
        "last_seen_at",
        "token_hash, user_id, csrf_token, created_at",
        ":n, (SELECT min(id) FROM app_user), 'c', :ts",
    ),
    (
        "audit",
        "audit_log",
        "ts",
        "actor_type, entity, entity_id, action, before_after",
        "'system', 'test', :n, 'update', '{}'",
    ),
)
NAMED_BY = {
    "forecast": "reason",
    "alert": "shelve_reason",
    "case": "title",
    "loop_result": "loop_id",
    "instrument_condition": "device_id",
    "notification_log": "subject",
    "reject_log": "source",
    "job": "type",
    "unmapped_tag": "source_name",
    "backup_run": "name",
    "user_session": "token_hash",
    "audit_log": "entity_id",
}


@pytest.fixture
def plant(deployed: Database) -> Iterator[Database]:  # noqa: F811
    with deployed.session() as s:
        s.execute(
            text(
                "INSERT INTO app_user (username, display_name, password_hash) "
                "VALUES ('kept', 'Kept', 'x') ON CONFLICT DO NOTHING"
            )
        )
        s.execute(text("DELETE FROM retention_policy"))
    yield deployed
    with deployed.session() as s:
        s.execute(text("DELETE FROM retention_policy"))
        s.execute(text("TRUNCATE alert_event, case_alert, case_activity, case_attachment CASCADE"))
        s.execute(text('DELETE FROM "case"'))
        s.execute(text("DELETE FROM notification_log"))
        s.execute(text("DELETE FROM alert"))


def _write(plant: Database, name: str, age: dict[str, timedelta], now: datetime) -> dict[str, int]:
    """One record of each kind, as old as `age` says; an alert and a case with what hangs on
    them. Returns the IDs by table."""
    ids = {}
    with plant.session() as s:
        for kind, table, at, columns, values in RECORDS:
            insert = f'INSERT INTO "{table}" ({at}, {columns}) VALUES (:ts, {values})'
            s.execute(text(insert), {"ts": now - age[kind], "n": name})
        for table in ("alert", "case"):
            found = f'SELECT id FROM "{table}" WHERE {NAMED_BY[table]} = :n'
            ids[table] = s.execute(text(found), {"n": name}).scalar_one()
        hanging = {"a": ids["alert"], "c": ids["case"], "ts": now}
        s.execute(
            text(
                "INSERT INTO alert_event (alert_id, ts, action, to_state, severity, priority) "
                "VALUES (:a, :ts, 'raise', 'Active-Unacknowledged', 'Alert', 'P2')"
            ),
            hanging,
        )
        s.execute(
            text("INSERT INTO case_activity (case_id, ts, type) VALUES (:c, :ts, 'comment')"),
            hanging,
        )
    return ids


def _left(plant: Database, name: str) -> set[str]:
    with plant.session() as s:
        return {
            table
            for table, column in NAMED_BY.items()
            if s.execute(
                text(f'SELECT count(*) FROM "{table}" WHERE {column} = :n'), {"n": name}
            ).scalar_one()
        }


@pytest.mark.parametrize("shortest", [False, True], ids=["as delivered", "shortest periods"])
def test_the_clean_up_removes_what_is_past_its_period_and_nothing_else(
    plant: Database, tmp_path: Path, shortest: bool
) -> None:
    now = datetime.now(UTC)
    if shortest:
        with plant.session() as s:
            set_retention_days(s, Actor.system(), {p.kind: p.min_days for p in PERIODS})
    with plant.session() as s:
        days = get_retention(s).days
    past = {kind: timedelta(days=d + 3) for kind, d in days.items()}
    within = {kind: timedelta(days=d - 3) for kind, d in days.items()}
    old, young = f"old-{shortest}", f"young-{shortest}"
    gone, kept = _write(plant, old, past, now), _write(plant, young, within, now)
    for ids in (gone, kept):
        folder = tmp_path / "cases" / str(ids["case"])
        folder.mkdir(parents=True)
        (folder / "1").write_bytes(b"photo")
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    for name, age in (("old.csv", past), ("young.csv", within)):
        (uploads / name).write_text("x")
        os.utime(uploads / name, ((now - age["uploads"]).timestamp(),) * 2)

    handler = make_retention_handler(plant, retention_plan(tmp_path))
    handler({})
    assert _left(plant, old) == set()
    assert _left(plant, young) == set(NAMED_BY)
    assert [p.name for p in uploads.iterdir()] == ["young.csv"]
    with plant.session() as s:
        assert get_retention(s).last_run_at is not None
        for table, column in (("alert_event", "alert_id"), ("case_activity", "case_id")):
            parent = column.removesuffix("_id")
            hanging = s.execute(
                text(f"SELECT {column} FROM {table} WHERE {column} IN (:a, :b)"),
                {"a": gone[parent], "b": kept[parent]},
            ).scalars()
            assert list(hanging) == [kept[parent]]

    handler({})  # the files of a case go once its removal is certain
    assert [int(p.name) for p in (tmp_path / "cases").iterdir()] == [kept["case"]]


def test_the_last_good_backup_stays_in_the_log(plant: Database, tmp_path: Path) -> None:
    long_ago = datetime.now(UTC) - timedelta(days=PERIOD["work"].default_days + 100)
    with plant.session() as s:
        s.execute(text("TRUNCATE backup_run"))
        for name in ("first", "last"):
            s.execute(
                text(
                    "INSERT INTO backup_run (started_at, finished_at, status, name) "
                    "VALUES (:at, :at, 'succeeded', :n)"
                ),
                {"at": long_ago, "n": name},
            )
    make_retention_handler(plant, retention_plan(tmp_path))({})
    with plant.session() as s:
        assert s.execute(text("SELECT name FROM backup_run")).scalars().all() == ["last"]
