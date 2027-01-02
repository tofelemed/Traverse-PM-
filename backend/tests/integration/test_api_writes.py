"""Write endpoints follow the role matrix and the services' rules (plan 5.2c)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp.api import create_app
from pmp.core import Database, Role, RoleAssignment, Settings, create_user
from pmp.ingestion.rollup import refresh_rollup
from pmp.registry import sync_library
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    T0,
    deployed,
)

pytestmark = pytest.mark.integration
PASSWORD = "correct horse battery"


@pytest.fixture
def api(request: pytest.FixtureRequest, database_url: str, tmp_path: Path) -> Iterator[Any]:
    db: Database = request.getfixturevalue("deployed")
    with db.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        for name, role in (
            ("vera", Role.VIEWER),
            ("eng", Role.MODEL_ENGINEER),
            ("root", Role.ADMINISTRATOR),
        ):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name,
                password=PASSWORD,
                assignments=[RoleAssignment(role)],
            )
    settings = Settings(database_url=database_url, artefact_dir=tmp_path, _env_file=None)
    with TestClient(create_app(settings=settings, database=db), base_url="https://t") as client:

        def as_(user: str) -> dict[str, str]:
            token = client.post(
                "/api/v1/auth/token", json={"username": user, "password": PASSWORD}
            ).json()["access_token"]
            return {"Authorization": f"Bearer {token}"}

        yield client, {u: as_(u) for u in ("vera", "eng", "root")}


def test_viewers_cannot_change_the_registry(api: Any) -> None:
    client, h = api
    site = {"code": "SITE-Q", "name": "Q", "level": "site"}
    assert client.post("/api/v1/assets", json=site, headers=h["vera"]).status_code == 403
    assert client.post("/api/v1/assets", json=site, headers=h["root"]).status_code == 201
    bad = client.post(
        "/api/v1/assets", json={**site, "code": "X", "level": "planet"}, headers=h["root"]
    )
    assert (bad.status_code, bad.json()["code"]) == (400, "invalid_level")


def test_a_rejected_model_lists_every_problem(api: Any) -> None:
    client, h = api
    definition = {
        "asset": "EQ-1",
        "name": "bad",
        "sensors": ["EQ1.NOPE"],
        "training_periods": [{"start": "-2d", "end": "-1d"}],
        "validation_period": {"start": "-3d", "end": "-1d"},
    }
    response = client.post("/api/v1/models", json=definition, headers=h["eng"])
    body = response.json()
    assert (response.status_code, body["code"]) == (400, "model_refused")
    assert len(body["problems"]) >= 2
    assert client.post("/api/v1/models", json=definition, headers=h["root"]).status_code == 400
    assert client.post("/api/v1/models", json=definition, headers=h["vera"]).status_code == 403


def test_data_quality_changes_need_confirmation_when_much_is_excluded(api: Any) -> None:
    client, h = api
    harsh = {"scope": "global", "overrides": {"spike_pct": 0.001}, "days": 30}
    preview = client.post("/api/v1/dq/rules/preview", json=harsh, headers=h["eng"]).json()
    assert preview["warning"] is True
    wide = {"scope": "global", "overrides": {"flatline_window": 100_000}}
    for answer in (
        client.post("/api/v1/dq/rules/preview", json=wide, headers=h["eng"]),
        client.put("/api/v1/dq/rules", json=wide, headers=h["eng"]),
    ):
        assert answer.status_code == 400
        assert "at most 1000 samples" in answer.json()["detail"]
    viewer = client.put("/api/v1/dq/rules", json=harsh, headers=h["vera"])
    assert viewer.status_code == 403  # refused before any preview is shown (plan 6.7)
    refused = client.put("/api/v1/dq/rules", json=harsh, headers=h["eng"])
    assert (refused.status_code, refused.json()["code"]) == (409, "preview_warning")
    saved = client.put("/api/v1/dq/rules", json={**harsh, "confirm": True}, headers=h["eng"])
    assert saved.json()["rules"]["version"] == 1
    assert (
        client.get("/api/v1/dq/rules", params={"scope": "nonsense"}, headers=h["eng"]).status_code
        == 400
    )


def test_administrators_manage_users_over_the_api(api: Any) -> None:
    client, h = api
    users = {u["username"]: u for u in client.get("/api/v1/users", headers=h["root"]).json()}
    assert client.get("/api/v1/users", headers=h["eng"]).status_code == 403
    vera = users["vera"]["id"]
    details = {"display_name": "Vera Lind", "email": "vera@plant.example"}
    changed = client.patch(f"/api/v1/users/{vera}", json=details, headers=h["root"]).json()
    assert details.items() <= changed.items()
    cleared = client.patch(f"/api/v1/users/{vera}", json={"email": ""}, headers=h["root"]).json()
    assert (cleared["display_name"], cleared["email"]) == ("Vera Lind", None)
    off = client.patch(f"/api/v1/users/{vera}", json={"active": False}, headers=h["root"])
    assert off.json()["active"] is False
    assert client.get("/api/v1/auth/me", headers=h["vera"]).status_code == 401  # session ended
    weak = client.post(
        "/api/v1/users",
        json={"username": "x-new", "password": "short", "roles": [{"role": "viewer"}]},
        headers=h["root"],
    )
    assert (weak.status_code, weak.json()["code"]) == (400, "user_refused")


def test_what_someone_else_changed_since_is_not_replaced_without_notice(api: Any) -> None:
    client, h = api

    def change(method: str, url: str, body: dict[str, Any]) -> tuple[int, str]:
        answer = client.request(method, f"/api/v1{url}", json=body, headers=h["root"])
        return answer.status_code, answer.json().get("detail", "")

    tags = client.get("/api/v1/tags", params={"asset": "EQ-1"}, headers=h["root"]).json()["items"]
    tag = f"/tags/{tags[0]['id']}"
    seen = {"alarm_hi": tags[0]["alarm_hi"], "description": tags[0]["description"]}
    assert change("PATCH", tag, {"alarm_hi": 99, "seen": seen})[0] == 200
    late = {"alarm_hi": 98, "seen": seen}
    assert change("PATCH", tag, late) == (
        409,
        "Alarm high was changed meanwhile, to: 99. Save again to replace it.",
    )
    assert change("PATCH", tag, {"alarm_hi": 98})[0] == 200  # a client that sends none

    work = {
        "kind": "repair",
        "start_at": T0.isoformat(),
        "end_at": (T0 + timedelta(hours=2)).isoformat(),
        "description": "As it was",
    }
    url = f"/api/v1/assets/{tags[0]['asset_id']}/maintenance"
    event = client.post(url, json=work, headers=h["root"]).json()
    entry = f"/maintenance/{event['id']}"
    first = {**work, "description": "By the first", "seen": work}
    assert change("PUT", entry, first)[0] == 200
    status, why = change("PUT", entry, {**work, "kind": "overhaul", "seen": work})
    assert (status, "Description was changed meanwhile, to: By the first" in why) == (409, True)

    # The audit log names the records as people know them.
    for entity, name in (("tag", tags[0]["source_name"]), ("maintenance", "EQ-1")):
        found = client.get("/api/v1/audit", params={"entity": entity}, headers=h["root"]).json()
        assert found["items"][0]["name"] == name

    users = {u["username"]: u for u in client.get("/api/v1/users", headers=h["root"]).json()}
    vera = f"/users/{users['vera']['id']}"
    roles = {"roles": [{"role": "manager"}], "seen": {"roles": users["vera"]["roles"]}}
    assert change("PATCH", vera, roles)[0] == 200
    assert change("PATCH", vera, roles) == (
        409,
        "Role was changed meanwhile. Save again to replace it.",
    )


def _eq1(**changes: Any) -> dict[str, Any]:
    definition: dict[str, Any] = {
        "asset": "EQ-1",
        "name": "main",
        "sensors": [{"tag": "EQ1.T1", "required": True}, "EQ1.T2", "EQ1.T3"],
        "training_periods": [
            {"start": T0.isoformat(), "end": (LIVE - (LIVE - T0) / 4).isoformat()}
        ],
        "validation_period": {
            "start": (LIVE - (LIVE - T0) / 4).isoformat(),
            "end": LIVE.isoformat(),
        },
        "mode_filters": ["EQ1.MOTOR > 120"],
        "algorithm": "median",  # pipeline mechanics: the predictable placeholder
    }
    return {**definition, **changes}


def test_the_training_data_preview_shows_what_each_rule_removes(api: Any) -> None:
    client, h = api
    url = "/api/v1/models/training-data"
    found = client.post(url, json=_eq1(), params={"px": 50}, headers=h["eng"]).json()
    assert found["cycles"] == 3 * 1440
    assert found["mode_removed"] == 0  # the motor runs throughout
    removed = ["mode", "quality", "excluded", "outlier", "multivariate"]
    assert found["retained"] == found["cycles"] - sum(found[f"{r}_removed"] for r in removed)
    assert found["excluded_removed"] == 0
    assert 0 < found["multivariate_removed"] <= found["cycles"] // 1000 + 1  # the 0.1 % tail
    assert sum(found["clusters"]) == found["retained"]
    assert found["blocked"] is None
    assert [s["source_name"] for s in found["sensors"]] == ["EQ1.T1", "EQ1.T2", "EQ1.T3"]
    assert 40 <= len(found["buckets"]) <= 50
    assert found["bucket_s"] % 60 == 0
    assert len(found["excluded"]) == len(found["buckets"])
    assert all(0 <= x <= 1 for x in found["excluded"])
    assert set(found["values"]) == {"EQ1.T1", "EQ1.T2", "EQ1.T3"}
    assert all(len(v) == len(found["buckets"]) for v in found["values"].values())

    # A day excluded on the trend (UC-05 step 5) is left out and kept with the draft.
    day = {
        "start": (T0 + timedelta(days=1)).isoformat(),
        "end": (T0 + timedelta(days=2)).isoformat(),
    }
    trimmed = client.post(url, json=_eq1(exclusion_periods=[day]), headers=h["eng"]).json()
    assert 1000 < trimmed["excluded_removed"] <= 1440  # that day, less its bad cycles
    assert trimmed["retained"] < found["retained"]
    saved = client.post("/api/v1/models", json=_eq1(exclusion_periods=[day]), headers=h["eng"])
    assert saved.status_code == 201, saved.text
    model = client.get(f"/api/v1/models/{saved.json()['id']}", headers=h["eng"]).json()
    assert [p["start"][:10] for p in model["versions"][-1]["exclusion_periods"]] == [
        day["start"][:10]
    ]
    outside = {"start": LIVE.isoformat(), "end": (LIVE + timedelta(hours=1)).isoformat()}
    refused_period = client.post(url, json=_eq1(exclusion_periods=[outside]), headers=h["eng"])
    assert refused_period.status_code == 400
    assert "outside every training period" in refused_period.text

    stopped = client.post(
        url,
        json=_eq1(mode_filters=["EQ1.MOTOR > 500"]),
        headers=h["eng"],
    ).json()
    assert stopped["retained"] == 0
    # data quality runs first (UCS §6.4), so the mode rule takes what is left
    assert stopped["quality_removed"] + stopped["mode_removed"] == 3 * 1440
    assert stopped["blocked"].startswith("Training blocked: only 0 clean samples")
    assert all(x == 1 for x in stopped["excluded"])

    refused = client.post(url, json=_eq1(sensors=["EQ1.NOPE"]), headers=h["eng"])
    assert (refused.status_code, refused.json()["code"]) == (400, "model_refused")
    assert client.post(url, json=_eq1(), headers=h["vera"]).status_code == 403


def test_a_new_draft_without_alert_rules_keeps_the_models_rules(api: Any) -> None:
    client, h = api
    model = next(m for m in client.get("/api/v1/models", headers=h["eng"]).json())
    before = client.get(f"/api/v1/models/{model['id']}", headers=h["eng"]).json()["alert_rules"]
    assert len(before) == 2
    saved = client.post("/api/v1/models", json=_eq1(), headers=h["eng"])
    assert saved.status_code == 201
    body = saved.json()
    assert (body["latest"]["status"], body["latest"]["version"]) == ("Draft", 2)
    assert [r["id"] for r in body["alert_rules"]] == [r["id"] for r in before]


@pytest.mark.parametrize("empty", ["0001-01-01T00:00:00+14:00", "1899-12-30T00:00:00Z"])
def test_a_time_that_could_not_be_read_back_is_refused(
    api: Any,
    deployed: Database,  # noqa: F811
    empty: str,
) -> None:
    """Programs send such times for an empty date. One that is stored would fail every list it
    is in, for the whole plant."""
    client, h = api
    with deployed.session() as s:
        pump = s.scalar(text("SELECT id FROM asset WHERE code = 'EQ-1'"))
        version = s.scalar(text("SELECT max(id) FROM model_version"))
    case = client.post(
        "/api/v1/cases/failures",
        json={"asset": "EQ-1", "failed_at": LIVE.isoformat()},
        headers=h["eng"],
    ).json()["id"]
    with deployed.session() as s:
        s.execute(text(f"UPDATE \"case\" SET status = 'Monitoring' WHERE id = {case}"))
    works = f"/api/v1/assets/{pump}/maintenance"
    work = {"kind": "repair", "start_at": LIVE.isoformat()}
    close = {"outcome": "true_finding", "mode_other": "Seal"}
    end_of_calendar = {
        "start_at": "9999-12-31T10:00:00-14:00",
        "end_at": "9999-12-31T11:00:00-14:00",
        "reason": "x",
    }
    for url, body in (
        ("/api/v1/cases/failures", {"asset": "EQ-1", "failed_at": empty}),
        (f"/api/v1/cases/{case}/close", {**close, "dcs_alarm_at": empty}),
        (f"/api/v1/cases/{case}/close", {**close, "functional_failure_at": empty}),
        (works, {**work, "start_at": empty}),
        (works, {**work, "start_at": empty, "end_at": empty}),
        (works, {**work, "fault_from": empty}),
        (f"/api/v1/assets/{pump}/outages", end_of_calendar),
        (f"/api/v1/versions/{version}/rescore", {"start": empty, "end": "1899-12-31T00:00:00Z"}),
        ("/api/v1/models", _eq1(training_periods=[{"start": empty, "end": T0.isoformat()}])),
    ):
        answer = client.post(url, json=body, headers=h["eng"])
        assert answer.status_code == 400, f"{url} {body}: {answer.text}"
        assert "before 1970" in answer.text or "outside the calendar" in answer.text
    for url in ("/api/v1/cases", "/api/v1/outages", works, "/api/v1/reports/open-risk"):
        assert client.get(url, headers=h["vera"]).status_code == 200, url


def test_no_text_is_kept_without_a_limit(
    api: Any,
    deployed: Database,  # noqa: F811
) -> None:
    """Each change keeps the text before and after it in the audit log, for seven years."""
    client, h = api
    with deployed.session() as s:
        sync_library(s)
        pump, tag, source = s.execute(
            text("SELECT a.id, t.id, t.source FROM tag t JOIN asset a ON a.id = t.asset_id LIMIT 1")
        ).one()
        kind, role = s.execute(
            text(
                "SELECT a.code, r.code FROM type_role tr JOIN asset_type a ON a.id = asset_type_id"
                " JOIN role r ON r.id = role_id WHERE r.quantity = 'temperature' LIMIT 1"
            )
        ).one()
    long = "x" * 2001
    site = {"code": "SITE-Q", "name": "Q", "level": "site"}
    mode = {
        "asset_type": kind,
        "code": "wear",
        "name": "Wear",
        "symptoms": [{"role": role, "direction": "up", "weight": 1}],
    }
    profile = {"name": "DCS", "source": source}
    assert client.put("/api/v1/library", json=mode, headers=h["eng"]).status_code == 200
    for method, path, body in (
        ("POST", "assets", {**site, "description": long}),
        ("PATCH", f"assets/{pump}", {"description": long}),
        ("PATCH", f"tags/{tag}", {"description": long}),
        ("POST", "gateway-sources", {"code": "gw-q-01", "name": "Q", "description": long}),
        ("PATCH", f"gateway-sources/{source}", {"name": "Q", "description": long}),
        ("PUT", "library", {**mode, "name": long}),
        ("PUT", "library", {**mode, "description": long}),
        ("PUT", "library", {**mode, "comment": long}),
        ("PUT", "library", {**mode, "tasks": [long]}),
        ("PUT", "library", {**mode, "tasks": [{"description": long}]}),
        ("PUT", "dq/rules", {"scope": "global", "overrides": {}, "comment": long, "confirm": True}),
        ("POST", "import-profiles", {**profile, "description": long}),
        ("POST", "import-profiles", {**profile, "settings": {"ts_column": long}}),
        ("POST", "import-profiles", {**profile, "settings": {"ts_format": f"%d{long}"}}),
        ("POST", "import-profiles", {**profile, "aliases": {long: "EQ1.T1"}}),
        ("POST", "models", _eq1(name="long", description=long)),
        ("POST", "models", _eq1(name="long", params={"note": long * 50})),
    ):
        answer = client.request(method, f"/api/v1/{path}", json=body, headers=h["root"])
        if answer.status_code == 403:
            answer = client.request(method, f"/api/v1/{path}", json=body, headers=h["eng"])
        assert answer.status_code == 400, f"{method} {path}: {answer.text[:300]}"
        assert " characters" in answer.text or "too long" in answer.text, answer.text[:300]


def test_every_response_carries_the_security_headers(api: Any) -> None:
    """Plan 6.7 (audit, ARC §9.3): ASVS L1 headers, HSTS behind HTTPS cookies."""
    client, h = api
    response = client.get("/api/v1/models", headers=h["vera"])
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["Strict-Transport-Security"].startswith("max-age=")


def test_stored_history_is_reported_per_tag(api: Any, deployed: Database) -> None:  # noqa: F811
    client, h = api
    refresh_rollup(deployed, T0, LIVE)  # as the worker does every few minutes
    coverage = client.get("/api/v1/tags/coverage", headers=h["vera"])
    assert coverage.status_code == 200
    rows = coverage.json()
    assert rows, "the deployed model's tags have samples"
    first = rows[0]
    assert first["samples"] > 0
    assert first["first_ts"] <= first["last_ts"]


def test_history_imports_are_listed_for_those_who_import(api: Any) -> None:
    client, h = api
    assert client.get("/api/v1/ingest/backfill", headers=h["vera"]).status_code == 403
    listed = client.get("/api/v1/ingest/backfill", headers=h["eng"])
    assert listed.status_code == 200
    assert isinstance(listed.json(), list)
