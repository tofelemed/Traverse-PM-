"""Calculated values against PostgreSQL and IoTDB: live, the past, late samples, and what may
be changed (FR-MOD-11)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from pmp.alerting import AlertRuleSpec, RuleKind, set_alert_rules
from pmp.calculated import (
    CALCULATE_JOB,
    CalculatedSpec,
    CalculationError,
    calculate_due,
    change_calculated,
    create_calculated,
    get_calculated,
    make_past_handler,
    preview,
    remove_calculated,
)
from pmp.calculated.models import CalculatedInput, CalculatedTodo, CalculatedValue
from pmp.calculated.series import Calculation, Outcome, Times, over
from pmp.calculated.worker import calculate_past, queue_past
from pmp.core import (
    AccessDeniedError,
    Actor,
    Database,
    Job,
    JobRegistry,
    JobStatus,
    Principal,
    Role,
    RoleAssignment,
    Worker,
)
from pmp.dataquality import (
    ExclusionKind,
    Rule,
    add_exclusion,
    get_sensor_statuses,
    read_sensors,
    read_sensors_over,
)
from pmp.ingestion import (
    BackfillError,
    BackfillOptions,
    BatchIn,
    Layout,
    OverlapMode,
    Quality,
    RejectReason,
    SampleIn,
    SampleRow,
    ingest_batch,
    read_samples,
    replace_samples,
    run_backfill,
    tags_with_history,
    write_samples,
)
from pmp.modelling import (
    Action,
    ModelDefinition,
    Period,
    SensorChoice,
    change_status,
    list_reviews,
    run_training,
    save_draft,
    start_training,
)
from pmp.registry import (
    CALCULATED_SOURCE,
    AssetLevel,
    AssetSpec,
    Criticality,
    RegistryError,
    TagSpec,
    find_tag,
    get_tags,
    list_sources,
    register_source,
    remove_tag,
    upsert_asset,
    upsert_tag,
)
from pmp.scoring import Scheduler, cycle_outputs
from tests.integration.conftest import clear_scores

pytestmark = pytest.mark.integration
ACTOR = Actor.system()
NOW = datetime(2026, 11, 2, 12, 0, 10, tzinfo=UTC)
T0 = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)  # the newest time due at NOW
MINUTE = timedelta(minutes=1)
FLOW, SUCTION, DISCHARGE, POWER = "P1.FLOW", "P1.PS", "P1.PD", "P1.POWER"
TAGS = {FLOW: ("m³/h", 300), SUCTION: ("barg", 10), DISCHARGE: ("barg", 20), POWER: ("kW", 200)}
# 0.05 m³/s over 6 bar is 30 kW; of 50 kW at the shaft that is 60 %.
STEADY = {FLOW: 180.0, SUCTION: 2.0, DISCHARGE: 8.0, POWER: 50.0}
CONSTANTS = {"motor_efficiency": 100.0, "running_above": 20.0}


@pytest.fixture
def pump(equipment_library: Database) -> Database:
    """A pump with its tags, and nothing stored."""
    db = equipment_library
    with db.session() as s:
        s.execute(text("TRUNCATE job RESTART IDENTITY"))
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        for code in ("P-1", "P-2"):
            kind = "centrifugal_pump"
            upsert_asset(
                s, ACTOR, AssetSpec(code, code, AssetLevel.EQUIPMENT, "SITE", Criticality.A, kind)
            )
        for name, (unit, high) in TAGS.items():
            upsert_tag(s, ACTOR, TagSpec("gw", name, "P-1", unit, 0, high, 60))
    return db


def _ids(db: Database) -> dict[str, int]:
    with db.session() as s:
        return {n: t.id for n in TAGS if (t := find_tag(s, "gw", n)) is not None}


def _write(
    db: Database,
    start: datetime,
    minutes: int,
    values: Mapping[str, float] = STEADY,
    quality: Quality = Quality.GOOD,
    noise: float = 0.004,
) -> None:
    """A sample of each tag a minute, two seconds before the minute is over."""
    rng = np.random.default_rng(1)
    ids = _ids(db)
    with db.session() as s:
        write_samples(
            s,
            [
                SampleRow(
                    ids[name],
                    start + i * MINUTE - timedelta(seconds=2),
                    value * (1 + noise * float(rng.standard_normal())),
                    quality,
                    None,
                )
                for name, value in values.items()
                for i in range(minutes)
            ],
        )


def _spec(db: Database, **changes: object) -> CalculatedSpec:
    ids = _ids(db)
    spec = {
        "asset_code": "P-1",
        "formula": "pump_efficiency",
        "inputs": {
            "flow": ids[FLOW],
            "suction_pressure": ids[SUCTION],
            "discharge_pressure": ids[DISCHARGE],
            "power": ids[POWER],
        },
        "constants": CONSTANTS,
        "name": "P1.EFF",
        "range_lo": 0.0,
        "range_hi": 100.0,
        **changes,
    }
    return CalculatedSpec(**spec)  # type: ignore[arg-type]


def _add(db: Database, now: datetime = NOW, **changes: object) -> int:
    with db.session() as s:
        return create_calculated(s, ACTOR, _spec(db, **changes), now=now).tag.id


def _work(db: Database) -> None:
    """Run the jobs that are due, as the worker does."""
    registry = JobRegistry()
    registry.register(CALCULATE_JOB, make_past_handler(db))
    worker = Worker(db, registry, name="test")
    with db.session() as s:
        s.execute(text("UPDATE job SET run_after = now()"))  # without the wait for late samples
    while worker.run_once():
        pass


def _stored(
    db: Database, tag_id: int, start: datetime = T0 - timedelta(days=40)
) -> dict[datetime, tuple[float, Quality]]:
    with db.session() as s:
        rows = read_samples(s, tag_id, start, NOW + timedelta(days=4000))
    return {ts: (value, quality) for ts, value, quality in rows}


# ---------------------------------------------------------------- live


def test_live_values_follow_the_inputs_and_carry_their_worst_quality(pump: Database) -> None:
    tag = _add(pump, NOW - 5 * MINUTE)
    _write(pump, T0 - 4 * MINUTE, 4)  # good up to one minute ago
    _write(pump, T0, 1, {FLOW: 180.0, SUCTION: 2.0, POWER: 50.0})
    _write(pump, T0, 1, {DISCHARGE: 8.0}, Quality.UNCERTAIN)
    assert calculate_due(pump, NOW, 3) == 5
    found = _stored(pump, tag)
    assert list(found) == [T0 - i * MINUTE for i in range(4, -1, -1)]
    assert all(value == pytest.approx(60, abs=2) for value, _ in found.values())
    assert found[T0 - MINUTE][1] is Quality.GOOD
    assert found[T0][1] is Quality.UNCERTAIN
    assert calculate_due(pump, NOW, 3) == 0  # once per time


def test_no_value_is_invented(pump: Database) -> None:
    """Stopped, divided by zero, stale: no value. Bad or set aside: a value nobody uses."""
    tag = _add(pump, NOW - 20 * MINUTE)
    _write(pump, T0 - 9 * MINUTE, 1)
    _write(pump, T0 - 8 * MINUTE, 1, {**STEADY, FLOW: 0.0})  # stopped
    _write(pump, T0 - 7 * MINUTE, 1, {**STEADY, POWER: 0.0})
    _write(pump, T0 - 6 * MINUTE, 1, {**STEADY, POWER: 1000.0})  # above its range
    _write(pump, T0 - 5 * MINUTE, 1, quality=Quality.BAD)
    _write(pump, T0 - 4 * MINUTE, 1)  # and then nothing: stale after three intervals
    calculate_due(pump, NOW, 3)
    found = {int((T0 - ts) / MINUTE): quality for ts, (_, quality) in _stored(pump, tag).items()}
    assert 8 not in found
    assert 7 not in found
    assert found == {
        9: Quality.GOOD,
        6: Quality.BAD,
        5: Quality.BAD,
        4: Quality.GOOD,
        3: Quality.GOOD,
        2: Quality.GOOD,
    }


def test_a_sensor_set_aside_by_hand_makes_the_result_bad(pump: Database) -> None:
    tag = _add(pump, NOW - MINUTE)
    with pump.session() as s:
        now = datetime.now(UTC)
        add_exclusion(
            s,
            ACTOR,
            _ids(pump)[FLOW],
            ExclusionKind.EXCLUDE,
            reason="calibration",
            until=now + timedelta(days=1),
            now=now,
        )
        s.execute(text("UPDATE sensor_exclusion SET starts_at = :t"), {"t": NOW - 5 * MINUTE})
    _write(pump, T0, 1)
    calculate_due(pump, NOW, 3)
    assert _stored(pump, tag)[T0][1] is Quality.BAD


def test_a_stopped_machine_is_no_failed_sensor(pump: Database) -> None:
    tag = _add(pump)
    flow = _ids(pump)[FLOW]
    with pump.session() as s:
        readings = read_sensors(s, NOW, [tag, flow])
        listed = {v.tag_id: v.rule for v in get_sensor_statuses(s, [tag, flow])}
    assert readings[tag].state.rule is Rule.STALE
    assert listed == {flow: Rule.STALE}  # of an instrument it is one


def test_a_value_made_from_a_calculated_one_follows_in_the_same_tick(pump: Database) -> None:
    efficiency = _add(pump, NOW - MINUTE)
    deviation = _add(
        pump,
        NOW - MINUTE,
        formula="pump_efficiency_deviation",
        name="P1.DEV",
        inputs={"efficiency": efficiency, "flow": _ids(pump)[FLOW]},
        constants={"curve": [[0, 0], [360, 130]], "running_above": 20.0},
    )
    _write(pump, T0, 1, noise=0)
    assert calculate_due(pump, NOW, 3) == 2
    assert _stored(pump, deviation)[T0][0] == pytest.approx(-5)


def test_after_an_outage_the_gap_is_made_up_by_a_job(pump: Database) -> None:
    tag = _add(pump, NOW - 3 * timedelta(hours=1))
    _write(pump, T0 - timedelta(hours=3), 181)
    calculate_due(pump, NOW, 3)
    recent = _stored(pump, tag)
    assert min(recent) == T0 - 9 * MINUTE  # the last ten minutes at once
    _work(pump)
    found = _stored(pump, tag)
    assert len(found) == 181
    assert {ts: found[ts] for ts in recent} == recent


def test_a_worker_whose_clock_was_ahead_goes_on(pump: Database) -> None:
    tag = _add(pump, NOW + timedelta(hours=5))
    _write(pump, T0, 1)
    calculate_due(pump, NOW, 3)
    assert T0 in _stored(pump, tag)


# ---------------------------------------------------------------- the past


def test_the_past_is_calculated_when_a_value_is_added(pump: Database) -> None:
    _write(pump, T0 - timedelta(days=10), 10 * 1440 + 1)
    tag = _add(pump)
    with pump.session() as s:
        view = get_calculated(s, tag)
        assert view.past is not None
        assert view.past.status is JobStatus.QUEUED
        assert view.history_from == T0 - timedelta(days=10, seconds=2)
    _work(pump)
    found = _stored(pump, tag)
    assert len(found) == 10 * 1440 + 1
    assert {q for _, q in found.values()} == {Quality.GOOD}
    assert np.mean([v for v, _ in found.values()]) == pytest.approx(60, abs=0.1)
    with pump.session() as s:
        assert get_calculated(s, tag).past is None


def test_an_interrupted_past_goes_on_with_what_is_left(
    pump: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(pump, T0 - timedelta(days=10), 10 * 1440 + 1)
    tag = _add(pump)
    parts: list[datetime] = []

    def once(*args: object) -> None:
        if parts:
            raise ConnectionError("the worker stops here")
        parts.append(args[2])  # type: ignore[arg-type]
        replace_samples(*args)  # type: ignore[arg-type]

    monkeypatch.setattr("pmp.calculated.worker.replace_samples", once)
    with pytest.raises(ConnectionError):
        calculate_past(pump, tag)
    assert min(_stored(pump, tag)) == parts[0]  # the newest part is there already
    monkeypatch.undo()
    written, _ = calculate_past(pump, tag)
    assert written == 10 * 1440 + 1 - len(_stored(pump, tag, parts[0]))
    assert len(_stored(pump, tag)) == 10 * 1440 + 1


def test_new_constants_calculate_everything_again(pump: Database) -> None:
    _write(pump, T0 - timedelta(hours=2), 121)
    tag = _add(pump)
    _work(pump)
    with pump.session() as s:
        inputs = {k: t.id for k, t in get_calculated(s, tag).inputs.items()}
        unchanged = change_calculated(s, ACTOR, tag, inputs, CONSTANTS, now=NOW)
        assert unchanged.past is None
        constants = {"motor_efficiency": 80.0, "running_above": 20.0}
        change_calculated(s, ACTOR, tag, inputs, constants, now=NOW)
    _work(pump)
    found = _stored(pump, tag)
    assert len(found) == 121
    assert all(value == pytest.approx(75, abs=3) for value, _ in found.values())


def test_times_that_no_longer_have_a_value_lose_it(pump: Database) -> None:
    _write(pump, T0 - timedelta(hours=2), 121)
    tag = _add(pump)
    _work(pump)
    with pump.session() as s:
        inputs = {k: t.id for k, t in get_calculated(s, tag).inputs.items()}
        constants = {**CONSTANTS, "running_above": 190.0}  # now it counts as stopped
        change_calculated(s, ACTOR, tag, inputs, constants, now=NOW)
    _work(pump)
    assert _stored(pump, tag) == {}


def test_what_was_calculated_before_a_change_is_not_stored(
    pump: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The set-up changes while the live calculation is under way."""
    tag = _add(pump, NOW - MINUTE)
    _write(pump, T0, 1)

    def change(*args: object, **kwargs: object) -> object:
        monkeypatch.undo()
        with pump.session() as s:
            inputs = {k: t.id for k, t in get_calculated(s, tag).inputs.items()}
            constants = {"motor_efficiency": 80.0, "running_above": 20.0}
            change_calculated(s, ACTOR, tag, inputs, constants, now=NOW - MINUTE)
        return read_sensors_over(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("pmp.calculated.worker.read_sensors_over", change)
    assert calculate_due(pump, NOW, 3) == 0
    assert calculate_due(pump, NOW, 3) == 1
    assert _stored(pump, tag)[T0][0] == pytest.approx(75, abs=3)


# ---------------------------------------------------------------- late samples


def test_late_and_out_of_order_samples_are_taken_in(pump: Database) -> None:
    tag = _add(pump, NOW - 5 * MINUTE)
    _write(pump, T0 - 4 * MINUTE, 5, {k: v for k, v in STEADY.items() if k != POWER})
    calculate_due(pump, NOW, 3)
    assert _stored(pump, tag) == {}  # the power has not come yet
    for i in (0, 2, 1, 4, 3):  # and comes late, in any order
        _write(pump, T0 - i * MINUTE, 1, {POWER: 50.0})
    calculate_due(pump, NOW + MINUTE, 3)
    _work(pump)
    assert set(_stored(pump, tag)) >= {T0 - i * MINUTE for i in range(5)}
    with pump.session() as s:
        left = s.scalars(select(CalculatedTodo.from_ts)).all()
    assert all(ts > T0 for ts in left)  # nothing behind waits any longer


def test_samples_that_come_in_time_list_nothing(pump: Database) -> None:
    now = datetime.now(UTC)
    _add(pump, now)
    with pump.session() as s:
        ids = _ids(pump)
        write_samples(
            s, [SampleRow(ids[FLOW], now + timedelta(seconds=58), 1.0, Quality.GOOD, None)]
        )
        assert s.scalar(select(func.count()).select_from(CalculatedTodo)) == 0


def test_an_imported_past_of_an_input_is_calculated(pump: Database) -> None:
    _write(pump, T0 - timedelta(hours=1), 61)
    tag = _add(pump)
    _work(pump)
    assert len(_stored(pump, tag)) == 61
    _write(pump, T0 - timedelta(hours=3), 120)
    calculate_due(pump, NOW + MINUTE, 3)
    _work(pump)
    assert len(_stored(pump, tag)) >= 180


def test_a_source_that_is_always_late_costs_one_short_period_for_each_value(
    pump: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every sample comes a minute after its value was calculated. What comes after that is left
    to the live calculation, or each minute would write all the periods again."""
    now = datetime.now(UTC).replace(second=10, microsecond=0)
    tag = _add(pump, now - 9 * MINUTE)
    calculate_due(pump, now, 3)
    due = now.replace(second=0)
    for late in (3, 2, 1):
        _write(pump, due - late * MINUTE, 1)
    with pump.session() as s:
        periods = s.execute(select(CalculatedTodo.from_ts, CalculatedTodo.until_ts)).all()
    assert len(periods) == 3
    assert max(until for _, until in periods) <= datetime.now(UTC)
    with pump.session() as s:
        queue_past(s, now)
        waits = s.execute(text("SELECT extract(epoch FROM run_after - now()) FROM job")).scalars()
        assert max(waits) > 240  # not a job every minute
    calculated: list[int] = []

    def count(session: Session, c: Calculation, times: Times) -> Outcome:
        calculated.append(len(times))
        return over(session, c, times)

    monkeypatch.setattr("pmp.calculated.worker.over", count)
    _work(pump)
    assert len(calculated) == 1  # the three in one round
    assert len(_stored(pump, tag, due - 9 * MINUTE)) >= 3


def test_a_value_that_fails_holds_up_no_other(
    pump: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(pump, T0 - timedelta(hours=1), 61)
    broken = _add(pump)
    other = _add(pump, name="P1.EFF2", constants={**CONSTANTS, "motor_efficiency": 90.0})

    def not_all(session: Session, c: Calculation, times: Times) -> Outcome:
        if c.constants["motor_efficiency"] == 100.0:
            raise ValueError("this one cannot be calculated")
        return over(session, c, times)

    monkeypatch.setattr("pmp.calculated.worker.over", not_all)
    with pytest.raises(CalculationError, match=f"1 of 2 values .* tag {broken}: this one"):
        make_past_handler(pump)({"tag_ids": [broken, other]})
    assert (len(_stored(pump, broken)), len(_stored(pump, other))) == (0, 61)


# ---------------------------------------------------------------- what is normal


def _live(db: Database, start: datetime, end: datetime) -> None:
    """The live calculation, which makes up ten minutes at once."""
    while (start := start + timedelta(minutes=10)) <= end:
        calculate_due(db, start + timedelta(seconds=10), 3)


def _learnt(db: Database, tag_id: int) -> tuple[bool, datetime | None]:
    with db.session() as s:
        row = s.get_one(CalculatedValue, tag_id)
        ranges = select(CalculatedInput.normal_range).where(CalculatedInput.tag_id == tag_id)
        return all(r is not None for r in s.scalars(ranges)), row.learn_at


def test_a_healthy_machine_has_good_values_from_the_first_minute(pump: Database) -> None:
    """Added before there is any sample: steady at first, with one sample that comes late, and
    then the pump follows its demand. Neither is a fault of a sensor."""
    begin = T0 - timedelta(hours=4)
    tag = _add(pump, begin)
    _write(pump, begin, 61)
    _live(pump, begin, begin + timedelta(hours=1))
    _write(pump, begin + 40 * MINUTE, 1, {POWER: 50.1})
    calculate_due(pump, begin + 61 * MINUTE, 3)
    _work(pump)
    for hour in (1, 2, 3):
        for part in range(60):
            demand = 1 + 0.25 * np.sin((60 * hour + part) / 9)
            values = {**STEADY, FLOW: 180.0 * demand, POWER: 50.0 * demand}
            _write(pump, begin + timedelta(hours=hour, minutes=part), 1, values, noise=0.001)
    _live(pump, begin + timedelta(hours=1), T0)
    found = [quality for _, quality in _stored(pump, tag).values()]
    assert len(found) >= 235
    assert set(found) == {Quality.GOOD}
    learnt, again = _learnt(pump, tag)
    assert not learnt
    assert again is not None
    assert abs(again - begin - timedelta(days=7)) < timedelta(hours=1)  # a week of running


def test_after_a_week_of_running_all_is_judged_by_what_is_normal(pump: Database) -> None:
    """Six days of history, in which the flow was frozen for three hours; that the sensor does
    not usually stand still like that, the days show together."""
    begin = T0 - timedelta(days=6)
    _write(pump, begin, 6 * 1440 + 1)
    frozen = T0 - timedelta(days=3)
    _write(pump, frozen, 180, {FLOW: 180.0}, noise=0)
    tag = _add(pump)
    _work(pump)
    assert {q for _, q in _stored(pump, tag).values()} == {Quality.GOOD}
    learnt, again = _learnt(pump, tag)
    assert not learnt
    assert again is not None
    assert timedelta(days=1) <= again - T0 < timedelta(days=1, hours=1)

    later = T0 + timedelta(days=1, hours=1)
    _write(pump, T0 + MINUTE, 25 * 60)
    _live(pump, T0, T0 + timedelta(hours=1))  # then the worker is away for a day
    calculate_due(pump, later + timedelta(seconds=10), 3)
    _work(pump)
    assert _learnt(pump, tag) == (True, None)
    found = _stored(pump, tag)
    assert len(found) == 7 * 1440 + 61
    bad = [ts for ts, (_, quality) in found.items() if quality is Quality.BAD]
    assert len(bad) > 120
    assert all(frozen <= ts <= frozen + timedelta(hours=3, minutes=5) for ts in bad)


# ---------------------------------------------------------------- nothing from outside


def test_no_sample_reaches_a_calculated_tag_from_outside(pump: Database, tmp_path: Path) -> None:
    tag = _add(pump)
    with pump.session() as s:
        batch = BatchIn(
            source=CALCULATED_SOURCE.lower(), samples=[SampleIn(tag="P1.EFF", ts=NOW, v=1.0, q=192)]
        )
        result = ingest_batch(s, batch, now=NOW, late_window=timedelta(days=7))
        assert [r.reason for r in result.rejected] == [RejectReason.CALCULATED]
        listed = text("SELECT count(*) FROM unmapped_tag WHERE source_name = 'P1.EFF'")
        assert s.scalar(listed) == 0
    path = tmp_path / "history.csv"
    path.write_text(f"ts,tag,value\n{NOW.isoformat()},P1.EFF,1\n", encoding="utf-8")
    options = BackfillOptions(CALCULATED_SOURCE, Layout.LONG, OverlapMode.OVERWRITE)
    with pytest.raises(BackfillError, match="calculated"):
        run_backfill(pump, path, options)
    assert _stored(pump, tag) == {}


def test_the_calculated_source_is_no_gateway(pump: Database) -> None:
    _add(pump)
    with pump.session() as s:
        assert CALCULATED_SOURCE not in [x.code for x in list_sources(s)]
        with pytest.raises(RegistryError, match="kept for"):
            register_source(s, ACTOR, code="pmp_calculated", name="Mine")
        with pytest.raises(RegistryError, match="adding a calculated value"):
            upsert_tag(s, ACTOR, TagSpec(CALCULATED_SOURCE, "P1.MINE", "P-1", "%", 0, 1, 60))


# ---------------------------------------------------------------- what may be changed


def test_tags_in_use_cannot_be_taken_away(pump: Database) -> None:
    tag = _add(pump)
    ids = _ids(pump)
    with pump.session() as s:
        with pytest.raises(RegistryError, match=r"input of P1\.EFF"):
            remove_tag(s, ACTOR, ids[FLOW])
        with pytest.raises(RegistryError, match=r"input of P1\.EFF"):
            upsert_tag(s, ACTOR, TagSpec("gw", FLOW, "P-2", "m³/h", 0, 300, 60))
        with pytest.raises(RegistryError, match="from its formula"):
            upsert_tag(s, ACTOR, TagSpec(CALCULATED_SOURCE, "P1.EFF", "P-2", "%", 0, 100, 60))
        with pytest.raises(RegistryError, match="calculated"):
            remove_tag(s, ACTOR, tag)
        upsert_tag(
            s, ACTOR, TagSpec(CALCULATED_SOURCE, "P1.EFF", "P-1", "%", 20, 90, 60), role_code=None
        )
        assert get_tags(s, [tag])[0].range_hi == 90


def test_removing_a_value_removes_what_was_calculated(pump: Database) -> None:
    _write(pump, T0 - timedelta(hours=1), 61)
    tag = _add(pump)
    _work(pump)
    with pump.session() as s:
        remove_calculated(s, ACTOR, tag)
    with pump.session() as s:
        assert get_tags(s, [tag]) == []
        assert tags_with_history(s, [tag]) == set()
        remove_tag_ids = _ids(pump)
        assert len(remove_tag_ids) == 4  # the inputs stay


def test_one_level_of_calculated_input_and_no_more(pump: Database) -> None:
    flow = _ids(pump)[FLOW]
    first = _add(pump)
    curve = {"curve": [[0, 0], [360, 130]], "running_above": 20.0}
    second: dict[str, object] = {"formula": "pump_efficiency_deviation", "constants": curve}
    deviation = _add(pump, NOW, name="P1.DEV", inputs={"efficiency": first, "flow": flow}, **second)
    itself = {"efficiency": deviation, "flow": flow}
    with pump.session() as s:
        with pytest.raises(CalculationError, match="made from a calculated value itself"):
            create_calculated(
                s,
                ACTOR,
                _spec(pump, name="P1.X", inputs=itself, **second),
            )
        with pytest.raises(CalculationError, match="from itself"):
            change_calculated(s, ACTOR, deviation, itself, curve)
        with pytest.raises(RegistryError, match=r"input of P1\.DEV"):
            remove_calculated(s, ACTOR, first)


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"name": "p1.flow"}, "already"),
        ({"asset_code": "P-9"}, "does not exist"),
        ({"formula": "magic"}, "no formula"),
    ],
)
def test_a_set_up_that_cannot_work_is_refused(
    pump: Database, changes: dict[str, object], says: str
) -> None:
    with pump.session() as s, pytest.raises(CalculationError, match=says):
        create_calculated(s, ACTOR, _spec(pump, **changes))


def test_a_tag_chosen_twice_is_refused(pump: Database) -> None:
    ids = _ids(pump)
    inputs = {
        "flow": ids[FLOW],
        "suction_pressure": ids[DISCHARGE],
        "discharge_pressure": ids[DISCHARGE],
        "power": ids[POWER],
    }
    with pump.session() as s, pytest.raises(CalculationError, match="for Suction pressure and"):
        create_calculated(s, ACTOR, _spec(pump, inputs=inputs))


def test_only_those_who_may_change_tags_may_add_one(pump: Database) -> None:
    viewer = Actor.user(Principal(1, "v", (RoleAssignment(Role.VIEWER),)))
    with pump.session() as s, pytest.raises(AccessDeniedError):
        create_calculated(s, viewer, _spec(pump))


def test_the_change_is_in_the_audit_log_and_the_role_is_filled(pump: Database) -> None:
    tag = _add(pump)
    with pump.session() as s:
        assert get_tags(s, [tag])[0].role_code == "pump_efficiency"
        after = s.scalar(
            text(
                "SELECT before_after->'after' FROM audit_log WHERE entity = 'calculated_value'"
                " ORDER BY id DESC LIMIT 1"
            )
        )
    assert after["formula"] == "pump_efficiency"
    assert after["inputs"]["flow"] == FLOW


# ---------------------------------------------------------------- trying


def test_the_preview_says_what_would_be_calculated_and_stores_nothing(pump: Database) -> None:
    _write(pump, T0 - timedelta(days=2), 2 * 1440)
    _write(pump, T0 - timedelta(hours=6), 60, {**STEADY, FLOW: 0.0})
    with pump.session() as s:
        found = preview(s, ACTOR, _spec(pump), now=NOW)
        assert s.scalar(select(func.count()).select_from(Job)) == 0
    assert found.stopped == 60
    assert found.values + found.stopped + found.without_input + found.impossible == 7 * 1440
    assert found.bad <= 3  # the flow's jump at the restart counts as a spike at first
    assert 0 < len(found.points) <= 400
    assert found.points[-1][1] == pytest.approx(60, abs=2)
    assert found.range == (0, 100)


# ---------------------------------------------------------------- with a model


@pytest.fixture
def modelled(pump: Database, tmp_path: Path) -> tuple[Database, int]:
    """Four days of history, and a model in service that reads the calculated efficiency."""
    with pump.session() as s:
        s.execute(text("TRUNCATE model RESTART IDENTITY CASCADE"))
        s.execute(text("TRUNCATE ingest_source"))
        clear_scores(s)
    _write(pump, T0 - timedelta(days=4), 4 * 1440)
    tag = _add(pump, NOW - MINUTE)
    _work(pump)
    sensors = ("P1.EFF", FLOW, POWER)
    definition = ModelDefinition(
        algorithm="median",
        asset_code="P-1",
        name="main",
        sensors=tuple(SensorChoice(n) for n in sensors),
        training_periods=(Period(T0 - timedelta(days=4), T0 - timedelta(days=1)),),
        validation_period=Period(T0 - timedelta(days=1), T0),
    )
    with pump.session() as s:
        model = save_draft(s, ACTOR, definition)
        set_alert_rules(s, ACTOR, model.id, [AlertRuleSpec(RuleKind.DI, 15, 25)])
        view, _ = start_training(s, ACTOR, "P-1", "main", queue=False, confirmed_healthy=True)
    assert run_training(pump, view.id, tmp_path)["status"] == "Validated"
    with pump.session() as s:
        change_status(s, ACTOR, "P-1", "main", Action.DEPLOY)
    return pump, tag


def test_scoring_finds_the_value_of_its_own_cycle(modelled: tuple[Database, int]) -> None:
    db, tag = modelled
    _write(db, T0, 1)
    (result,) = Scheduler(db, clock=lambda: NOW).tick()
    assert result.ts == T0
    with db.session() as s:
        output = next(o for o in cycle_outputs(s, result.version_id, T0) if o.tag_id == tag)
    assert output.actual == _stored(db, tag)[T0][0]


def test_a_model_waits_for_the_slowest_input_of_a_calculated_sensor(
    modelled: tuple[Database, int],
) -> None:
    db, tag = modelled
    with db.session() as s:
        s.execute(
            text(
                "INSERT INTO ingest_source (source, last_received_at, grace_s) "
                "VALUES ('gw', now(), 30)"
            )
        )
    clock = [NOW]
    scheduler = Scheduler(db, clock=lambda: clock[0])
    scheduler.tick()  # T0 - 1 minute, now that the source is slow
    _write(db, T0, 1)
    clock[0] = T0 + timedelta(seconds=29)
    assert scheduler.tick() == []
    assert T0 not in _stored(db, tag)
    clock[0] = T0 + timedelta(seconds=31)
    assert [r.ts for r in scheduler.tick()] == [T0]
    assert T0 in _stored(db, tag)


def test_models_that_use_a_changed_value_are_asked_to_retrain(
    modelled: tuple[Database, int],
) -> None:
    db, tag = modelled
    with db.session() as s:
        with pytest.raises(RegistryError, match="A model uses"):
            remove_calculated(s, ACTOR, tag)
        inputs = {k: t.id for k, t in get_calculated(s, tag).inputs.items()}
        constants = {"motor_efficiency": 80.0, "running_above": 20.0}
        view = change_calculated(s, ACTOR, tag, inputs, constants, now=NOW)
        assert view.models == ("P-1 / main v1",)
        (review,) = list_reviews(s)
    assert "P1.EFF is calculated in another way" in review.reason
