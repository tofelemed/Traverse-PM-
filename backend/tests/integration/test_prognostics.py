"""Forecasts against PostgreSQL (plan 8.3, UC-11, FR-PRG-01, -02).

The model is the scoring tests' EQ-1 / main; its scores are replaced by a DI ramp so the
crossing time is known.
"""

from __future__ import annotations

import dataclasses
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import text

from pmp import cli
from pmp.alerting import AlertView, Condition, RuleKind, Severity, Source, get_alert
from pmp.core import Database, Role, RoleAssignment, create_user, get_settings
from pmp.modelling import get_model, load_version
from pmp.prognostics import (
    ForecastError,
    ForecastRequest,
    ForecastView,
    Reference,
    ReferenceBasis,
    Target,
    ThresholdKind,
    forecast_alerts,
    latest_for_alerts,
    latest_for_models,
    list_forecasts,
    run_forecast,
)
from pmp.prognostics import service as prognostics_service
from pmp.prognostics.automatic import request_for
from pmp.prognostics.service import REPEAT_EVERY
from pmp.scoring import latest_cycle
from pmp.scoring.store import OutputRecord, ScoreRecord
from tests.integration.stored import forget_scores, store_scores, stored_scores
from tests.integration.test_alerts import _raise_one
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration


def seed_di_ramp(db: Database, days: float = 3, start: float = 20, per_day: float = 2) -> int:
    """Replace EQ-1 / main's scores with a noisy DI ramp every 5 minutes, ending at its
    newest cycle (or LIVE): DI = start + per_day · t, t in days up to 0. Returns the model."""
    with db.session() as s:
        model = get_model(s, "EQ-1", "main")
        version_id = model.latest.id
        end = latest_cycle(s, version_id) or LIVE
    outputs = {r.ts: r.outputs for r in stored_scores(db) if r.version_id == version_id}
    forget_scores(db, model.id, version_id)
    steps = int(days * 24 * 12)
    noise = np.random.default_rng(3).normal(0, 0.3, steps + 1)
    times = [end - timedelta(minutes=5 * i) for i in range(steps + 1)]
    store_scores(
        db,
        [
            ScoreRecord(
                model.id,
                version_id,
                ts,
                "Running",
                "Healthy",
                start - per_day * (5 * i) / 1440 + float(noise[i]),
                90.0,
                1.0,
                None,
                None,
                outputs.get(ts, ()),
            )
            for i, ts in enumerate(times)
        ],
    )
    return model.id


def test_a_di_ramp_forecast_is_stored_with_the_open_di_alert(
    deployed: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(deployed)  # DI warning 10, alert 200
    model_id = seed_di_ramp(deployed)
    with deployed.session() as s:
        custom = run_forecast(
            s,
            ACTOR,
            ForecastRequest(model_id, Target.DI, None, ThresholdKind.CUSTOM, 30.0),
        )
        alert_limit = run_forecast(s, ACTOR, ForecastRequest(model_id))
    assert custom.valid
    assert custom.method == "linear"
    assert custom.direction == 1
    assert custom.median_h == pytest.approx(5 * 24, rel=0.15)  # 20 -> 30 at 2 per day
    assert custom.urgency == "High"  # its lower bound is within 7 days
    assert custom.alert_id is None  # a trial
    assert alert_limit.alert_id == alert_id  # the open DI alert
    assert custom.points >= 96
    assert len(custom.series) == custom.points
    assert alert_limit.threshold == 200
    assert alert_limit.urgency == "Low"
    with deployed.session() as s:
        assert [f.id for f in list_forecasts(s, model_id=model_id)] == [
            alert_limit.id,
            custom.id,
        ]
        assert latest_for_alerts(s, [alert_id])[alert_id].id == alert_limit.id


def test_what_a_forecast_refuses(deployed: Database) -> None:  # noqa: F811
    model_id = seed_di_ramp(deployed, days=0.5)
    with deployed.session() as s:
        tag_id = get_model(s, "EQ-1", "main").latest.sensors[0].tag_id
        with pytest.raises(ForecastError, match="24 h"):
            run_forecast(s, ACTOR, ForecastRequest(model_id, threshold_kind=ThresholdKind.WARNING))
        with pytest.raises(ForecastError, match="alarm, zone or trip limit, or a custom"):
            run_forecast(s, ACTOR, ForecastRequest(model_id, Target.ACTUAL, tag_id))
        with pytest.raises(ForecastError, match="sensor of the model"):
            run_forecast(s, ACTOR, ForecastRequest(model_id, Target.ACTUAL, 999_999))
        with pytest.raises(ForecastError, match="does not exist"):
            run_forecast(s, ACTOR, ForecastRequest(999_999))


def test_the_forecast_command(
    deployed: Database,  # noqa: F811
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed_di_ramp(deployed)
    monkeypatch.setenv("PMP_DATABASE_URL", database_url)
    monkeypatch.setenv("PMP_LOG_FORMAT", "text")
    get_settings.cache_clear()

    def run(*argv: str) -> int:
        with pytest.raises(SystemExit) as exit_info:
            cli.main(["forecast", "EQ-1", *argv])
        return int(exit_info.value.code or 0)

    try:
        assert run("--threshold", "30", "--window", "3") == 0
        out = capsys.readouterr().out
        assert "Fit: linear" in out
        assert "Reaches 30 in" in out
        assert "Urgency: High" in out
        assert run("--threshold", "lots") == 1
        assert run("--target", "actual", "--tag", "NOPE", "--threshold", "5") == 1
    finally:
        get_settings.cache_clear()


def _seed_sensor(db: Database) -> tuple[int, int, int, str]:
    """EQ-1 / main with a DI ramp and three days of its first sensor whose residual grows by
    0.288 a day under a load swing. Returns the model, version, tag and source name."""
    model_id = seed_di_ramp(db)
    with db.session() as s:
        version = get_model(s, "EQ-1", "main").latest
        sensor = version.sensors[0]
    newest_first = stored_scores(db)[::-1]  # every 5 minutes for 3 days
    records = []
    for i, score in enumerate(newest_first):
        residual = 3.0 - 0.001 * i
        actual = 100.0 + 0.5 * i  # the load swing is in actual and predicted alike
        predicted = actual - residual
        output = OutputRecord(
            sensor.tag_id, actual, predicted, residual, None, None, None, "Good", None, True
        )
        records.append(replace(score, outputs=(output,)))
    store_scores(db, records)
    return model_id, version.id, sensor.tag_id, sensor.source_name


def test_a_sensor_is_trended_at_the_reference_operating_point(
    deployed: Database,  # noqa: F811
) -> None:
    """PHI-001 §12.1: the load-corrected value is residual + x_ref, x_ref the median (or the
    P90) of the model's estimate over training."""
    model_id, version_id, tag_id, name = _seed_sensor(deployed)
    with deployed.session() as s:
        stored = load_version(s, version_id).estimate_reference[name]
        assert stored is not None
        median, p90 = stored
        assert median <= p90
        result = run_forecast(
            s,
            ACTOR,
            ForecastRequest(model_id, Target.CORRECTED, tag_id, ThresholdKind.CUSTOM, median + 10),
        )
        higher = run_forecast(
            s,
            ACTOR,
            ForecastRequest(
                model_id,
                Target.CORRECTED,
                tag_id,
                ThresholdKind.CUSTOM,
                p90 + 10,
                reference=Reference.P90,
            ),
        )
    assert result.target == "corrected"
    assert result.reference_basis is ReferenceBasis.ESTIMATE_MEDIAN
    assert result.reference_value == pytest.approx(median)
    assert result.series[-1][1] == pytest.approx(median + 3.0, abs=0.05)
    assert result.direction == 1
    assert higher.reference_basis is ReferenceBasis.ESTIMATE_P90
    assert higher.series[-1][1] == pytest.approx(p90 + 3.0, abs=0.05)


def test_a_version_without_the_stored_estimate_falls_back_to_the_sensor_median(
    deployed: Database,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_id, version_id, tag_id, name = _seed_sensor(deployed)
    with deployed.session() as s:
        loaded = load_version(s, version_id)
        old = dataclasses.replace(loaded, estimate_reference={})
        monkeypatch.setattr(prognostics_service, "load_version", lambda *_: old)
        result = run_forecast(
            s,
            ACTOR,
            ForecastRequest(model_id, Target.CORRECTED, tag_id, ThresholdKind.CUSTOM, 300.0),
        )
        with pytest.raises(ForecastError, match="P90"):
            run_forecast(
                s,
                ACTOR,
                ForecastRequest(
                    model_id,
                    Target.CORRECTED,
                    tag_id,
                    ThresholdKind.CUSTOM,
                    300.0,
                    reference=Reference.P90,
                ),
            )
    assert result.reference_basis is ReferenceBasis.SENSOR_MEDIAN
    assert result.reference_value == pytest.approx(loaded.medians[name])


def test_a_sensor_forecast_takes_the_tag_alarm_limit(deployed: Database) -> None:  # noqa: F811
    """PHI-001 §12.2: alarm high for an upper limit, alarm low for a lower one."""
    model_id, _, tag_id, _ = _seed_sensor(deployed)
    with deployed.session() as s:
        with pytest.raises(ForecastError, match="no alarm limit"):
            run_forecast(
                s, ACTOR, ForecastRequest(model_id, Target.ACTUAL, tag_id, ThresholdKind.ALARM)
            )
        s.execute(text("UPDATE tag SET alarm_hi = 1000 WHERE id = :t"), {"t": tag_id})
        result = run_forecast(
            s, ACTOR, ForecastRequest(model_id, Target.ACTUAL, tag_id, ThresholdKind.ALARM)
        )
        assert (result.threshold_kind, result.threshold, result.direction) == (
            ThresholdKind.ALARM,
            1000.0,
            1,
        )
        with pytest.raises(ForecastError, match="no alarm low"):
            run_forecast(
                s,
                ACTOR,
                ForecastRequest(model_id, Target.ACTUAL, tag_id, ThresholdKind.ALARM, direction=-1),
            )
        s.execute(text("UPDATE tag SET alarm_lo = 0 WHERE id = :t"), {"t": tag_id})
        with pytest.raises(ForecastError, match="both alarm limits"):
            run_forecast(
                s, ACTOR, ForecastRequest(model_id, Target.ACTUAL, tag_id, ThresholdKind.ALARM)
            )
        with pytest.raises(ForecastError, match="sensor's units"):
            run_forecast(
                s,
                ACTOR,
                ForecastRequest(
                    model_id, Target.RESIDUAL, tag_id, ThresholdKind.ALARM, direction=1
                ),
            )


def test_once_past_the_alarm_the_trip_limit_is_what_counts(
    deployed: Database,  # noqa: F811
) -> None:
    """ISO 13381-1: the prognosis ends at the failure criterion. It read "limit passed"."""
    alert_id = _raise_one(deployed)
    model_id, _, tag_id, _ = _seed_sensor(deployed)
    with deployed.session() as s:
        now = run_forecast(
            s, ACTOR, ForecastRequest(model_id, Target.CORRECTED, tag_id, ThresholdKind.CUSTOM, 400)
        ).series[-1][1]

    def ask(alarm: float, trip: float | None, *, kind: ThresholdKind, then: bool) -> ForecastView:
        with deployed.session() as s:
            s.execute(
                text("UPDATE tag SET alarm_hi = :a, trip_hi = :h WHERE id = :t"),
                {"a": alarm, "h": trip, "t": tag_id},
            )
            request = ForecastRequest(
                model_id,
                Target.CORRECTED,
                tag_id,
                kind,
                direction=1,
                alert_id=alert_id,
                then_trip=then,
            )
            return run_forecast(s, ACTOR, request)

    alarm = ThresholdKind.ALARM
    ahead = ask(now + 1, now + 2, kind=alarm, then=True)
    assert ahead.threshold_kind is alarm
    past = ask(now - 1, now + 2, kind=alarm, then=True)
    assert past.threshold_kind is ThresholdKind.TRIP
    assert past.threshold == now + 2
    assert past.median_h is not None
    assert past.median_h > (ahead.median_h or 0) > 0
    # asked for by name, each limit is the one forecast
    assert ask(now - 1, now + 2, kind=alarm, then=False).median_h == 0
    trial = ask(now + 1, now + 2, kind=ThresholdKind.TRIP, then=False)
    assert (trial.threshold, trial.alert_id) == (now + 2, None)  # the alarm is still ahead
    own = ask(now - 1, now + 3, kind=ThresholdKind.TRIP, then=False)
    assert (own.threshold, own.alert_id) == (now + 3, alert_id)
    # no trip limit: the alarm stays, passed
    assert ask(now - 1, None, kind=alarm, then=True).median_h == 0
    with pytest.raises(ForecastError, match="no trip high limit"):
        ask(now - 1, None, kind=ThresholdKind.TRIP, then=False)


def test_zone_d_is_the_limit_ahead_of_a_tag_without_an_alarm_limit(
    deployed: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(deployed)
    _, _, tag_id, _ = _seed_sensor(deployed)
    zoned = (Condition(Source.ZONE, "Warning", "Zone C, above 50 count"),)
    with deployed.session() as s:
        alert = replace(
            get_alert(s, alert_id), kind=RuleKind.SENSOR, tag_id=tag_id, conditions=zoned
        )
        for limit, column, kind in (
            (95, "trip_hi", "trip"),
            (92, "zone_cd", "zone"),
            (90, "alarm_hi", "alarm"),
        ):
            s.execute(text(f"UPDATE tag SET {column} = {limit} WHERE id = :t"), {"t": tag_id})
            s.expire_all()
            request = request_for(s, alert)
            assert request is not None
            assert (request.threshold_kind, request.direction) == (kind, 1)
            assert run_forecast(s, ACTOR, replace(request, then_trip=False)).threshold == limit


def test_an_upper_limit_already_exceeded_is_immediate(deployed: Database) -> None:  # noqa: F811
    model_id = seed_di_ramp(deployed)  # rising, ending at DI 20
    with deployed.session() as s:
        upper = run_forecast(
            s,
            ACTOR,
            ForecastRequest(model_id, Target.DI, None, ThresholdKind.CUSTOM, 15.0, direction=1),
        )
    assert upper.direction == 1
    assert upper.urgency == "Immediate"
    assert upper.median_h == 0


def test_a_forecast_on_a_sensor_is_stored_with_the_model_s_di_alert(
    deployed: Database,  # noqa: F811
) -> None:
    """PHI-001 §12.3: an alert's forecast may be on its DI or any of its model's sensors."""
    alert_id = _raise_one(deployed)  # a DI alert
    model_id, _, tag_id, _ = _seed_sensor(deployed)
    with deployed.session() as s:
        s.execute(text("UPDATE tag SET alarm_hi = 1000 WHERE id = :t"), {"t": tag_id})
        stored = run_forecast(
            s,
            ACTOR,
            ForecastRequest(
                model_id, Target.ACTUAL, tag_id, ThresholdKind.ALARM, direction=1, alert_id=alert_id
            ),
        )
    assert stored.alert_id == alert_id


def test_a_limit_of_one_s_own_is_a_trial_and_answers_for_no_alert(
    deployed: Database,  # noqa: F811
) -> None:
    """An own limit of 99,999 on a range to 1,000 became "not reached within 30 d" for all."""
    alert_id = _raise_one(deployed)
    model_id, _, tag_id, name = _seed_sensor(deployed)  # 0 to 400 count
    with deployed.session() as s:
        answer = run_forecast(s, ACTOR, ForecastRequest(model_id, alert_id=alert_id))
        for own in (
            ForecastRequest(model_id, Target.DI, None, ThresholdKind.CUSTOM, 5000),
            ForecastRequest(model_id, Target.CORRECTED, tag_id, ThresholdKind.CUSTOM, 380),
            ForecastRequest(model_id, Target.RESIDUAL, tag_id, ThresholdKind.CUSTOM, 90),
        ):
            assert run_forecast(s, ACTOR, replace(own, alert_id=alert_id)).alert_id is None
        for target, limit in (
            (Target.ACTUAL, 99_999),
            (Target.CORRECTED, -1),
            (Target.RESIDUAL, 401),
        ):
            with pytest.raises(ForecastError, match=f"the range of {name}"):
                run_forecast(
                    s,
                    ACTOR,
                    ForecastRequest(model_id, target, tag_id, ThresholdKind.CUSTOM, limit),
                )
        # A trial that an earlier release stored with the alert.
        s.execute(text("UPDATE forecast SET alert_id = :a WHERE threshold = 5000"), {"a": alert_id})
        assert latest_for_alerts(s, [alert_id])[alert_id].id == answer.id
        assert latest_for_models(s, [model_id])[model_id].id == answer.id


def test_a_forecast_asked_again_before_a_new_cycle_is_the_stored_one(
    deployed: Database,  # noqa: F811
) -> None:
    """PHI-001 §12.3: re-run every cycle it is viewed, stored once per cycle."""
    model_id = seed_di_ramp(deployed)
    request = ForecastRequest(model_id, threshold_kind=ThresholdKind.ALERT)
    with deployed.session() as s:
        first = run_forecast(s, ACTOR, request)
        again = run_forecast(s, ACTOR, request)
        other = run_forecast(s, ACTOR, ForecastRequest(model_id, window_days=3.0))
    assert again.id == first.id
    assert other.id != first.id


def test_an_open_alert_is_forecast_by_itself_and_again_with_the_same_settings(
    deployed: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(deployed)  # a DI warning: its alert limit is still ahead
    now = datetime.now(UTC)
    assert forecast_alerts(deployed, now) == {alert_id: False}  # too little data yet
    assert forecast_alerts(deployed, now, tried={alert_id: now}) == {}  # and not every minute
    seed_di_ramp(deployed)
    assert forecast_alerts(deployed, now) == {alert_id: True}
    with deployed.session() as s:
        first = latest_for_alerts(s, [alert_id])[alert_id]
    assert (first.target, first.threshold, first.created_by) == (Target.DI, 200, None)
    assert forecast_alerts(deployed, now + timedelta(hours=1)) == {}

    later = now + REPEAT_EVERY + timedelta(minutes=1)
    assert forecast_alerts(deployed, later) == {alert_id: True}


def test_every_repeat_keeps_the_settings_a_person_chose(
    deployed: Database,  # noqa: F811
) -> None:
    """The first repeat was the system's own, so the second went back to the usual limit."""
    alert_id = _raise_one(deployed)
    model_id = seed_di_ramp(deployed)
    with deployed.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        role = [RoleAssignment(Role.ANALYST)]
        person = create_user(
            s, ACTOR, username="ana", display_name="A", password="correct horse", assignments=role
        )
        actor = dataclasses.replace(ACTOR, user_id=person.id)
        run_forecast(s, actor, ForecastRequest(model_id, window_days=3, alert_id=alert_id))
    for _ in range(2):
        with deployed.session() as s:  # six hours pass, and with them the cycle forecast from
            s.execute(text("UPDATE forecast SET at = at - interval '7 h', created_at = '2020-1-1'"))
        assert forecast_alerts(deployed, datetime.now(UTC)) == {alert_id: True}
        with deployed.session() as s:
            last = latest_for_alerts(s, [alert_id])[alert_id]
        assert (last.window_days, last.created_by) == (3, person.id)


def test_after_an_escalation_the_passed_limit_is_neither_shown_nor_repeated(
    deployed: Database,  # noqa: F811
) -> None:
    """It read "Immediate, limit passed" for as long as the alert was open."""
    alert_id = _raise_one(deployed)
    seed_di_ramp(deployed)
    now = datetime.now(UTC)
    assert forecast_alerts(deployed, now) == {alert_id: True}
    with deployed.session() as s:
        assert alert_id in latest_for_alerts(s, [alert_id])
        s.execute(text("UPDATE alert SET severity = 'Alert' WHERE id = :id"), {"id": alert_id})
    with deployed.session() as s:
        assert latest_for_alerts(s, [alert_id]) == {}
    # no sensor nears a plant alarm here, so there is nothing to forecast
    assert forecast_alerts(deployed, now + REPEAT_EVERY * 2) == {alert_id: False}


def test_an_alert_past_its_limit_is_forecast_on_the_sensor_nearing_an_alarm(
    deployed: Database,  # noqa: F811
) -> None:
    alert_id = _raise_one(deployed)
    _, _, tag_id, name = _seed_sensor(deployed)

    def of(z: float) -> AlertView:
        trace = {
            "inputs": {name: {"tag_id": tag_id}},
            "contributions": [{"tag": name, "share": 0.9, "z": z}],
        }
        return replace(get_alert(s, alert_id), severity=Severity.ALERT, trace=trace)

    with deployed.session() as s:
        s.execute(
            text("UPDATE tag SET alarm_hi = 90, alarm_lo = NULL WHERE id = :t"), {"t": tag_id}
        )
    with deployed.session() as s:
        up = request_for(s, of(4.0))
        assert up is not None
        assert (up.target, up.tag_id, up.threshold_kind, up.direction, up.alert_id) == (
            Target.CORRECTED,
            tag_id,
            ThresholdKind.ALARM,
            1,
            alert_id,
        )
        assert request_for(s, of(-4.0)) is None  # it falls, and there is no low alarm limit
        s.execute(text("UPDATE tag SET trip_lo = 5 WHERE id = :t"), {"t": tag_id})
    with deployed.session() as s:
        down = request_for(s, of(-4.0))
        assert down is not None
        assert (down.threshold_kind, down.direction) == (ThresholdKind.TRIP, -1)


def test_the_forecast_rests_while_the_machine_stands(deployed: Database) -> None:  # noqa: F811
    """It ran on over the standstill: "limit reached" for a stopped machine, far below it."""
    alert_id = _raise_one(deployed)  # DI warning 10, alert 200
    model_id = seed_di_ramp(deployed, start=190)
    now = datetime.now(UTC)
    assert forecast_alerts(deployed, now) == {alert_id: True}
    with deployed.session() as s:
        running = latest_for_alerts(s, [alert_id])[alert_id]
        version_id = running.version_id
    assert running.median_h == pytest.approx(5 * 24, rel=0.15)  # 190 -> 200 at 2 per day

    def stand(band: str, since: datetime, settling_until: datetime | None = None) -> None:
        with deployed.session() as s:
            s.execute(
                text("UPDATE runtime_status SET band = :b, since = :s, settling_until = :u"),
                {"b": band, "s": since, "u": settling_until},
            )

    stopped = running.at + timedelta(minutes=5)
    days = [stopped + timedelta(minutes=5 * i) for i in range(4 * 288)]
    still = (model_id, version_id)
    store_scores(
        deployed,
        [
            ScoreRecord(
                *still, ts, "Not in operating mode", "Not running", None, None, 1.0, None, None, ()
            )
            for ts in days
        ],
    )
    stand("Not running", stopped)
    assert forecast_alerts(deployed, now + REPEAT_EVERY * 2) == {}
    with deployed.session() as s:
        assert latest_for_alerts(s, [alert_id]) == {}
        assert latest_for_models(s, [model_id]) == {}
        asked = run_forecast(s, ACTOR, ForecastRequest(model_id))  # by a person, all the same
    assert (asked.at, asked.median_h) == (running.at, running.median_h)

    started = days[-1] + timedelta(minutes=5)
    stand("Unknown", started, started + timedelta(hours=2))  # it settles
    assert forecast_alerts(deployed, now + REPEAT_EVERY * 2) == {}
    stand("Alert", started)
    with deployed.session() as s:
        assert latest_for_alerts(s, [alert_id]) == {}  # of before the stand
    store_scores(
        deployed,
        [
            ScoreRecord(
                *still, started + timedelta(minutes=5 * i), "Running", "Alert", 190, 9, 1, None,
                None, (),
            )
            for i in range(12)
        ],
    )  # fmt: skip
    assert forecast_alerts(deployed, now) == {alert_id: True}  # due at once
    with deployed.session() as s:
        assert latest_for_alerts(s, [alert_id])[alert_id].at > started
