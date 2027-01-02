"""Read endpoints for the screens (plan 5.2a; ARC §7.3, FR-HLT-01, FR-VIS-02, NFR-PERF-03)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import product
from pathlib import Path
from typing import Any
from unittest.mock import ANY
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp.api import create_app
from pmp.core import Database, Role, RoleAssignment, Settings, create_user
from pmp.ingestion import Quality, SampleRow, write_samples
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    TagSpec,
    find_asset,
    find_tag,
    upsert_asset,
    upsert_tag,
)
from pmp.scoring import Scheduler
from tests.integration.stored import change_scores, stored_scores
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    Clock,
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
        upsert_asset(s, ACTOR, AssetSpec("SITE-B", "Site B", AssetLevel.SITE))
        site_b = find_asset(s, "SITE-B")
        assert site_b is not None
        for name, role, scope in (
            ("viewer", Role.VIEWER, None),
            ("bob", Role.ANALYST, site_b.id),
            ("root", Role.ADMINISTRATOR, None),
        ):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name,
                password=PASSWORD,
                assignments=[RoleAssignment(role, scope)],
            )
    scheduler = Scheduler(db, clock=Clock(LIVE + timedelta(minutes=1, seconds=30)))
    for _ in range(3):
        scheduler.tick()
        scheduler.clock.now += timedelta(minutes=1)  # type: ignore[attr-defined]
    scheduler.clock.now = LIVE + timedelta(days=2, seconds=30)  # type: ignore[attr-defined]
    scheduler.tick()  # data stopped: Insufficient data, no DI
    settings = Settings(database_url=database_url, artefact_dir=tmp_path, _env_file=None)
    with TestClient(create_app(settings=settings, database=db), base_url="https://t") as client:
        headers = {}
        for name in ("viewer", "bob", "root"):
            token = client.post(
                "/api/v1/auth/token", json={"username": name, "password": PASSWORD}
            ).json()["access_token"]
            headers[name] = {"Authorization": f"Bearer {token}"}
        yield {"client": client, "headers": headers, "db": db}


def get(api: dict[str, Any], path: str, user: str = "viewer", **params: Any) -> Any:
    return api["client"].get(path, headers=api["headers"][user], params=params)


def test_reads_need_a_signed_in_user(api: dict[str, Any]) -> None:
    response = api["client"].get("/api/v1/assets")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"


def test_the_tree_carries_the_health_roll_up(api: dict[str, Any]) -> None:
    roots = get(api, "/api/v1/assets", tree="true").json()
    site_a = next(r for r in roots if r["code"] == "SITE-A")
    (eq1,) = site_a["children"]
    assert eq1["code"] == "EQ-1"
    assert eq1["band"] == "Unknown"  # its latest cycle had insufficient data
    assert eq1["models"][0]["reason"].startswith("Insufficient data")
    assert site_a["band"] == "Unknown"
    assert site_a["counts"] == {"Unknown": 1}
    assert next(r for r in roots if r["code"] == "SITE-B")["band"] is None  # no model


def test_the_tree_counts_open_alerts_up_the_hierarchy(api: dict[str, Any]) -> None:
    def site_a() -> dict[str, Any]:
        roots = get(api, "/api/v1/assets", tree="true").json()
        found: dict[str, Any] = next(r for r in roots if r["code"] == "SITE-A")
        return found

    before = site_a()["open_alerts"]
    with api["db"].session() as s:
        model_id, version_id = s.execute(
            text("SELECT model_id, id FROM model_version WHERE status = 'Deployed'")
        ).one()
        for state, severity in (
            ("Active-Unacknowledged", "Alert"),
            ("RTN-Unacknowledged", "Alert"),
            ("Out of service", "Alert"),
            ("Normal", "Alert"),
            ("Active-Unacknowledged", "Warning"),
        ):
            s.execute(
                text(
                    "INSERT INTO alert (model_id, kind, state, severity, priority, "
                    "condition_active, raised_at, version_id, trace) VALUES (:m, 'di', :st, "
                    ":sev, 'P3', true, now(), :v, '{}')"
                ),
                {"m": model_id, "v": version_id, "st": state, "sev": severity},
            )
    after = site_a()
    assert after["open_alerts"] == before + 2  # not out of service, closed or on the watch list
    assert after["children"][0]["open_alerts"] == after["open_alerts"]  # all on EQ-1
    detail = get(api, f"/api/v1/assets/{after['id']}").json()
    assert detail["health"]["open_alerts"] == after["open_alerts"]


def test_flat_assets_are_paged_with_a_cursor(api: dict[str, Any]) -> None:
    first = get(api, "/api/v1/assets", limit=2).json()
    assert len(first["items"]) == 2
    rest = get(api, "/api/v1/assets", limit=2, cursor=first["next_cursor"]).json()
    codes = [a["code"] for a in first["items"] + rest["items"]]
    assert sorted(codes) == ["EQ-1", "SITE-A", "SITE-B"]
    assert rest["next_cursor"] is None
    assert get(api, "/api/v1/assets", cursor="!!").status_code == 400


def test_a_scoped_user_sees_only_their_part(api: dict[str, Any]) -> None:
    roots = get(api, "/api/v1/assets", "bob", tree="true").json()
    assert [r["code"] for r in roots] == ["SITE-B"]
    with api["db"].session() as s:
        eq1 = find_asset(s, "EQ-1")
    assert eq1 is not None
    assert get(api, f"/api/v1/assets/{eq1.id}", "bob").status_code == 404
    assert get(api, "/api/v1/models", "bob").json() == []
    assert get(api, "/api/v1/tags", "bob").json()["items"] == []


def test_one_asset_with_its_breadcrumb(api: dict[str, Any]) -> None:
    with api["db"].session() as s:
        eq1 = find_asset(s, "EQ-1")
    assert eq1 is not None
    body = get(api, f"/api/v1/assets/{eq1.id}").json()
    assert [c["code"] for c in body["ancestors"]] == ["SITE-A"]
    assert body["health"]["code"] == "EQ-1"
    assert get(api, "/api/v1/assets/99999").status_code == 404


def test_tags_types_and_sensor_health(api: dict[str, Any]) -> None:
    tags = get(api, "/api/v1/tags", asset="EQ-1").json()["items"]
    assert len(tags) == 4
    assert get(api, "/api/v1/tags", asset="NOPE").status_code == 404
    assert get(api, "/api/v1/asset-types").status_code == 200
    health = get(api, "/api/v1/sensors/health", asset="EQ-1").json()["items"]
    assert {h["status"] for h in health} == {"Failure"}  # data stopped two days ago
    assert all(h["models"] for h in health), "each sensor names the model scoring it"


def _pages(api: dict[str, Any], path: str, user: str, **params: Any) -> list[Any]:
    found, cursor = [], None
    for _ in range(30):
        page = get(api, path, user, **params, **({"cursor": cursor} if cursor else {})).json()
        found += page["items"]
        if (cursor := page["next_cursor"]) is None:
            return found
    pytest.fail("the pages never end")


def test_sensors_and_tags_by_page_within_a_scope(api: dict[str, Any]) -> None:
    with api["db"].session() as s:
        for n in range(3):
            upsert_tag(s, ACTOR, TagSpec("gw", f"B.T{n}", "SITE-B", "bar", 0, 9, 60))
        s.execute(
            text(
                "INSERT INTO sensor_status (tag_id, status, rule, effect, since, evaluated_at) "
                "SELECT id, 'Good', 'none', 'used', now(), now() FROM tag "
                "WHERE source_name LIKE 'B.T%'"
            )
        )
    for path in ("/api/v1/tags", "/api/v1/sensors/health"):
        every = _pages(api, path, "viewer", limit=2)
        assert [t["source_name"] for t in every][-3:] == ["B.T0", "B.T1", "B.T2"]
        assert len(every) == 7
        theirs = _pages(api, path, "bob", limit=2)
        assert [t["source_name"] for t in theirs] == ["B.T0", "B.T1", "B.T2"]
        assert get(api, path, cursor="!!").status_code == 400
    sensors = "/api/v1/sensors/health"
    assert len(_pages(api, sensors, "viewer", limit=2, scope="SITE-B", status="Good")) == 3
    assert _pages(api, sensors, "viewer", limit=2, scope="SITE-B", status="Failure") == []
    assert len(_pages(api, sensors, "viewer", limit=3, scope="SITE-A", status="Failure")) == 4
    assert get(api, sensors, user="bob", scope="SITE-A").status_code == 404  # outside their part


def test_cases_by_page_keep_their_order_and_totals(api: dict[str, Any]) -> None:
    """Open first, then priority, due date and newest; the totals count what the user may see."""
    with api["db"].session() as s:
        s.execute(text('TRUNCATE "case" RESTART IDENTITY CASCADE'))
        s.execute(
            text(
                'INSERT INTO "case" (title, status, priority, asset_id, due, outcome, closed_at, '
                "priority_set, review_requested, snapshot, created_at, updated_at) "
                "SELECT 'Case 100% ' || n, (ARRAY['Open','Action required','Closed','Cancelled'])"
                "[n % 4 + 1], 'P' || (n % 3 + 1), a.id, "
                "CASE WHEN n % 5 > 0 THEN current_date + n - 12 END, "
                "CASE WHEN n % 4 = 2 THEN 'false_alert' END, "
                "CASE WHEN n % 4 > 1 THEN now() - make_interval(days => n * 3) END, "
                "false, false, '{}', now(), now() FROM generate_series(1, 24) n "
                "JOIN asset a ON a.code = CASE WHEN n % 6 = 0 THEN 'SITE-B' ELSE 'EQ-1' END"
            )
        )
    path = "/api/v1/cases"
    every = _pages(api, path, "viewer", limit=500)

    def place(c: dict[str, Any]) -> tuple[Any, ...]:
        ended = c["status"] in ("Closed", "Cancelled")
        return ended, c["priority"], c["due"] or "9999-12-31", -c["id"]

    assert len(every) == 24
    assert every == sorted(every, key=place)
    for limit in (1, 5, 24):
        assert _pages(api, path, "viewer", limit=limit) == every
    first = get(api, path, limit=5).json()
    assert (len(first["items"]), first["total"]) == (5, 24)
    assert get(api, path, cursor="!!").status_code == 400
    assert get(api, path, cursor=first["next_cursor"][:-4]).status_code == 400

    totals = get(api, f"{path}/totals").json()
    today = datetime.now(ZoneInfo("Asia/Dubai")).date().isoformat()  # the plant's date
    still = [c for c in every if c["status"] in ("Open", "Action required")]
    assert totals == {
        "total": 24,
        "open": len(still),
        "action_required": sum(c["status"] == "Action required" for c in every),
        "overdue": sum(c["due"] is not None and c["due"] < today for c in still),
        # Closed three days ago for each number in the title, whatever id the row got.
        "closed_30d": sum(
            c["status"] == "Closed" and int(c["title"].split()[-1]) * 3 < 30 for c in every
        ),
    }
    theirs = _pages(api, path, "bob", limit=2)
    assert {c["asset_code"] for c in theirs} == {"SITE-B"}
    assert len(theirs) == get(api, f"{path}/totals", "bob").json()["total"] == 4
    assert get(api, f"{path}/totals", asset="SITE-A").json()["total"] == 20
    assert get(api, f"{path}/totals", asset="NOPE").status_code == 404

    def found(words: str) -> int:
        total: int = get(api, path, q=words).json()["total"]
        return total

    assert (found("c-0007"), found("site-b"), found("100%"), found("10_%")) == (1, 4, 24, 0)


def test_models_with_runtime_and_rules(api: dict[str, Any]) -> None:
    (model,) = get(api, "/api/v1/models").json()
    assert model["runtime"]["status"] == "Insufficient data"
    assert model["in_service"]["status"] == "Deployed"
    assert model["in_service"]["status_changed_at"] is not None  # when it was deployed
    assert model["alerts_30d"] == 0  # the test's cycles are months ago
    detail = get(api, f"/api/v1/models/{model['id']}").json()
    assert len(detail["versions"][0]["sensors"]) == 4
    assert {r["kind"] for r in detail["alert_rules"]} == {"di", "sensor"}
    assert all(r["state"] for r in detail["alert_rules"])
    assert get(api, "/api/v1/models/999").status_code == 404


def test_score_trends_raw_and_downsampled(api: dict[str, Any]) -> None:
    (model,) = get(api, "/api/v1/models").json()
    path = f"/api/v1/models/{model['id']}/scores"
    start = LIVE.isoformat()
    raw = get(api, path, **{"from": start, "to": (LIVE + timedelta(hours=1)).isoformat()}).json()
    assert raw["raw"] is True
    assert len(raw["ts"]) == 3
    assert raw["min"]["di"] == raw["max"]["di"]
    long = get(
        api, path, px=10, **{"from": start, "to": (LIVE + timedelta(days=3)).isoformat()}
    ).json()
    assert long["raw"] is False
    assert long["bucket_s"] == pytest.approx(3 * 86400 / 10)
    assert len(long["ts"]) == 2  # the first hour's three cycles, and the one two days later
    assert long["min"]["di"][0] <= long["max"]["di"][0]
    assert long["min"]["di"][1] is None  # Insufficient data: no DI
    assert get(api, path, **{"from": "2026-06-01T00:00:00"}).status_code == 400  # no zone
    assert get(api, path, px=0).status_code == 400


def test_the_trends_below_an_asset_are_those_of_its_models(api: dict[str, Any]) -> None:
    (model,) = get(api, "/api/v1/models").json()
    path = "/api/v1/models/scores"
    for days, px in ((1 / 24, 100), (3, 10)):
        period = {"from": LIVE.isoformat(), "to": (LIVE + timedelta(days=days)).isoformat()}
        one = get(api, f"/api/v1/models/{model['id']}/scores", px=px, **period).json()
        (both,) = get(api, path, under="SITE-A", px=px, **period).json()
        assert (both.pop("model_id"), both.pop("alert_limit")) == (model["id"], ANY)
        assert both == one
    assert get(api, path, under="SITE-B").json() == []
    assert get(api, path, under="NOPE").status_code == 404
    assert get(api, path, "bob", under="SITE-A").status_code == 404


def test_one_version_and_status_periods(api: dict[str, Any]) -> None:
    (model,) = get(api, "/api/v1/models").json()
    base = f"/api/v1/models/{model['id']}"
    period = {"from": LIVE.isoformat(), "to": (LIVE + timedelta(days=3)).isoformat()}
    one = get(api, f"{base}/scores", version=1, px=10, **period).json()
    assert one["max"]["di"][0] is not None  # version 1 scored these cycles
    assert get(api, f"{base}/scores", version=99, **period).status_code == 404
    (stopped,) = get(api, f"{base}/status-periods", **period).json()
    assert stopped["status"] == "Insufficient data"  # the cycle two days later
    # A run covers its own cycles: one cycle, so it ends a minute after it starts.
    assert _t(stopped["end"]) - _t(stopped["start"]) == timedelta(minutes=1)
    assert get(api, f"{base}/status-periods", version=1, **period).json() == [stopped]


def test_cycles_outside_the_training_envelope_are_a_status_period(
    api: dict[str, Any],
) -> None:
    (model,) = get(api, "/api/v1/models").json()
    first = stored_scores(api["db"])[0]
    change_scores(api["db"], lambda r: replace(r, envelope_flag=r.ts == first.ts))
    period = {"from": LIVE.isoformat(), "to": (LIVE + timedelta(days=3)).isoformat()}
    periods = get(api, f"/api/v1/models/{model['id']}/status-periods", **period).json()
    assert [p["status"] for p in periods] == ["Outside training envelope", "Insufficient data"]
    assert periods[0]["reason"] == "operating state not seen in training"
    assert _t(periods[0]["end"]) - _t(periods[0]["start"]) == timedelta(minutes=1)


def test_a_period_stops_where_scoring_stopped(api: dict[str, Any]) -> None:
    """The last cycle before two days with nothing scored was outside the envelope: the
    shading covers that cycle, not the two days in which nothing was scored."""
    (model,) = get(api, "/api/v1/models").json()
    before = LIVE + timedelta(hours=1)
    change_scores(api["db"], lambda r: replace(r, envelope_flag=r.ts < before))
    period = {"from": LIVE.isoformat(), "to": (LIVE + timedelta(days=3)).isoformat()}
    periods = get(api, f"/api/v1/models/{model['id']}/status-periods", **period).json()
    envelope = [p for p in periods if p["status"] == "Outside training envelope"]
    assert len(envelope) == 1
    assert _t(envelope[0]["end"]) < LIVE + timedelta(hours=1)  # not stretched to day two


def _t(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def test_latest_cycle_per_sensor(api: dict[str, Any]) -> None:
    (model,) = get(api, "/api/v1/models").json()
    latest = get(api, f"/api/v1/models/{model['id']}/latest").json()
    assert latest["version"] == 1
    assert latest["ts"] is not None
    sensors = latest["sensors"]
    assert {s["dq_status"] for s in sensors} <= {
        "Good",
        "Failure",
        "Out of specification",
        "Maintenance required",
        "Function check",
    }
    first = sensors[0]
    assert first["unit"]
    assert first["sigma"] is not None  # from the trained artefact
    assert first["sigma"] > 0
    assert (first["warning"], first["alert"]) == (3.0, 5.0)  # no sensor rule: the defaults
    assert get(api, f"/api/v1/models/{model['id']}/latest", version=7).status_code == 404


def test_the_zone_of_a_reading_is_the_one_its_alert_is_judged_by(api: dict[str, Any]) -> None:
    """Also of a signal that does not move, and of one just above its range."""
    (model,) = get(api, "/api/v1/models").json()
    path = f"/api/v1/models/{model['id']}/latest"
    ts = _t(get(api, path).json()["ts"])
    given = {"EQ1.STEADY": 118.0, "EQ1.HIGH": 405.0, "EQ1.BROKEN": 430.0}
    with api["db"].session() as s:
        for name, value in given.items():
            upsert_tag(s, ACTOR, TagSpec("gw-1", name, "EQ-1", "count", 0.0, 400.0, 60))
            tag = find_tag(s, "gw-1", name)
            assert tag is not None
            s.execute(text("UPDATE tag SET zone_cd = 115 WHERE id = :t"), {"t": tag.id})
            times = [ts - timedelta(minutes=i) for i in range(40)]
            write_samples(s, [SampleRow(tag.id, t, value, Quality.GOOD, None) for t in times])
    zoned = {z["source_name"]: (z["actual"], z["zone"]) for z in get(api, path).json()["zoned"]}
    assert zoned == {"EQ1.STEADY": (118, "D"), "EQ1.HIGH": (405, "D"), "EQ1.BROKEN": (None, None)}


def test_sensor_output_trends(api: dict[str, Any]) -> None:
    (model,) = get(api, "/api/v1/models").json()
    path = f"/api/v1/models/{model['id']}/outputs"
    period = {"from": LIVE.isoformat(), "to": (LIVE + timedelta(hours=1)).isoformat()}
    one = get(api, path, tags="EQ1.T1", **period).json()
    assert [t["source_name"] for t in one] == ["EQ1.T1"]
    assert len(one[0]["ts"]) == 3
    assert set(one[0]["min"]) == {"actual", "predicted", "residual", "q", "z"}
    assert len(get(api, path, **period).json()) == 4
    assert get(api, path, tags="EQ1.NOPE").status_code == 400


def test_a_period_beyond_the_calendar_reads_what_there_is(api: dict[str, Any]) -> None:
    """Every route that takes a time, with the times that a program sends for "always"."""
    with api["db"].session() as s:
        pump = s.scalar(text("SELECT id FROM asset WHERE code = 'EQ-1'"))
        tag = s.scalar(text("SELECT id FROM tag WHERE source_name = 'EQ1.T1'"))
    ids = {"asset_id": pump, "tag_id": tag, "model_id": 1, "version_id": 1}
    far = ("0001-01-01T00:00:00+14:00", "1900-01-01T00:00:00Z", "9999-12-31T23:59:59-14:00")
    asked = 0
    for path, item in api["client"].app.openapi()["paths"].items():
        known = {p["name"]: p["schema"] for p in item.get("get", {}).get("parameters", [])}
        times = [n for n, schema in known.items() if "date-time" in str(schema)]
        if not times:
            continue
        more = {n: ids[n] for n in ("tag_id",) if n in known and f"{{{n}}}" not in path}
        more |= {"px": 2000} if "px" in known else {}
        more |= {"under": "EQ-1"} if "under" in known else {}
        for values in product((*far, "2026-10-01T00:00:00"), repeat=len(times)):
            params = {**more, **dict(zip(times, values, strict=True))}
            answer = get(api, path.format(**ids), "root", **params)
            assert answer.status_code in (200, 400, 404), f"{path} {params}: {answer.text}"
            asked += 1
    assert asked > 100


def test_errors_are_problem_details(api: dict[str, Any]) -> None:
    missing = get(api, "/api/v1/nowhere")
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    wrong = api["client"].delete("/api/v1/assets", headers=api["headers"]["viewer"])
    assert (wrong.status_code, wrong.json()["code"]) == (405, "method_not_allowed")
    assert api["client"].get("/readyz").json() == {"status": "ready"}


def test_contributions_at_a_chosen_time_and_unused_periods(api: dict[str, Any]) -> None:
    """Plan 6.7 (audit): FR-DIA-01 contributions for any timestamp; FR-VIS-02 overlays."""
    (model,) = get(api, "/api/v1/models").json()
    at = (LIVE + timedelta(minutes=2, seconds=30)).isoformat()
    then = get(api, f"/api/v1/models/{model['id']}/latest", at=at).json()
    assert then["ts"].startswith((LIVE + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M"))
    assert any(s["contribution"] is not None for s in then["sensors"])
    naive = get(api, f"/api/v1/models/{model['id']}/latest", at="2026-06-01T00:00:00")
    assert naive.status_code == 400

    period = {"from": LIVE.isoformat(), "to": (LIVE + timedelta(days=3)).isoformat()}
    (t1,) = get(api, f"/api/v1/models/{model['id']}/outputs", tags="EQ1.T1", **period).json()
    assert [(u["status"], u["rule"]) for u in t1["unused"]] == [("Failure", "stale")]
    assert t1["unused"][0]["start"].startswith((LIVE + timedelta(days=2)).strftime("%Y-%m-%d"))
