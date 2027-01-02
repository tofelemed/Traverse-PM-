"""Calculated values and the comparison of machines over the API (FR-MOD-11, FR-VIS-04)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp.api import create_app
from pmp.core import Actor, Database, Role, RoleAssignment, Settings, create_user
from pmp.ingestion import Quality, SampleRow, write_samples
from pmp.ingestion.rollup import refresh_rollup
from pmp.modelling import list_model_heads
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    TagSpec,
    get_asset,
    upsert_asset,
    upsert_tag,
)
from pmp.scoring.store import ScoreRecord
from tests.integration.stored import store_scores
from tests.integration.test_calculated import (  # noqa: F401  (fixtures)
    CONSTANTS,
    DISCHARGE,
    FLOW,
    POWER,
    SUCTION,
    _ids,
    _work,
    _write,
    modelled,
    pump,
)

pytestmark = pytest.mark.integration
ACTOR = Actor.system()
PASSWORD = "correct horse battery"
MINUTE = timedelta(minutes=1)
API = "/api/v1/calculated-values"


@pytest.fixture
def api(request: pytest.FixtureRequest, database_url: str, tmp_path: Path) -> Iterator[Any]:
    """The pump, one of its tags on a machine of another unit, and four people."""
    db: Database = request.getfixturevalue("pump")
    with db.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        upsert_asset(s, ACTOR, AssetSpec("FAR", "Far unit", AssetLevel.UNIT, "SITE"))
        far = AssetSpec(
            "F-1", "F-1", AssetLevel.EQUIPMENT, "FAR", Criticality.A, "centrifugal_pump"
        )
        upsert_asset(s, ACTOR, far)
        upsert_tag(s, ACTOR, TagSpec("gw", "F1.FLOW", "F-1", "m³/h", 0, 300, 60))
        near = get_asset(s, "P-1").id
        for name, role, where in (
            ("vera", Role.VIEWER, None),
            ("ana", Role.ANALYST, None),
            ("root", Role.ADMINISTRATOR, None),
            ("near", Role.ADMINISTRATOR, near),
        ):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name,
                password=PASSWORD,
                assignments=[RoleAssignment(role, where)],
            )
    settings = Settings(database_url=database_url, artefact_dir=tmp_path, _env_file=None)
    with TestClient(create_app(settings=settings, database=db), base_url="https://t") as client:

        def as_(user: str) -> dict[str, str]:
            token = client.post(
                "/api/v1/auth/token", json={"username": user, "password": PASSWORD}
            ).json()["access_token"]
            return {"Authorization": f"Bearer {token}"}

        yield client, {u: as_(u) for u in ("vera", "ana", "root", "near")}, db


def _body(db: Database, **changes: object) -> dict[str, object]:
    ids = _ids(db)
    return {
        "asset": "P-1",
        "formula": "pump_efficiency",
        "inputs": {
            "flow": ids[FLOW],
            "suction_pressure": ids[SUCTION],
            "discharge_pressure": ids[DISCHARGE],
            "power": ids[POWER],
        },
        "constants": CONSTANTS,
        "name": "P1.EFF",
        "range_lo": 0,
        "range_hi": 100,
        **changes,
    }


def test_a_value_is_looked_at_saved_changed_and_removed(api: Any) -> None:
    client, h, db = api
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    _write(db, now - timedelta(hours=3), 180)
    choices = client.get(f"{API}/choices", params={"asset": "P-1"}, headers=h["root"]).json()
    formula = next(f for f in choices["formulas"] if f["code"] == "pump_efficiency")
    assert "centrifugal_pump" in formula["types"]
    assert {t["source_name"] for t in choices["tags"]} >= {FLOW, SUCTION, DISCHARGE, POWER}

    looked = client.post(f"{API}/preview", json=_body(db), headers=h["root"]).json()
    assert looked["values"] > 100
    assert looked["mean"][-1] == pytest.approx(60, abs=2)
    shown = {"asset": "P-1"}
    assert client.get(API, params=shown, headers=h["vera"]).json() == []  # nothing is saved yet

    made = client.post(API, json=_body(db), headers=h["root"])
    assert made.status_code == 201
    value = made.json()
    assert (value["tag"]["calculated"], value["tag"]["unit"]) == (True, "%")
    assert value["past"] == {"status": "queued", "percent": None, "error": None}
    _work(db)
    (listed,) = client.get(API, params=shown, headers=h["vera"]).json()
    assert (listed["past"], listed["inputs"]["flow"]["source_name"]) == (None, FLOW)
    tag = f"/api/v1/tags/{value['tag']['id']}"
    period = {"start": (now - timedelta(days=1)).isoformat(), "end": now.isoformat()}
    trend = client.get(f"{tag}/trend", params=period, headers=h["vera"]).json()
    assert trend["mean"][-1] == pytest.approx(60, abs=2)

    other = {"inputs": _body(db)["inputs"], "constants": {**CONSTANTS, "motor_efficiency": 50}}
    changed = client.put(f"{API}/{value['tag']['id']}", json=other, headers=h["root"]).json()
    assert changed["constants"]["motor_efficiency"] == 50
    assert changed["past"]["status"] == "queued"
    assert (value["revision"], changed["revision"]) == (1, 2)
    late = client.put(f"{API}/{value['tag']['id']}", json={**other, "seen": 1}, headers=h["root"])
    assert (late.status_code, late.json()["code"]) == (409, "changed_meanwhile")
    assert client.delete(f"{API}/{value['tag']['id']}", headers=h["root"]).status_code == 204
    assert client.get(API, params=shown, headers=h["vera"]).json() == []


def test_only_those_who_may_change_tags_may_change_a_value(api: Any) -> None:
    client, h, db = api
    value = client.post(API, json=_body(db), headers=h["root"]).json()["tag"]["id"]
    change = {"inputs": _body(db)["inputs"], "constants": CONSTANTS}
    for user in ("vera", "ana"):
        answers = (
            client.get(f"{API}/choices", params={"asset": "P-1"}, headers=h[user]),
            client.post(f"{API}/preview", json=_body(db), headers=h[user]),
            client.post(API, json=_body(db, name="P1.EFF2"), headers=h[user]),
            client.put(f"{API}/{value}", json=change, headers=h[user]),
            client.delete(f"{API}/{value}", headers=h[user]),
        )
        assert [a.status_code for a in answers] == [403] * 5


def test_what_a_user_may_not_see_is_refused_as_if_it_were_not_there(api: Any) -> None:
    client, h, db = api
    with db.session() as s:
        far = s.scalar(text("SELECT id FROM tag WHERE source_name = 'F1.FLOW'"))
    hidden = {**_body(db)["inputs"], "flow": far}  # type: ignore[dict-item]
    refused = client.post(f"{API}/preview", json=_body(db, inputs=hidden), headers=h["near"])
    unknown = {**hidden, "flow": 999_999}
    missing = client.post(f"{API}/preview", json=_body(db, inputs=unknown), headers=h["near"])
    assert refused.status_code == missing.status_code == 400
    assert refused.json()["detail"] == missing.json()["detail"]
    choices = client.get(f"{API}/choices", params={"asset": "P-1"}, headers=h["near"]).json()
    assert "F1.FLOW" not in {t["source_name"] for t in choices["tags"]}

    made = client.post(
        API, json=_body(db, asset="F-1", inputs=hidden, name="F1.EFF"), headers=h["root"]
    )
    value = made.json()["tag"]["id"]
    change = {"inputs": hidden, "constants": CONSTANTS}
    assert client.put(f"{API}/{value}", json=change, headers=h["near"]).status_code == 404
    assert client.delete(f"{API}/{value}", headers=h["near"]).status_code == 404
    assert client.get(API, params={"asset": "F-1"}, headers=h["near"]).status_code == 404

    own = client.post(API, json=_body(db, inputs=hidden), headers=h["root"])
    assert own.status_code == 201
    (shown,) = client.get(API, params={"asset": "P-1"}, headers=h["near"]).json()
    assert shown["inputs"]["flow"] == {"tag_id": None, "source_name": None, "asset_code": None}
    assert shown["inputs"]["power"]["source_name"] == POWER


# ---------------------------------------------------------------- machines side by side


@pytest.fixture
def sisters(request: pytest.FixtureRequest) -> tuple[Database, datetime]:
    """P-1 with a model, stopped for two of the last ten hours; P-2 of the same type, without
    a model, with its flow in another unit."""
    db, _ = request.getfixturevalue("modelled")
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=10)
    with db.session() as s:
        other = TagSpec("gw", "P2.FLOW", "P-2", "L/min", 0, 5000, 60)
        upsert_tag(s, ACTOR, other, role_code="flow")
        upsert_tag(s, ACTOR, TagSpec("gw", FLOW, "P-1", "m³/h", 0, 300, 60), role_code="flow")
        suction = TagSpec("gw", SUCTION, "P-1", "barg", 0, 10, 60)
        upsert_tag(s, ACTOR, suction, role_code="suction_pressure")
        second = s.scalar(text("SELECT id FROM tag WHERE source_name = 'P2.FLOW'"))
        write_samples(
            s,
            [
                SampleRow(tag, start + i * MINUTE, value, quality, None)
                for i in range(600)
                for tag, value, quality in (
                    (_ids(db)[FLOW], 0.0 if 240 <= i < 360 else 180.0, Quality.GOOD),
                    (second, 1e6 if i == 30 else 2000.0, Quality.BAD if i == 30 else Quality.GOOD),
                )
            ],
        )
        (head,) = list_model_heads(s)
        assert head.in_service is not None
        version = head.in_service.id
    store_scores(
        db,
        [
            ScoreRecord(head.id, version, start + i * MINUTE, *state)
            for i in range(600)
            for state in [
                ("Not in operating mode", "Unknown", None, None, 1.0, None, "stopped")
                if 240 <= i < 360
                else ("Running", "Normal", 10.0, 90.0 - (i == 30) * 20, 1.0, True, None)
            ]
        ],
    )
    return db, start


def _compare(
    db: Database, database_url: str, tmp_path: Path, start: datetime, end: datetime, **more: Any
) -> dict[str, Any]:
    with db.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        people = [RoleAssignment(Role.VIEWER)]
        create_user(
            s, ACTOR, username="vera", display_name="vera", password=PASSWORD, assignments=people
        )
        one, other = get_asset(s, "P-1").id, get_asset(s, "P-2").id
    settings = Settings(database_url=database_url, artefact_dir=tmp_path, _env_file=None)
    with TestClient(create_app(settings=settings, database=db), base_url="https://t") as client:
        login = {"username": "vera", "password": PASSWORD}
        token = client.post("/api/v1/auth/token", json=login).json()["access_token"]
        answer = client.get(
            f"/api/v1/assets/{one}/comparison",
            params={"with": other, "from": start.isoformat(), "to": end.isoformat(), **more},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


def test_machines_stand_side_by_side_in_the_same_steps(
    sisters: tuple[Database, datetime], database_url: str, tmp_path: Path
) -> None:
    db, start = sisters
    found = _compare(db, database_url, tmp_path, start, start + timedelta(hours=10), role="flow")
    first, second = found["machines"]
    at = [(datetime.fromisoformat(t) - start) / MINUTE for t in found["ts"]]
    step = found["step_s"] / 60
    assert (found["role"], found["unit"], step) == ("flow", "m³/h", 2)
    measured = ["flow", "pump_efficiency", "suction_pressure"]  # one of them calculated
    assert [m["role"] for m in found["measurements"]] == measured
    for i, minute in enumerate(at):
        stopped = 240 <= minute < 360
        assert first["values"][i] == (None if stopped else pytest.approx(180))  # and never 0
        assert first["health"][i] == (None if stopped else 70 if minute == 30 else 90)
    # Another unit is converted, a Bad sample left out; no model says when this one stood.
    assert second["values"] == [pytest.approx(120)] * len(at)
    assert second["health"] == [None] * len(at)


def test_a_long_period_is_read_from_the_roll_up(
    sisters: tuple[Database, datetime], database_url: str, tmp_path: Path
) -> None:
    db, start = sisters
    refresh_rollup(db, start, start + timedelta(hours=10))
    end = start + timedelta(hours=10)
    found = _compare(db, database_url, tmp_path, end - timedelta(days=40), end, role="flow", px=960)
    first = found["machines"][0]
    assert found["step_s"] == 3600
    assert first["values"][-10:] == [pytest.approx(180)] * 4 + [None] * 2 + [pytest.approx(180)] * 4


def test_any_period_and_width_can_be_compared(
    sisters: tuple[Database, datetime], database_url: str, tmp_path: Path
) -> None:
    """Also with more steps than the scores can be read in parts of."""
    db, start = sisters
    refresh_rollup(db, start, start + timedelta(hours=10))
    last = datetime.max.replace(tzinfo=UTC)
    for begin, end in (
        (datetime(1900, 1, 1, tzinfo=UTC), start + timedelta(hours=10)),
        (start, last),
        (datetime.min.replace(tzinfo=UTC), last),
    ):
        found = _compare(db, database_url, tmp_path, begin, end, role="flow", px=2000)
        assert len(found["ts"]) <= 2001
        assert any(v is not None for v in found["machines"][0]["values"])


def test_a_comparison_of_other_things_is_refused(api: Any) -> None:
    client, h, db = api
    with db.session() as s:
        ids = {c: get_asset(s, c).id for c in ("P-1", "P-2", "F-1", "SITE")}
        site = upsert_asset(
            s, ACTOR, AssetSpec("K-9", "K-9", AssetLevel.EQUIPMENT, "SITE", Criticality.A)
        )
        assert site
        ids["K-9"] = get_asset(s, "K-9").id

    def ask(user: str, *others: str, **more: object) -> tuple[int, str]:
        answer = client.get(
            f"/api/v1/assets/{ids['P-1']}/comparison",
            params={"with": [ids[o] for o in others], **more},
            headers=h[user],
        )
        return answer.status_code, answer.json().get("code", "")

    assert ask("vera", "P-2", "F-1")[0] == 200
    assert ask("vera")[0] == 200  # nothing chosen yet
    assert ask("near", "P-2")[0] == 404
    assert ask("vera", "K-9") == (400, "invalid_comparison")
    assert ask("vera", "P-2", role="flow") == (400, "invalid_comparison")  # no such tag
    assert ask("vera", "P-2", "F-1", "P-2", "F-1") == (400, "invalid_request")
