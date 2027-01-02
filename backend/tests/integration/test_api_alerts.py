"""Alert, priority-matrix, job and fleet-KPI endpoints (plan 5.2b; UC-10, FR-ALM-02 to -04,
FR-VIS-01)."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import case, text

from pmp.api import create_app
from pmp.core import Database, Role, RoleAssignment, Settings, create_user
from pmp.registry import AssetLevel, AssetSpec, find_asset, upsert_asset
from tests.integration.conftest import statements
from tests.integration.test_alerts import _raise_one, _run, _scheduler
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration
PASSWORD = "correct horse battery"


@pytest.fixture
def api(
    request: pytest.FixtureRequest, database_url: str, tmp_path: Path
) -> Iterator[dict[str, Any]]:
    db: Database = request.getfixturevalue("deployed")
    with db.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        upsert_asset(s, ACTOR, AssetSpec("SITE-Z", "Elsewhere", AssetLevel.SITE))
        site_z = find_asset(s, "SITE-Z")
        assert site_z is not None
        for name, role, scope in (
            ("vera", Role.VIEWER, None),
            ("ann", Role.ANALYST, None),
            ("zed", Role.ANALYST, site_z.id),
            ("eng", Role.MODEL_ENGINEER, None),
        ):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name.capitalize(),
                password=PASSWORD,
                assignments=[RoleAssignment(role, scope)],
            )
    alert_id = _raise_one(db)  # a DI Warning, P2, on EQ-1 (criticality A)
    settings = Settings(database_url=database_url, artefact_dir=tmp_path, _env_file=None)
    with TestClient(create_app(settings=settings, database=db), base_url="https://t") as client:
        headers = {}
        for name in ("vera", "ann", "zed", "eng"):
            token = client.post(
                "/api/v1/auth/token", json={"username": name, "password": PASSWORD}
            ).json()["access_token"]
            headers[name] = {"Authorization": f"Bearer {token}"}
        yield {"client": client, "h": headers, "db": db, "alert_id": alert_id}


def call(api: dict[str, Any], method: str, path: str, user: str, **kwargs: Any) -> Any:
    return api["client"].request(method, path, headers=api["h"][user], **kwargs)


def test_the_alert_list_with_filters_and_scope(api: dict[str, Any]) -> None:
    body = call(api, "GET", "/api/v1/alerts", "vera").json()
    (alert,) = body["items"]
    assert (alert["state"], alert["priority"], alert["asset_code"]) == (
        "Active-Unacknowledged",
        "P2",
        "EQ-1",
    )
    assert alert["kind"] == "di"
    # what the list shows beside the alert (wireframe 02)
    assert alert["asset_path"].endswith("EQ-1")
    assert alert["version"] == 1
    assert alert["di"] is not None
    assert (alert["persistence_n"], alert["persistence_m"]) == (2, 2)  # the test rule: 2 of 2
    assert (
        call(api, "GET", "/api/v1/alerts", "vera", params={"priority": "P1"}).json()["items"] == []
    )
    assert (
        len(call(api, "GET", "/api/v1/alerts", "vera", params={"asset": "SITE-A"}).json()["items"])
        == 1
    )
    assert call(api, "GET", "/api/v1/alerts", "zed").json()["items"] == []  # out of scope
    assert call(api, "GET", f"/api/v1/alerts/{alert['id']}", "zed").status_code == 404
    assert call(api, "GET", "/api/v1/alerts", "vera", params={"asset": "NOPE"}).status_code == 404


def test_cleared_at_is_when_the_condition_returned_to_normal(api: dict[str, Any]) -> None:
    (active,) = call(api, "GET", "/api/v1/alerts", "vera").json()["items"]
    assert active["cleared_at"] is None  # still active
    with api["db"].session() as s:  # the same readings, now below the limits
        s.execute(text("UPDATE alert_rule SET warning = 90, alert = 95"))
    (change,) = _run(_scheduler(api["db"], minutes=3), 6)
    assert change.action == "warning_over"  # after 5 cycles in a row: a warning closes by itself
    (cleared,) = call(api, "GET", "/api/v1/alerts", "vera", params={"include_closed": True}).json()[
        "items"
    ]
    assert datetime.fromisoformat(cleared["cleared_at"]) == LIVE + timedelta(minutes=7)


def test_one_alert_with_trace_and_history(api: dict[str, Any]) -> None:
    body = call(api, "GET", f"/api/v1/alerts/{api['alert_id']}", "vera").json()
    assert body["trace"]["rule"]["kind"] == "di"
    assert [h["action"] for h in body["history"]] == ["raise"]


def test_acting_on_alerts_follows_the_matrix(api: dict[str, Any]) -> None:
    alert_id = api["alert_id"]
    refused = call(api, "POST", f"/api/v1/alerts/{alert_id}/ack", "vera")
    assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
    acked = call(api, "POST", f"/api/v1/alerts/{alert_id}/ack", "ann", json={"comment": "on it"})
    assert acked.status_code == 200
    assert acked.json()[0]["state"] == "Active-Acknowledged"
    again = call(api, "POST", "/api/v1/alerts/ack", "ann", json={"ids": [alert_id]})
    assert (again.status_code, again.json()["code"]) == (409, "invalid_state")
    too_long = call(
        api,
        "POST",
        "/api/v1/alerts/shelve",
        "ann",
        json={"ids": [alert_id], "reason": "work", "minutes": 8 * 24 * 60},
    )
    assert too_long.status_code == 409
    shelved = call(
        api,
        "POST",
        "/api/v1/alerts/shelve",
        "ann",
        json={"ids": [alert_id], "reason": "turndown", "minutes": 60, "request_review": True},
    )
    assert shelved.json()[0]["state"] == "Shelved"
    (review,) = call(api, "GET", "/api/v1/model-reviews", "vera").json()
    assert (review["source"], review["alert_id"]) == ("alert", alert_id)
    assert review["reason"].endswith("training did not cover: turndown")
    assert review["requested_by"] == "Ann"
    models = {m["id"]: m for m in call(api, "GET", "/api/v1/models", "vera").json()}
    assert models[review["model_id"]]["open_reviews"] == 1
    back = call(api, "POST", f"/api/v1/alerts/{alert_id}/unshelve", "ann")
    assert back.json()[0]["state"] == "Active-Unacknowledged"
    assert call(api, "POST", "/api/v1/alerts/ack", "ann", json={"ids": [999]}).status_code == 404
    history = call(api, "GET", f"/api/v1/alerts/{alert_id}", "vera").json()["history"]
    assert [(h["action"], h["user"]) for h in history[:2]] == [
        ("raise", None),
        ("acknowledge", "Ann"),
    ]
    assert history[1]["comment"] == "on it"


def test_the_priority_matrix(api: dict[str, Any]) -> None:
    cells = call(api, "GET", "/api/v1/priority-matrix", "vera").json()
    assert {"criticality": "A", "severity": "Alert", "priority": "P1"} in cells
    cell = {"criticality": "A", "severity": "Warning", "priority": "P1"}
    assert call(api, "PUT", "/api/v1/priority-matrix", "ann", json=cell).status_code == 403
    try:
        changed = call(api, "PUT", "/api/v1/priority-matrix", "eng", json=cell).json()
        assert [(a["id"], a["priority"]) for a in changed] == [(api["alert_id"], "P1")]
    finally:
        cell["priority"] = "P2"
        call(api, "PUT", "/api/v1/priority-matrix", "eng", json=cell)


def test_fleet_kpis(api: dict[str, Any]) -> None:
    kpis = call(api, "GET", "/api/v1/fleet/kpis", "vera").json()
    # The one open alert is a warning: on the watch list, not among the alerts.
    assert (kpis["open_alerts"], kpis["warnings"]) == ({}, 1)
    assert kpis["unacknowledged_alerts"] == {}
    assert sum(kpis["assets_by_band"].values()) == 1
    assert sum(kpis["sensors_by_status"].values()) == 4
    assert kpis["models_by_status"] == {"Running": 1}
    assert len(kpis["stale_models"]) == 1  # the test's cycle is months before now
    assert kpis["last_cycle"] is not None  # the live indicator's "scored HH:MM"
    site = call(api, "GET", "/api/v1/fleet/kpis", "vera", params={"asset": "SITE-A"}).json()
    assert (site["warnings"], sum(site["assets_by_band"].values())) == (1, 1)
    elsewhere = {"asset": "NOPE"}
    assert call(api, "GET", "/api/v1/fleet/kpis", "vera", params=elsewhere).status_code == 404
    scoped = call(api, "GET", "/api/v1/fleet/kpis", "zed").json()
    assert (scoped["open_alerts"], scoped["warnings"]) == ({}, 0)
    assert scoped["stale_models"] == []
    assert scoped["last_cycle"] is None


def test_jobs_are_readable_by_users(api: dict[str, Any]) -> None:
    add = text(
        "INSERT INTO job (type, payload, status, attempts, max_attempts) "
        "SELECT 'model.train', CAST(:payload AS jsonb), 'queued', 0, 5 RETURNING id"
    )
    with api["db"].session() as s:
        version = s.execute(text("SELECT max(id) FROM model_version")).scalar_one()
        training = s.execute(add, {"payload": json.dumps({"version_id": version})}).scalar_one()
        plant_wide = s.execute(add, {"payload": "{}"}).scalar_one()
    assert call(api, "GET", f"/api/v1/jobs/{training}", "vera").json()["status"] == "queued"
    assert api["client"].get(f"/api/v1/jobs/{training}").status_code == 401
    assert call(api, "GET", f"/api/v1/jobs/{training}", "zed").status_code == 404  # elsewhere
    # A job that is not of one model is for the people who look after the data.
    assert call(api, "GET", f"/api/v1/jobs/{plant_wide}", "vera").status_code == 404
    assert call(api, "GET", f"/api/v1/jobs/{plant_wide}", "eng").status_code == 200


def test_the_docs_offer_a_bearer_token(api: dict[str, Any]) -> None:
    schema = call(api, "GET", "/api/v1/openapi.json", "vera").json()
    assert "HTTPBearer" in schema["components"]["securitySchemes"]


def test_a_thousand_alerts_filter_in_under_a_second(api: dict[str, Any]) -> None:
    """NFR-PERF-03 / FR-ALM-03: filtering 1,000 alerts in under 1 s."""
    with api["db"].session() as s:
        s.execute(
            text(
                "INSERT INTO alert (model_id, kind, state, severity, priority, condition_active,"
                " raised_at, version_id, trace) "
                "SELECT a.model_id, 'di', (ARRAY['Active-Unacknowledged','Active-Acknowledged',"
                "'RTN-Unacknowledged','Shelved'])[1 + i % 4], 'Warning', 'P' || (1 + i % 4), true,"
                " :t + i * interval '1 minute', a.version_id, '{}' "
                "FROM alert a, generate_series(1, 1000) i WHERE a.id = :id"
            ),
            {"t": LIVE, "id": api["alert_id"]},
        )
    started = time.perf_counter()
    response = call(
        api,
        "GET",
        "/api/v1/alerts",
        "vera",
        params={"priority": ["P1", "P2"], "state": "Active-Unacknowledged", "limit": 1000},
    )
    elapsed = time.perf_counter() - started
    assert response.status_code == 200
    assert len(response.json()["items"]) == 251  # 250 P1 unacknowledged + the original P2
    assert elapsed < 1.0, f"{elapsed:.2f} s"
    page_one = call(api, "GET", "/api/v1/alerts", "vera", params={"limit": 400}).json()
    page_two = call(
        api,
        "GET",
        "/api/v1/alerts",
        "vera",
        params={"limit": 400, "cursor": page_one["next_cursor"]},
    ).json()
    ids = [a["id"] for a in page_one["items"] + page_two["items"]]
    assert len(ids) == len(set(ids)) == 800
    items = page_one["items"] + page_two["items"]
    unacked = [a["state"] in ("Active-Unacknowledged", "RTN-Unacknowledged") for a in items]
    assert unacked == sorted(unacked, reverse=True)  # every unacknowledged alert first
    first = [a["priority"] for a in items[: unacked.count(True)]]
    assert first == sorted(first)  # then by priority

    # Plan 6.7 (audit, FR-ALM-03): other sort orders and age filters, paged the same way.
    for sort, key, reverse in (("newest", "raised_at", True), ("oldest", "raised_at", False)):
        one = call(api, "GET", "/api/v1/alerts", "vera", params={"sort": sort, "limit": 300})
        two = call(
            api,
            "GET",
            "/api/v1/alerts",
            "vera",
            params={"sort": sort, "limit": 300, "cursor": one.json()["next_cursor"]},
        )
        got = [a[key] for a in one.json()["items"] + two.json()["items"]]
        assert got == sorted(got, reverse=reverse)
    severity = call(api, "GET", "/api/v1/alerts", "vera", params={"sort": "severity"}).json()
    assert severity["items"][0]["severity"] == "Warning"  # all are warnings here
    recent = call(
        api,
        "GET",
        "/api/v1/alerts",
        "vera",
        params={"raised_after": (LIVE + timedelta(minutes=990)).isoformat(), "limit": 1000},
    ).json()
    assert {
        a["raised_at"] >= (LIVE + timedelta(minutes=990)).isoformat() for a in recent["items"]
    } == {True}
    bad = call(api, "GET", "/api/v1/alerts", "vera", params={"sort": "nonsense"})
    assert bad.status_code == 400

    # Plan 9.4 (FR-ALM-03): ranked sorts (urgency, persistence, case) page the same way.
    from pmp.alerting import AlertColumns, AlertQuery, search_alerts

    with api["db"].session() as s:
        every, _ = search_alerts(s, AlertQuery(), limit=10_000)
        ranks = {a.id: a.id % 3 for a in every[::2]}  # half ranked 0 to 2, half unranked
        rank = case(ranks, value=AlertColumns.id)
        query = AlertQuery(sort="urgency", rank=rank)
        seen: list[int] = []
        after = None
        while True:
            page, after = search_alerts(s, query, after=after, limit=300)
            seen += [a.id for a in page]
            if after is None:
                break
    order = [ranks.get(i, 10**9) for i in seen]
    assert len(seen) == len(set(seen)) == len(every)
    assert order == sorted(order)  # ranked first, lowest rank first, then the rest


def test_the_list_reads_a_page_however_many_alerts_have_ended(api: dict[str, Any]) -> None:
    """What is asked of the database grows with the page, not with the years of alerts."""
    with api["db"].session() as s:
        s.execute(
            text(
                "INSERT INTO alert (model_id, kind, state, severity, priority, condition_active,"
                " raised_at, closed_at, version_id, trace) "
                "SELECT a.model_id, 'di', 'Normal', 'Alert', 'P1', false,"
                " :t - i * interval '1 hour', :t, a.version_id, '{}' "
                "FROM alert a, generate_series(1, 3000) i WHERE a.id = :id"
            ),
            {"t": LIVE, "id": api["alert_id"]},
        )
    closed = {"include_closed": True}
    for params in (
        {"to_judge": True, "sort": "newest"},
        {**closed, "has_case": False},
        {**closed, "sort": "urgency"},
        {**closed, "sort": "persistence"},
        {**closed, "sort": "case"},
    ):
        with statements(api["db"]) as sent:
            found = call(api, "GET", "/api/v1/alerts", "vera", params={**params, "limit": 20})
        assert len(found.json()["items"]) == 20, params
        assert max(map(len, sent)) < 5_000, params


def test_an_action_on_many_alerts_takes_no_more_statements_than_on_few(api: dict[str, Any]) -> None:
    """The rows are locked meanwhile, and the scoring of the same models waits for them."""
    with api["db"].session() as s:
        s.execute(
            text(
                "INSERT INTO alert (model_id, kind, state, severity, priority, condition_active,"
                " raised_at, version_id, trace) "
                "SELECT a.model_id, 'di', 'Active-Unacknowledged', 'Alert', 'P1', true, :t,"
                " a.version_id, '{}' FROM alert a, generate_series(1, 90) i WHERE a.id = :id"
            ),
            {"t": LIVE, "id": api["alert_id"]},
        )
        ids = s.scalars(text("SELECT id FROM alert WHERE severity = 'Alert' ORDER BY id")).all()
        before = s.scalar(text("SELECT count(*) FROM audit_log WHERE entity = 'alert'"))
    work = {"reason": "work", "minutes": 60}

    def sent(path: str, ids: list[int], **body: Any) -> int:
        with statements(api["db"]) as seen:
            done = call(api, "POST", f"/api/v1/alerts/{path}", "ann", json={"ids": ids, **body})
        assert (done.status_code, len(done.json())) == (200, len(ids)), done.text
        return len(seen)

    few, many = list(ids[:5]), list(ids[5:])
    assert sent("ack", few) == sent("ack", many)
    assert sent("shelve", few, **work) == sent("shelve", many, **work)
    assert sent("unshelve", few) == sent("unshelve", many)
    with api["db"].session() as s:
        logged = s.execute(
            text("SELECT count(*), count(DISTINCT alert_id) FROM alert_event WHERE user_id > 0")
        ).one()
        audited = s.scalar(text("SELECT count(*) FROM audit_log WHERE entity = 'alert'"))
    assert tuple(logged) == (3 * 90, 90)
    assert (audited or 0) - (before or 0) == 3 * 90


def test_the_ranked_sorts_follow_what_the_list_shows(api: dict[str, Any]) -> None:
    """Four sensor alerts: how persistent they are, how urgent and in which case."""
    with api["db"].session() as s:
        model, version = s.execute(
            text("SELECT model_id, version_id FROM alert WHERE id = :id"), {"id": api["alert_id"]}
        ).one()
        given = {"m": model, "v": version, "t": LIVE}
        tags = s.scalars(text("SELECT id FROM tag ORDER BY id LIMIT 4")).all()
        ids: list[int] = []
        for tag, severity, levels in (
            (tags[0], "Warning", [2, 2, 0, 0, 1]),
            (tags[1], "Alert", [2, 1, 2, 1, 2]),
            (tags[2], "Warning", [0, 1, 1, 1, 1, 1]),
            (tags[3], "Alert", [1, 1, 1, 1, 1]),
        ):
            each = {**given, "tag": tag, "severity": severity, "levels": json.dumps(levels)}
            ids += s.scalars(
                text(
                    "WITH r AS (INSERT INTO alert_rule (model_id, kind, tag_id, warning, alert)"
                    " VALUES (:m, 'sensor', :tag, 3, 5)"
                    " ON CONFLICT (model_id, tag_id) WHERE kind = 'sensor'"
                    " DO UPDATE SET warning = 3 RETURNING id),"
                    " k AS (INSERT INTO alert_rule_state (rule_id, levels, clear_count, last_cycle)"
                    " SELECT id, CAST(:levels AS jsonb), 0, :t FROM r ON CONFLICT (rule_id)"
                    " DO UPDATE SET levels = excluded.levels)"
                    " INSERT INTO alert (rule_id, model_id, kind, tag_id, state, severity,"
                    " priority, condition_active, raised_at, version_id, trace)"
                    " SELECT id, :m, 'sensor', :tag, 'Active-Acknowledged',"
                    " :severity, 'P2', true, :t, :v, '{}' FROM r"
                    " RETURNING id"
                ),
                each,
            )
        for alert_id, target, kind, urgency in (
            (ids[0], "actual", "alarm", "Low"),
            (ids[0], "actual", "alarm", "High"),  # the newer one counts
            (ids[1], "actual", "alarm", "Medium"),
            (ids[1], "di", "alert", "Immediate"),  # over: the alert is past the model's limit
            (ids[3], "actual", "alarm", "Immediate"),
        ):
            s.execute(
                text(
                    "INSERT INTO forecast (model_id, version_id, alert_id, target,"
                    " threshold_kind, threshold, direction, window_days, at, params, points,"
                    " valid, urgency, series)"
                    " VALUES (:m, :v, :alert, :target, :kind, 1, 1, 7, :t, '{}', 9, true, :urgency,"
                    " '{}')"
                ),
                {**given, "alert": alert_id, "target": target, "kind": kind, "urgency": urgency},
            )
        for alert_id in (ids[2], ids[0]):
            s.execute(
                text(
                    'WITH c AS (INSERT INTO "case" (asset_id, title, status, priority, snapshot)'
                    " SELECT asset_id, 'x', 'Open', 'P2', '{}' FROM model WHERE id = :m"
                    " RETURNING id)"
                    " INSERT INTO case_alert (case_id, alert_id, open)"
                    " SELECT id, :alert, true FROM c"
                ),
                {"m": model, "alert": alert_id},
            )

    def listed(**params: Any) -> list[dict[str, Any]]:
        """Of the four, in the order of the list, read one by one."""
        items: list[dict[str, Any]] = []
        cursor: dict[str, str] = {}
        while True:
            page = call(
                api, "GET", "/api/v1/alerts", "ann", params={"limit": 1, **params, **cursor}
            )
            items += page.json()["items"]
            if page.json()["next_cursor"] is None:
                return [i for i in items if i["id"] in ids]
            cursor = {"cursor": page.json()["next_cursor"]}

    persistent = [(i["id"], i["persistence_n"]) for i in listed(sort="persistence")]
    assert persistent[0] == (ids[2], 5)
    assert sorted(persistent[1:3]) == [(ids[0], 3), (ids[1], 3)]
    assert persistent[3] == (ids[3], 0)
    urgent = [(i["id"], i["forecast_urgency"]) for i in listed(sort="urgency")]
    assert urgent == [
        *((ids[3], "Immediate"), (ids[0], "High"), (ids[1], "Medium"), (ids[2], None)),
    ]
    assert [i["id"] for i in listed(sort="case")][:2] == [ids[2], ids[0]]
    assert {i["id"] for i in listed(has_case=True)} == {ids[0], ids[2]}
    assert {i["id"] for i in listed(has_case=False)} == {ids[1], ids[3]}
    assert [i["id"] for i in listed(urgency="Medium")] == [ids[1]]


def test_an_alert_that_ended_without_a_case_waits_to_be_judged(api: dict[str, Any]) -> None:
    def waiting(user: str = "ann") -> list[int]:
        found = call(api, "GET", "/api/v1/alerts", user, params={"to_judge": True}).json()
        return [a["id"] for a in found["items"]]

    alert_id = api["alert_id"]
    said = {"ids": [alert_id], "judgement": "false", "comment": "Gauge was being cleaned"}

    def change(what: str) -> None:
        with api["db"].session() as s:
            s.execute(text(f"UPDATE alert SET {what} WHERE id = :id"), {"id": alert_id})

    change("condition_active = false")
    assert waiting() == []  # a warning: nobody is asked about it
    assert call(api, "POST", "/api/v1/alerts/judge", "ann", json=said).status_code == 409
    change("severity = 'Alert', condition_active = true")
    assert waiting() == []
    assert call(api, "POST", "/api/v1/alerts/judge", "ann", json=said).status_code == 409
    change("condition_active = false")
    assert (waiting(), waiting("zed")) == ([alert_id], [])
    assert call(api, "POST", "/api/v1/alerts/judge", "vera", json=said).status_code == 403
    (judged,) = call(api, "POST", "/api/v1/alerts/judge", "ann", json=said).json()
    assert judged["judgement"] == "false"
    assert waiting() == []
    history = call(api, "GET", f"/api/v1/alerts/{alert_id}", "ann").json()["history"]
    assert history[-1]["comment"] == "False alert. Gauge was being cleaned"
    # A later judgement replaces it, as long as no case judges the alert.
    again = {**said, "judgement": "real"}
    (changed,) = call(api, "POST", "/api/v1/alerts/judge", "ann", json=again).json()
    assert changed["judgement"] == "real"
    one = f"/api/v1/alerts/{alert_id}"
    assert call(api, "GET", one, "ann").json()["judging_case"] is None
    change("closed_at = NULL")
    case = call(api, "POST", "/api/v1/cases", "ann", json={"alert_ids": [alert_id]}).json()
    assert call(api, "GET", one, "ann").json()["judging_case"] == case["number"]
    refused = call(api, "POST", "/api/v1/alerts/judge", "ann", json=said)
    assert refused.json()["detail"] == (
        f"The outcome of {case['number']} judges alert A-{alert_id}"
    )


def test_acknowledging_an_alert_that_has_ended_can_judge_it(api: dict[str, Any]) -> None:
    with api["db"].session() as s:
        s.execute(
            text(
                "UPDATE alert SET severity = 'Alert', state = 'RTN-Unacknowledged', "
                "condition_active = false WHERE id = :id"
            ),
            {"id": api["alert_id"]},
        )
    body = {"ids": [api["alert_id"]], "judgement": "outage"}
    (alert,) = call(api, "POST", "/api/v1/alerts/ack", "ann", json=body).json()
    assert (alert["state"], alert["judgement"]) == ("Normal", "outage")
