"""Planned outages against PostgreSQL (ISA-18.2, suppression by design): what one covers is
not judged, its alerts are held, and a model learns nothing from it."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from pmp.alerting import (
    AlertQuery,
    AlertRuleSpec,
    AlertView,
    Judgement,
    RuleKind,
    alert_history,
    list_alerts,
    search_alerts,
)
from pmp.api.ops import operational_alerts
from pmp.cases import create_case, deadlines, get_case
from pmp.core import Database, Role, RoleAssignment, create_user
from pmp.ingestion import server_now
from pmp.modelling import run_training, start_training
from pmp.prognostics import forecast_alerts
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    OutageSpec,
    RegistryError,
    TagSpec,
    cancel_outage,
    end_outage,
    extend_outage,
    find_asset,
    list_outages,
    move_asset,
    plan_outage,
    upsert_asset,
    upsert_tag,
)
from pmp.reporting import case_indicators, open_risks
from pmp.scoring import Band, Scheduler, model_healths
from tests.integration.stored import stored_scores
from tests.integration.test_alerts import _raise_alert, _rules
from tests.integration.test_api_writes import _eq1, api  # noqa: F401  (api is a fixture)
from tests.integration.test_latest_date import _forecast
from tests.integration.test_recovery import _run_jobs
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    T0,
    Clock,
    _write,
    deployed,
)

pytestmark = pytest.mark.integration
Value = Callable[[int], float]


def _at(minute: float) -> datetime:
    return LIVE + timedelta(minutes=minute)


@pytest.fixture
def plant(deployed: Database) -> Database:  # noqa: F811
    """EQ-1 in UNIT-1, with a DI that is normal near 30 % and alerts above 80 %."""
    with deployed.session() as s:
        s.execute(text("TRUNCATE job RESTART IDENTITY"))
        upsert_asset(s, ACTOR, AssetSpec("UNIT-1", "Unit 1", AssetLevel.UNIT, "SITE-A"))
        move_asset(s, ACTOR, "EQ-1", "UNIT-1")
    _rules(
        deployed,
        AlertRuleSpec(RuleKind.DI, 50, 80, persistence_n=2, persistence_m=2, clear_cycles=2),
    )
    return deployed


def _id(db: Database, code: str) -> int:
    with db.session() as s:
        asset = find_asset(s, code)
    assert asset is not None
    return asset.id


def _plan(
    db: Database, code: str, start: datetime, end: datetime, now: datetime | None = None
) -> int:
    with db.session() as s:
        spec = OutageSpec(start, end, "Overhaul of the seal")
        return plan_outage(s, ACTOR, _id(db, code), spec, now=now or start).id


def _deviate(db: Database, first: int, minutes: int) -> None:
    """Every sensor drifts away together, as in the alert tests: no single spike."""
    high: Value = lambda i: 190.0 + 0.1 * i  # noqa: E731
    _write(db, _at(first), minutes, **{"EQ1.T1": high, "EQ1.T2": high, "EQ1.T3": high})


def _tick(db: Database, *minutes: float) -> None:
    """A worker process that starts and scores the cycles of these minutes."""
    clock = Clock(LIVE)
    scheduler = Scheduler(db, clock=clock)
    for minute in minutes:
        clock.now = _at(minute) + timedelta(seconds=10)
        scheduler.tick()


def _cycles(db: Database) -> dict[int, tuple[str, str | None]]:
    return {
        round((r.ts - LIVE) / timedelta(minutes=1)): (r.band, (r.reason or "")[:20] or None)
        for r in stored_scores(db)
    }


def _alerts(db: Database) -> list[AlertView]:
    with db.session() as s:
        return list_alerts(s, open_only=False)


OUT = ("Not running", "Planned outage until")


@pytest.mark.parametrize("ticks", [range(1, 21), [*range(1, 9), *range(15, 21)]])
def test_alerts_are_held_and_one_that_is_gone_after_it_needs_no_judgement(
    plant: Database, ticks: list[int]
) -> None:
    """Also when the worker was away for the whole outage."""
    _deviate(plant, 3, 9)
    _plan(plant, "UNIT-1", _at(8.3), _at(13.7))  # between two cycles at both ends
    _tick(plant, *ticks[:8])
    (held,) = _alerts(plant)
    assert (held.condition_active, held.judgement) == (True, None)
    _tick(plant, *ticks[8:])
    if len(ticks) < 20:
        _run_jobs(plant)  # the cycles that were missed

    cycles = _cycles(plant)
    assert [m for m, c in cycles.items() if c == OUT] == [9, 10, 11, 12, 13]
    assert (cycles[8][0], cycles[17][0]) == ("Alert", "Healthy")
    (alert,) = _alerts(plant)
    assert (alert.condition_active, alert.judgement) == (False, Judgement.OUTAGE)
    with plant.session() as s:
        assert search_alerts(s, AlertQuery(open_only=False, to_judge=True))[0] == []
        said = alert_history(s, alert.id)[-1]
        weeks = case_indicators(s, LIVE, _at(21), lambda _: True).model_weeks
    assert (said.action, said.user_id) == ("judge", None)
    assert said.comment == "Stop, start or maintenance. Ended with the planned outage"
    running = [c for c in cycles.values() if c[0] in ("Alert", "Healthy")]
    assert weeks == pytest.approx(len(running) / (7 * 1440))  # the outage is no model time


def test_an_alert_still_there_after_the_outage_waits_for_a_judgement(plant: Database) -> None:
    _deviate(plant, 3, 17)  # until minute 19
    _plan(plant, "EQ-1", _at(8.3), _at(13.7))
    _tick(plant, *range(1, 16))
    (alert,) = _alerts(plant)
    assert (alert.condition_active, alert.judgement) == (True, None)
    _tick(plant, *range(16, 26))  # back to normal, long after the outage
    (alert,) = _alerts(plant)
    assert (alert.condition_active, alert.judgement) == (False, None)


def test_nothing_is_raised_during_an_outage_and_the_rules_count_afresh_after_it(
    plant: Database,
) -> None:
    _deviate(plant, 3, 30)
    _plan(plant, "EQ-1", _at(6.5), _at(13.5))  # one cycle before the alert is raised
    _tick(plant, *range(1, 15))
    assert _alerts(plant) == []
    assert _cycles(plant)[14][0] == "Alert"  # scored again, the first of two in a row
    _tick(plant, 15)
    (alert,) = _alerts(plant)
    assert alert.raised_at == _at(15)


def test_samples_that_arrive_after_the_outage_change_nothing_of_it(plant: Database) -> None:
    _plan(plant, "EQ-1", _at(4.5), _at(9.5))
    _tick(plant, *range(1, 10))
    _deviate(plant, 5, 5)  # sent late by the gateway
    _tick(plant, *range(10, 18))
    assert [m for m, c in _cycles(plant).items() if c == OUT] == [5, 6, 7, 8, 9]
    assert _alerts(plant) == []


def test_overlapping_outages_an_early_end_and_the_settling_after_it(plant: Database) -> None:
    with plant.session() as s:
        s.execute(
            text("""UPDATE model_version SET params = (params::jsonb || '{"settle_s": 300}')""")
        )
    _plan(plant, "UNIT-1", _at(4.5), _at(8.5))
    machine = _plan(plant, "EQ-1", _at(7), _at(30))
    _tick(plant, *range(1, 11))
    with plant.session() as s, pytest.raises(RegistryError, match="end it instead"):
        cancel_outage(s, ACTOR, machine, now=_at(10.5))
    with plant.session() as s:
        end_outage(s, ACTOR, machine, now=_at(10.5))
    _tick(plant, *range(11, 18))
    cycles = _cycles(plant)
    assert [m for m, c in cycles.items() if c == OUT] == [5, 6, 7, 8, 9, 10]
    settling = [m for m, c in cycles.items() if c[1] and c[1].startswith("Settling")]
    assert settling == [11, 12, 13, 14, 15]
    assert cycles[16] == ("Healthy", None)


def test_every_model_it_covers_is_not_running_from_the_moment_it_begins(plant: Database) -> None:
    _tick(plant, 1)
    _plan(plant, "UNIT-1", _at(1.5), _at(60 * 24))
    with plant.session() as s:
        assert model_healths(s, _at(1.4))[0].band is Band.HEALTHY
        (now,) = model_healths(s, _at(1.6))  # before the next cycle
        assert (now.band, now.health) == (Band.NOT_RUNNING, None)
        assert (now.why or "").startswith("Planned outage until 06 Jun ")
        s.execute(text("UPDATE model_version SET status = 'Paused'"))
        assert model_healths(s, _at(2))[0].band is Band.NOT_RUNNING


def _now_out(db: Database, code: str = "UNIT-1") -> None:
    """An outage at the present, for what reads the clock of the server."""
    now = datetime.now(UTC)
    _plan(db, code, now - timedelta(minutes=1), now + timedelta(days=3))


def test_no_forecast_and_no_date_to_act_while_it_lasts(plant: Database) -> None:
    alert_id = _raise_alert(plant)
    _forecast(plant, alert_id, 240)
    with plant.session() as s:
        case = create_case(s, ACTOR, [alert_id], now=_at(3))
        assert case.id in deadlines(s, [case])
        s.execute(text("UPDATE forecast SET created_at = now() - interval '7 hours'"))
    _now_out(plant)
    assert forecast_alerts(plant, datetime.now(UTC)) == {}
    with plant.session() as s:
        assert deadlines(s, [get_case(s, case.id)]) == {}
        assert get_case(s, case.id).status == case.status  # the case itself goes on
        (risk,) = open_risks(s, lambda _: True)
    assert (risk.urgency, risk.limit_at, risk.act_by) == (None, None, None)
    assert risk.held_until is not None
    later = datetime.now(UTC) + timedelta(days=4)
    with plant.session() as s:
        assert case.id in deadlines(s, [case], later)
    assert list(forecast_alerts(plant, later)) == [alert_id]


def test_a_source_of_covered_sensors_only_may_be_silent(plant: Database) -> None:
    with plant.session() as s:
        s.execute(text("TRUNCATE ops_state, backup_run, ingest_source"))
        s.execute(
            text(
                "INSERT INTO ingest_source (source, last_received_at, accepted_total, "
                "rejected_total) VALUES ('gw-1', now() - interval '2 hours', 1, 0)"
            )
        )

    def warned() -> bool:
        with plant.session() as s:
            return any(a.kind == "source_stale" for a in operational_alerts(s, server_now(s)))

    assert warned()
    _now_out(plant)
    assert not warned()
    with plant.session() as s:  # the same gateway serves equipment that runs
        upsert_asset(
            s, ACTOR, AssetSpec("EQ-2", "Fan", AssetLevel.EQUIPMENT, "SITE-A", Criticality.B)
        )
        upsert_tag(s, ACTOR, TagSpec("gw-1", "EQ2.T1", "EQ-2", "count", 0.0, 400.0, 60))
    assert warned()


def test_a_model_learns_nothing_from_it(
    api: Any,  # noqa: F811
    plant: Database,
    tmp_path: Path,
) -> None:
    client, h = api
    began, ended = T0 + timedelta(days=1), T0 + timedelta(days=2)
    _plan(plant, "UNIT-1", began, ended)
    preview = client.post("/api/v1/models/training-data", json=_eq1(), headers=h["eng"]).json()
    assert preview["cycles"] == 2 * 1440  # of the three days chosen
    assert preview["maintenance"] == []
    (left_out,) = preview["outages"]
    assert left_out["reason"] == "Overhaul of the seal"
    assert datetime.fromisoformat(left_out["start"]) == began

    saved = client.post("/api/v1/models", json=_eq1(), headers=h["eng"]).json()
    with plant.session() as s:
        view, _ = start_training(s, ACTOR, "EQ-1", "main", queue=False, confirmed_healthy=True)
    assert run_training(plant, view.id, tmp_path)["status"] == "Validated"
    version = client.get(f"/api/v1/models/{saved['id']}", headers=h["eng"]).json()["versions"][-1]
    assert version["metrics"]["training_cycles"] == 2 * 1440
    assert [datetime.fromisoformat(p["end"]) for p in version["outage_periods"]] == [ended]


def test_planning_through_the_api(api: Any, plant: Database) -> None:  # noqa: F811
    client, h = api
    unit, pump, site = (_id(plant, c) for c in ("UNIT-1", "EQ-1", "SITE-A"))
    with plant.session() as s:
        upsert_asset(s, ACTOR, AssetSpec("UNIT-2", "Unit 2", AssetLevel.UNIT, "SITE-A"))
    for name, code, held in (
        ("olga", "EQ-1", Role.OPERATOR),
        ("omar", "UNIT-2", Role.OPERATOR),
        ("paula", "UNIT-2", Role.MAINTENANCE),
    ):
        with plant.session() as s:
            role = RoleAssignment(held, _id(plant, code))
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name.title(),
                password="correct horse battery",
                assignments=[role],
            )
        token = client.post(
            "/api/v1/auth/token", json={"username": name, "password": "correct horse battery"}
        ).json()["access_token"]
        h[name] = {"Authorization": f"Bearer {token}"}
    with plant.session() as s:
        before = s.scalar(text("SELECT coalesce(max(id), 0) FROM audit_log"))
    now = datetime.now(UTC)

    def body(start: float, end: float, reason: str = " Seal\n overhaul ") -> dict[str, str]:
        """In hours from now."""
        return {
            "start_at": (now + timedelta(hours=start)).isoformat(),
            "end_at": (now + timedelta(hours=end)).isoformat(),
            "reason": reason,
        }

    def post(asset_id: int, sent: dict[str, str], user: str = "eng") -> Any:
        return client.post(f"/api/v1/assets/{asset_id}/outages", json=sent, headers=h[user])

    made = post(unit, body(1, 48))
    assert made.status_code == 201, made.text
    outage = made.json()
    with plant.session() as s:
        s.execute(text("UPDATE app_user SET display_name = 'Eve Ng' WHERE username = 'eng'"))
    (listed_one,) = client.get("/api/v1/outages", headers=h["eng"]).json()
    assert (outage["reason"], listed_one["planned_by"]) == ("Seal overhaul", "Eve Ng")
    one = f"/api/v1/outages/{outage['id']}"

    assert post(pump, body(2, 3), "vera").status_code == 403  # a viewer
    assert post(pump, body(2, 3), "omar").status_code == 404  # another unit
    assert post(unit, body(2, 3), "olga").status_code == 404  # one machine of it
    assert post(pump, body(2, 3), "olga").json()["planned_by"] == "Olga"
    for asset_id, sent, why in (
        (site, body(1, 2), "area, a unit or an equipment"),
        (unit, body(2, 3), "Unit 1 already has a planned outage"),
        (pump, body(2, 3), "EQ-1 already has a planned outage"),
        (pump, body(5, 5 + 24 * 91), "at most 90 days"),
        (pump, body(5, 6, " "), "Give the reason"),
        (pump, {**body(5, 6), "end_at": "2026-06-01T00:00:00"}, ""),  # no time zone
    ):
        refused = post(asset_id, sent)
        assert (refused.status_code, why in refused.text) == (400, True), refused.text

    def listed(user: str, **params: Any) -> list[tuple[str, bool]]:
        found = client.get("/api/v1/outages", params=params, headers=h[user])
        assert found.status_code == 200, found.text
        return [(o["asset_code"], o["can_change"]) for o in found.json()]

    assert listed("eng") == [("UNIT-1", True), ("EQ-1", True)]
    assert listed("vera", asset_id=unit) == [("UNIT-1", False)]
    assert listed("olga") == [("UNIT-1", False), ("EQ-1", True)]  # her machine is out too
    assert listed("omar") == []
    hidden = client.get("/api/v1/outages", params={"asset_id": pump}, headers=h["omar"])
    assert hidden.status_code == 404

    later = {"end_at": (now + timedelta(hours=72)).isoformat()}
    # The same answer whether the number belongs to another unit or to nothing.
    for path in (one, "/api/v1/outages/999999"):
        assert client.patch(path, json=later, headers=h["omar"]).status_code == 404
        assert client.post(f"{path}/end", headers=h["omar"]).status_code == 404
        assert client.delete(path, headers=h["omar"]).status_code == 404
        assert client.patch(path, json=later, headers=h["vera"]).status_code == 403  # a viewer
    assert client.patch(one, json=later, headers=h["olga"]).status_code == 403
    assert (
        client.patch(one, json=later, headers=h["eng"]).json()["end_at"][:16]
        == (later["end_at"][:16])
    )
    sooner = {"end_at": (now + timedelta(hours=50)).isoformat()}
    assert client.patch(one, json=sooner, headers=h["eng"]).status_code == 400
    assert client.post(f"{one}/end", headers=h["eng"]).status_code == 400  # not begun
    assert client.delete(one, headers=h["eng"]).status_code == 204
    assert client.delete(one, headers=h["eng"]).status_code == 404
    with plant.session() as s:
        actions = s.scalars(
            text(
                "SELECT action FROM audit_log WHERE entity = 'planned_outage' AND id > :b "
                "ORDER BY id"
            ),
            {"b": before},
        ).all()
    assert list(actions) == ["create", "create", "update", "delete"]
    assert listed("eng") == [("EQ-1", True)]

    # A maintenance planner does all of it in the own part of the plant.
    assert post(pump, body(2, 3), "paula").status_code == 404
    other = _id(plant, "UNIT-2")
    for start, until, last in ((-1, 9, "end"), (20, 30, "cancel")):
        planned = post(other, body(start, until), "paula")
        assert planned.status_code == 201, planned.text
        its = f"/api/v1/outages/{planned.json()['id']}"
        longer = {"end_at": body(0, until + 3)["end_at"]}
        assert client.patch(its, json=longer, headers=h["paula"]).status_code == 200
        if last == "end":
            assert client.post(f"{its}/end", headers=h["paula"]).status_code == 200
        else:
            assert client.delete(its, headers=h["paula"]).status_code == 204


def test_an_outage_is_extended_until_ninety_days_and_not_into_the_next(plant: Database) -> None:
    first = _plan(plant, "EQ-1", _at(0), _at(60))
    _plan(plant, "EQ-1", _at(200), _at(300), now=_at(0))
    with plant.session() as s:
        assert extend_outage(s, ACTOR, first, _at(200), now=_at(30)).end_at == _at(200)
    for end, now, why in (
        (_at(210), 30, "already has a planned outage"),
        (LIVE + timedelta(days=91), 30, "at most 90 days"),
        (_at(250), 201, "has ended"),
        (datetime.fromisoformat("9999-12-31T23:00-10:00"), 30, "outside the calendar"),
    ):
        with plant.session() as s, pytest.raises(RegistryError, match=why):
            extend_outage(s, ACTOR, first, end, now=_at(now))
    with plant.session() as s:
        assert [o.start_at for o in list_outages(s, _at(201))] == [_at(200)]
