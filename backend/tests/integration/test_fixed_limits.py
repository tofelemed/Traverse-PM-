"""Limits beside the model in the scoring cycle: vibration zones, and what a start may not do."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp.alerting import (
    AlertChanged,
    AlertRuleSpec,
    AlertState,
    AlertView,
    RuleKind,
    Severity,
    Source,
    acknowledge,
    get_alert,
    list_alerts,
)
from pmp.api import create_app
from pmp.core import Database, Role, RoleAssignment, Settings, create_user
from pmp.dataquality import ExclusionKind, add_exclusion
from pmp.ingestion import Quality, SampleRow, write_samples
from pmp.modelling import (
    Action,
    MaintenanceKind,
    MaintenanceSpec,
    ModelCache,
    change_status,
    get_model,
    list_active_versions,
    record_maintenance,
    save_draft,
    start_training,
)
from pmp.modelling.service import run_training
from pmp.registry import OutageSpec, TagSpec, find_asset, find_tag, plan_outage, upsert_tag
from pmp.scoring import (
    Band,
    RescoreRequest,
    RuntimeStatus,
    Scheduler,
    get_runtime_statuses,
    health_tree,
    rescore_period,
)
from tests.integration.conftest import clear_samples
from tests.integration.stored import change_scores, stored_scores
from tests.integration.test_alerts import _rules, _run, _scheduler
from tests.integration.test_api_reads import PASSWORD
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    T0,
    Clock,
    _definition,
    _deploy,
    _register,
    _write,
    deployed,
)

pytestmark = pytest.mark.integration

QUIET = AlertRuleSpec(RuleKind.DI, 200, 300)  # the placeholder model's DI is about 30 %


@pytest.fixture
def db(deployed: Database) -> Database:  # noqa: F811
    _rules(deployed, QUIET)
    return deployed


def _limits(db: Database, tag: str, **values: float) -> None:
    with db.session() as s:
        for column, value in values.items():
            s.execute(
                text(f"UPDATE tag SET {column} = :value WHERE source_name = :tag"),
                {"value": value, "tag": tag},
            )


def _said(changes: list[AlertChanged]) -> list[tuple[str, Severity]]:
    return [(c.action, c.severity) for c in changes]


def _alerts(db: Database) -> list[AlertView]:
    with db.session() as s:
        return list_alerts(s)


def _level(value: float) -> Callable[[int], float]:
    return lambda i: value + 0.3 * (i % 3)  # moves a little, or it would count as frozen


def test_a_machine_that_was_always_rough_shows_it(db: Database) -> None:
    """The model finds nothing: the sensor is where it was in training (about 90 to 110)."""
    _limits(db, "EQ1.T2", zone_bc=70, zone_cd=115)
    _write(db, LIVE + timedelta(minutes=60), 12, **{"EQ1.T2": _level(118)})
    _write(db, LIVE + timedelta(minutes=72), 12, **{"EQ1.T2": _level(50)})
    scheduler = _scheduler(db, minutes=55)
    assert _said(_run(scheduler, 5)) == [("raise", Severity.WARNING)]
    (alert,) = _alerts(db)
    assert alert.limit_text == "Zone C, above 70 count"
    assert alert.trace["limit"] == {"source": "zone", "text": alert.limit_text}
    (score,) = stored_scores(db)[-1:]
    assert score.band == "Watch"
    assert score.health is not None
    assert score.health < 75

    # Zone D is the same alert, one severity up; it ends once all is below zone C again.
    assert _said(_run(scheduler, 12)) == [("escalate", Severity.ALERT)]
    (alert,) = _alerts(db)
    assert alert.limit_text == "Zone D, above 115 count"
    assert stored_scores(db)[-1].band == "Alert"
    assert _said(_run(scheduler, 12)) == [("clear", Severity.ALERT)]
    assert stored_scores(db)[-1].band == "Healthy"


def test_zones_count_while_the_model_lacks_data_and_not_while_it_stands(db: Database) -> None:
    _limits(db, "EQ1.T2", zone_bc=70)
    _rules(db, QUIET)
    with db.session() as s:  # without its required sensor the model is not scored
        t1 = get_model(s, "EQ-1", "main").latest.sensors[0].tag_id
        until = LIVE + timedelta(days=1)
        add_exclusion(s, ACTOR, t1, ExclusionKind.EXCLUDE, "calibration", until, now=LIVE)
    scheduler = _scheduler(db, minutes=10)
    assert _said(_run(scheduler, 5)) == [("raise", Severity.WARNING)]
    with db.session() as s:
        (status,) = get_runtime_statuses(s)
        (site,) = health_tree(s)
    assert (status.status, status.band) == (RuntimeStatus.INSUFFICIENT_DATA, Band.WATCH)
    assert status.health is None
    assert site.band is Band.WATCH

    with db.session() as s:
        s.execute(text("TRUNCATE alert, alert_limit_state CASCADE"))
    _write(db, LIVE + timedelta(minutes=60), 30, **{"EQ1.MOTOR": _level(0)})
    assert _run(_scheduler(db, minutes=66), 10) == []


def test_at_part_load_a_zone_counts_although_the_model_does_not(db: Database) -> None:
    _limits(db, "EQ1.T2", zone_bc=70, zone_cd=115)
    rough = {"EQ1.T2": _level(118), "EQ1.MOTOR": _level(60)}  # the model wants more than 120
    _write(db, LIVE, 20, **rough)
    assert _said(_run(_scheduler(db, minutes=5), 5)) == [("raise", Severity.ALERT)]
    with db.session() as s:
        (status,) = get_runtime_statuses(s)
    assert (status.status, status.band) == (RuntimeStatus.NOT_IN_OPERATING_MODE, Band.ALERT)


def test_two_models_of_one_equipment_share_the_alert_of_a_zone(
    clean_models: Database, tmp_path: Path
) -> None:
    """One scored every other minute, and not at part load, and one scored every minute."""
    db = clean_models
    _register(db)
    _write(db, T0, 4 * 1440 + 60)
    slow, often = replace(_definition("slow"), params={"cycle_s": 120}), _definition()
    _deploy(db, tmp_path / "1", "slow", slow)
    often = replace(often, sensors=often.sensors[:3], mode_filters=())
    _deploy(db, tmp_path / "2", "main", often)
    _rules(db, QUIET)
    _rules(db, QUIET, name="slow")
    _limits(db, "EQ1.T2", zone_cd=115)
    part_load = {"EQ1.MOTOR": lambda i: 150 + i % 3 if i < 15 else 60 + i % 3}
    _write(db, LIVE, 30, **{"EQ1.T2": _level(118), **part_load})
    assert _said(_run(_scheduler(db, minutes=5), 20)) == [("raise", Severity.ALERT)]


@pytest.mark.parametrize(
    ("value", "motor", "said"),
    [
        (118, 150, [("raise", Severity.ALERT)]),  # it does not move at all
        (405, 150, [("raise", Severity.ALERT)]),  # just above its range of 0 to 400
        (430, 150, []),  # the signal of a failed transmitter
        (118, 0, []),  # the machine stands
    ],
)
def test_a_zone_of_a_sensor_outside_the_model(
    db: Database, value: float, motor: float, said: list[tuple[str, Severity]]
) -> None:
    _write(db, LIVE, 20, **{"EQ1.MOTOR": _level(motor)})
    with db.session() as s:
        upsert_tag(s, ACTOR, TagSpec("gw-1", "EQ1.VIB", "EQ-1", "count", 0.0, 400.0, 60))
        tag = find_tag(s, "gw-1", "EQ1.VIB")
        assert tag is not None
        minutes = [LIVE + timedelta(minutes=i) for i in range(-60, 20)]
        write_samples(s, [SampleRow(tag.id, t, value, Quality.GOOD, None) for t in minutes])
    _limits(db, "EQ1.VIB", zone_cd=115)
    assert _said(_run(_scheduler(db, minutes=5), 6)) == said


def test_a_sensor_has_one_alert_whatever_holds_it(db: Database) -> None:
    """The model's warning becomes the zone's alert, and lasts until neither holds."""
    with db.session() as s:
        t1 = get_model(s, "EQ-1", "main").latest.sensors[0].tag_id
    _rules(db, QUIET, AlertRuleSpec(RuleKind.SENSOR, 3, 1000, tag_id=t1))
    _limits(db, "EQ1.T1", zone_cd=160)

    def hump(i: int) -> float:  # up to 170 and back to 105
        return max(min(108.0 + 3 * i, 170.0) - max(0, i - 40) * 3.0, 105.0) + 0.3 * (i % 3)

    _write(db, LIVE + timedelta(minutes=60), 80, **{"EQ1.T1": hump})
    scheduler = _scheduler(db, minutes=58)
    changes = _run(scheduler, 38)
    assert _said(changes) == [("raise", Severity.WARNING), ("escalate", Severity.ALERT)]
    (alert,) = _alerts(db)
    assert [c.source for c in alert.conditions] == [Source.ZONE, Source.MODEL]
    with db.session() as s:
        acknowledge(s, ACTOR, [alert.id], LIVE + timedelta(minutes=96))
    (ended,) = _run(scheduler, 42)
    assert ended.state is AlertState.NORMAL
    with db.session() as s:
        assert s.scalar(text("SELECT count(*) FROM alert_limit_state")) == 0
        assert get_alert(s, alert.id).conditions == ()  # the model's rule held it longest


def test_a_rescored_cycle_takes_the_zones_as_a_live_one(db: Database) -> None:
    """In zone C, then in zone D, also at part load, then in neither, and standing."""
    _limits(db, "EQ1.T2", zone_bc=70, zone_cd=115)

    def rough(i: int) -> float:
        return (75 if i < 14 else 118 if i < 30 else 50) + 0.3 * (i % 3)

    def motor(i: int) -> float:
        return (60 if 20 <= i < 26 else 0 if 36 <= i < 41 else 150) + i % 4

    _write(db, LIVE, 50, **{"EQ1.T2": rough, "EQ1.MOTOR": motor})
    _run(_scheduler(db, minutes=0), 45)
    live = {r.ts: (r.status, r.band, r.health) for r in stored_scores(db)}
    assert {band for _, band, _ in live.values()} >= {"Alert", "Watch", "Healthy", "Not running"}
    with db.session() as s:
        version = get_model(s, "EQ-1", "main").latest.id
        before = s.execute(text("SELECT count(*), max(updated_at) FROM alert")).one()
    change_scores(db, lambda r: replace(r, band="Unknown", health=None, outputs=()))
    start, end = LIVE + timedelta(minutes=12), LIVE + timedelta(minutes=44)
    rescore_period(db, RescoreRequest(version, start, end))  # begins within zone C
    again = {r.ts: (r.status, r.band, r.health) for r in stored_scores(db) if start <= r.ts < end}
    assert again == {ts: pytest.approx(row) for ts, row in live.items() if start <= ts < end}
    with db.session() as s:
        assert s.execute(text("SELECT count(*), max(updated_at) FROM alert")).one() == before


@pytest.mark.parametrize("repaired", [True, False])
def test_a_planned_outage_holds_the_alert_of_a_zone(db: Database, repaired: bool) -> None:
    """Gone after the outage it ended with it; still there, it is for a person to judge."""
    _limits(db, "EQ1.T2", zone_cd=115)
    after = 50.0 if repaired else 118.0
    _write(db, LIVE + timedelta(minutes=60), 20, **{"EQ1.T2": _level(118)})
    _write(db, LIVE + timedelta(minutes=80), 20, **{"EQ1.T2": _level(after)})
    with db.session() as s:
        asset = find_asset(s, "EQ-1")
        assert asset is not None
        start, end = LIVE + timedelta(minutes=68.3), LIVE + timedelta(minutes=82.7)
        plan_outage(s, ACTOR, asset.id, OutageSpec(start, end, "New bearing"), now=start)
    scheduler = _scheduler(db, minutes=59)
    assert _said(_run(scheduler, 24)) == [("raise", Severity.ALERT)]
    assert stored_scores(db)[-1].band == "Not running"
    ended = [("clear", Severity.ALERT), ("judge", Severity.ALERT)]
    assert _said(_run(scheduler, 12)) == (ended if repaired else [])


# ------------------------------------------------------------------ starts

SETTLE = 60  # minutes
STARTS = 6  # one every 12 hours of the training period, after an hour and a half of standstill


def _off(minute: int) -> bool:
    return minute % 720 < 90


def _warming(speed: float) -> Callable[[int], float]:
    """A bearing temperature: 40 at a start and 100 when warm, some 20 minutes later."""

    def at(minute: int) -> float:
        since = minute % 720 - 90
        rise = 0.0 if since < 0 else 1 - 2.718 ** (-speed * since / 20)
        return 40 + 60 * rise + 0.3 * (minute % 3)

    return at


@pytest.fixture
def starting(clean_models: Database, tmp_path: Path) -> Database:
    """EQ-1 with six starts in the training period, and one under way: LIVE + 90 minutes."""
    db = clean_models
    _register(db)
    _history(db, 1.0)
    return db


def _history(db: Database, live_speed: float) -> None:

    def motor(i: int) -> float:
        return 0.0 if _off(i) else 150 + 2.0 * (i % 4)

    with db.session() as s:
        clear_samples(s)
    _write(db, T0, 4 * 1440, **{"EQ1.MOTOR": motor, "EQ1.T2": _warming(1.0)})
    _write(db, LIVE, 400, **{"EQ1.MOTOR": motor, "EQ1.T2": _warming(live_speed)})


def _train(db: Database, artefacts: Path) -> dict[str, object]:
    definition = replace(_definition(), params={"settle_s": SETTLE * 60})
    with db.session() as s:
        save_draft(s, ACTOR, definition)
        view, _ = start_training(s, ACTOR, "EQ-1", "main", queue=False, confirmed_healthy=True)
    outcome = run_training(db, view.id, artefacts)
    assert outcome["status"] == "Validated", outcome
    _rules(db, QUIET)
    with db.session() as s:
        change_status(s, ACTOR, "EQ-1", "main", Action.DEPLOY)
    return dict(outcome)


def test_a_start_unlike_the_earlier_ones_raises_a_warning(
    starting: Database, tmp_path: Path
) -> None:
    db = starting
    assert _train(db, tmp_path)["startup"] == {"starts": STARTS, "needed": 5}
    _history(db, 3.0)  # warms up three times as fast
    began = LIVE + timedelta(minutes=90)
    scheduler = Scheduler(db, clock=Clock(began + timedelta(seconds=30)))
    changes = _run(scheduler, 20)
    assert _said(changes) == [("raise", Severity.WARNING)]
    (alert,) = _alerts(db)
    assert alert.limit_text == "Above its usual start-up range"
    with db.session() as s:
        (status,) = get_runtime_statuses(s)
    # The last stopped cycle is the one before the start; the time counts from there.
    assert status.settling_until == began + timedelta(minutes=SETTLE - 1)
    assert status.band is Band.WATCH
    _run(scheduler, SETTLE)  # settled: the model judges again, and finds nothing
    assert _alerts(db) == []
    with db.session() as s:
        (status,) = get_runtime_statuses(s)
    assert (status.status, status.settling_until) == (RuntimeStatus.RUNNING, None)


def test_a_usual_start_and_the_limits_it_crosses_stay_quiet(
    starting: Database, tmp_path: Path
) -> None:
    db = starting
    _train(db, tmp_path)
    _limits(db, "EQ1.T2", alarm_lo=50)  # every start begins below it
    _limits(db, "EQ1.T3", alarm_hi=80)  # T3 is always above it, at every start too
    began = LIVE + timedelta(minutes=90)
    assert _run(Scheduler(db, clock=Clock(began + timedelta(seconds=30))), SETTLE + 10) == []


def test_an_alarm_limit_counts_only_while_the_model_settles(
    starting: Database, tmp_path: Path
) -> None:
    db = starting
    with db.session() as s:  # two of the six starts were with a fault: no band from four
        asset = find_asset(s, "EQ-1")
        assert asset is not None
        repaired = T0 + timedelta(hours=20)
        spec = MaintenanceSpec(
            MaintenanceKind.REPAIR, repaired, repaired + timedelta(hours=1), fault_from=T0
        )
        record_maintenance(s, ACTOR, asset.id, spec, now=LIVE)
    assert _train(db, tmp_path)["startup"] == {"starts": STARTS - 2, "needed": 5}
    with db.session() as s:
        (active,) = list_active_versions(s)
        assert ModelCache().get(s, active.version_id).startup is None
    _limits(db, "EQ1.T2", alarm_hi=95)  # passed some 50 minutes after the start, and for good
    began = LIVE + timedelta(minutes=90)
    scheduler = Scheduler(db, clock=Clock(began + timedelta(minutes=30, seconds=30)))
    assert _said(_run(scheduler, 28)) == [("raise", Severity.ALERT)]
    assert _alerts(db)[0].limit_text == "Above alarm limit 95 count during start-up"
    # It is not over because the settling time is; but without it none would have been raised.
    assert _run(scheduler, 20) == []
    with db.session() as s:
        s.execute(text("TRUNCATE alert, alert_limit_state CASCADE"))
    assert _run(scheduler, 10) == []


def test_a_start_is_shown_beside_the_earlier_ones(
    starting: Database, tmp_path: Path, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = starting
    _train(db, tmp_path)
    _history(db, 3.0)
    began = LIVE + timedelta(minutes=90)
    monkeypatch.setattr("pmp.api.starts.server_now", lambda _: began + timedelta(minutes=30))
    with db.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        site = find_asset(s, "SITE-A")
        assert site is not None
        create_user(
            s,
            ACTOR,
            username="olga",
            display_name="Olga",
            password=PASSWORD,
            assignments=[RoleAssignment(Role.OPERATOR, site.id)],
        )
        sensors = {x.source_name: x.tag_id for x in get_model(s, "EQ-1", "main").latest.sensors}
        model_id = get_model(s, "EQ-1", "main").id
    settings = Settings(database_url=database_url, _env_file=None)
    with TestClient(create_app(settings=settings, database=db), base_url="https://t") as client:
        login = {"username": "olga", "password": PASSWORD}
        token = client.post("/api/v1/auth/token", json=login).json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"
        found = client.get(f"/api/v1/models/{model_id}/starts").json()
        assert found["learnt"] == STARTS
        assert len(found["starts"]) == STARTS + 3  # two in the validation period, and today's
        assert found["starts"][0]["settling"]
        assert [x["learnt"] for x in found["starts"]] == [False] * 3 + [True] * STARTS
        path = f"/api/v1/models/{model_id}/starts/curve"
        at, tag = found["starts"][0]["at"], sensors["EQ1.T2"]
        curve = client.get(path, params={"at": at, "tag_id": tag}).json()
        assert [p["after_s"] for p in curve["band"][:3]] == [0, 300, 600]
        assert len(curve["band"]) == SETTLE // 5 + 1
        assert curve["actual"][-1]["after_s"] == 30 * 60  # no further than now
        later = curve["band"][4]  # after 20 minutes
        value = next(p["value"] for p in curve["actual"] if p["after_s"] == later["after_s"])
        assert later["low"] <= later["median"] <= later["high"] < later["warn_high"] < value
        other = (began + timedelta(minutes=7)).isoformat()
        assert client.get(path, params={"at": other, "tag_id": tag}).status_code == 404
        coming = (began + timedelta(days=9)).isoformat()
        assert client.get(path, params={"at": coming, "tag_id": tag}).status_code == 400
