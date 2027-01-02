"""Data-quality services against PostgreSQL: versioned rules, statuses, events, preview.

UC-04 (configure rules, preview, versioned and audited) and FR-DQ-02 (one current NE 107
category per sensor, with the rule that set it).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from pmp.core import Actor, AuditLog, Database, EventBus
from pmp.dataquality import (
    DataQualityError,
    ExclusionKind,
    Ne107,
    Reference,
    Rule,
    RuleScope,
    SensorStatusChanged,
    add_exclusion,
    assess_series,
    cycle_grid,
    effective_params,
    end_exclusion,
    evaluate_sensors,
    get_rule_set,
    get_sensor_statuses,
    list_exclusions,
    list_rule_versions,
    preview_rules,
    read_sensors,
    read_sensors_over,
    save_rule_set,
    service,
)
from pmp.ingestion import Quality, SampleRow, read_last_samples_side_by_side, write_samples
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    RoleSpec,
    TagSpec,
    find_tag,
    upsert_asset,
    upsert_asset_type,
    upsert_role,
    upsert_tag,
)

pytestmark = pytest.mark.integration
ACTOR = Actor.system()
T0 = datetime(2026, 9, 1, tzinfo=UTC)


def _plant(db: Database) -> tuple[int, int]:
    """EQ-1 (a pump) with FLOW (role 'flow') and TEMP (no role). Returns their tag IDs."""
    with db.session() as s:
        upsert_asset_type(s, ACTOR, code="pump", name="Pump")
        upsert_role(s, ACTOR, "pump", RoleSpec("flow", "Flow", "m3/h"))
        upsert_asset(s, ACTOR, AssetSpec("SITE-A", "Site A", AssetLevel.SITE))
        upsert_asset(
            s,
            ACTOR,
            AssetSpec("EQ-1", "Pump 1", AssetLevel.EQUIPMENT, "SITE-A", Criticality.B, "pump"),
        )
        for name, role in (("FLOW", "flow"), ("TEMP", None)):
            spec = TagSpec("gw-1", name, "EQ-1", "m³/h" if role else "°C", 0.0, 100.0, 60)
            upsert_tag(s, ACTOR, spec, role_code=role)
    with db.session() as s:
        flow, temp = find_tag(s, "gw-1", "FLOW"), find_tag(s, "gw-1", "TEMP")
        assert flow is not None
        assert temp is not None
        return flow.id, temp.id


def _write(db: Database, tag_id: int, points: Iterable[tuple[datetime, float, Quality]]) -> None:
    with db.session() as s:
        write_samples(s, (SampleRow(tag_id, ts, v, q, None) for ts, v, q in points))


def _healthy(start: datetime, minutes: int) -> list[tuple[datetime, float, Quality]]:
    return [
        (start + timedelta(minutes=i), 50.0 + 3.0 * math.sin(i / 3), Quality.GOOD)
        for i in range(minutes)
    ]


# ------------------------------------------------------------------ rule sets


def test_saving_creates_versions_and_audit_entries(clean_dq: Database) -> None:
    _plant(clean_dq)
    scope = RuleScope.everywhere()
    with clean_dq.session() as s:
        assert get_rule_set(s, scope).version == 0
        audit_start = s.scalar(select(func.coalesce(func.max(AuditLog.id), 0)))
        first = save_rule_set(s, ACTOR, scope, {"spike_pct": "30"}, "noisy plant")
        again = save_rule_set(s, ACTOR, scope, {"spike_pct": 30})  # same: no new version
        second = save_rule_set(s, ACTOR, scope, {"spike_pct": 35, "flatline": "off"})
        cleared = save_rule_set(s, ACTOR, scope, {})
    assert (first.version, again.version, second.version, cleared.version) == (1, 1, 2, 3)
    with clean_dq.session() as s:
        history = list_rule_versions(s, scope)
        assert [v.version for v in history] == [3, 2, 1]
        assert history[1].overrides == {"spike_pct": 35.0, "flatline": False}
        assert history[2].comment == "noisy plant"
        audits = s.scalars(
            select(AuditLog)
            .where(AuditLog.entity == "dq_rule", AuditLog.id > audit_start)
            .order_by(AuditLog.id)
        ).all()
    assert [a.entity_id for a in audits] == ["global:"] * 3
    assert audits[0].before_after["before"] is None
    assert audits[1].before_after["before"]["params"] == {"spike_pct": 30.0}
    assert audits[1].before_after["after"]["version"] == 2


@pytest.mark.parametrize(
    ("scope", "message"),
    [
        (RuleScope.role("compressor", "flow"), "Asset type 'compressor' does not exist"),
        (RuleScope.role("pump", "speed"), "has no role 'speed'"),
        (RuleScope.tag(999), "Tag '999' does not exist"),
    ],
)
def test_unknown_scopes_are_refused(clean_dq: Database, scope: RuleScope, message: str) -> None:
    _plant(clean_dq)
    with pytest.raises(DataQualityError, match=message), clean_dq.session() as s:
        save_rule_set(s, ACTOR, scope, {"spike_pct": 30})


def test_invalid_parameters_save_nothing(clean_dq: Database) -> None:
    _plant(clean_dq)
    with pytest.raises(DataQualityError), clean_dq.session() as s:
        save_rule_set(s, ACTOR, RuleScope.everywhere(), {"spike_pct": -1})
    with clean_dq.session() as s:
        assert get_rule_set(s, RuleScope.everywhere()).version == 0


def test_overrides_layer_global_then_role_then_tag(clean_dq: Database) -> None:
    flow, temp = _plant(clean_dq)
    with clean_dq.session() as s:
        save_rule_set(s, ACTOR, RuleScope.everywhere(), {"spike_pct": 30, "stale_factor": 4})
        save_rule_set(s, ACTOR, RuleScope.role("pump", "flow"), {"spike_pct": 35})
        save_rule_set(s, ACTOR, RuleScope.tag(flow), {"spike_pct": 40})
    with clean_dq.session() as s:
        flow_params, temp_params = effective_params(s, flow), effective_params(s, temp)
    assert (flow_params.spike_pct, flow_params.stale_factor) == (40.0, 4.0)
    assert (temp_params.spike_pct, temp_params.stale_factor) == (30.0, 4.0)


# ------------------------------------------------------------------ evaluation


def test_statuses_are_stored_and_events_published_on_change(clean_dq: Database) -> None:
    flow, temp = _plant(clean_dq)
    _write(clean_dq, flow, _healthy(T0, 40))
    _write(clean_dq, temp, _healthy(T0, 40))
    bus = EventBus()
    seen: list[SensorStatusChanged] = []
    bus.subscribe(SensorStatusChanged, seen.append)
    first_cycle = T0 + timedelta(minutes=39, seconds=30)

    with clean_dq.session() as s:
        states = evaluate_sensors(s, first_cycle, bus=bus)
    assert {t: st.status for t, st in states.items()} == {flow: Ne107.GOOD, temp: Ne107.GOOD}
    assert [(e.tag_id, e.previous) for e in seen] == [(flow, None), (temp, None)]

    seen.clear()
    with clean_dq.session() as s:
        evaluate_sensors(s, first_cycle + timedelta(minutes=1), bus=bus)
    assert seen == []  # nothing changed

    _write(clean_dq, flow, [(T0 + timedelta(minutes=40), 51.0, Quality.BAD)])
    bad_cycle = T0 + timedelta(minutes=40, seconds=30)
    with clean_dq.session() as s:
        evaluate_sensors(s, bad_cycle, [flow], bus=bus)
    assert [(e.tag_id, e.previous, e.status, e.rule) for e in seen] == [
        (flow, Ne107.GOOD, Ne107.FAILURE, Rule.BAD_QUALITY)
    ]
    with clean_dq.session() as s:
        views = {v.source_name: v for v in get_sensor_statuses(s)}
    assert views["FLOW"].status is Ne107.FAILURE
    assert views["FLOW"].rule is Rule.BAD_QUALITY
    assert views["FLOW"].since == bad_cycle
    assert views["TEMP"].since == first_cycle  # unchanged since its first evaluation
    assert views["TEMP"].evaluated_at == first_cycle + timedelta(minutes=1)
    assert views["FLOW"].asset_code == "EQ-1"


def test_a_tag_without_samples_is_stale(clean_dq: Database) -> None:
    flow, _ = _plant(clean_dq)
    with clean_dq.session() as s:
        state = evaluate_sensors(s, T0, [flow])[flow]
    assert (state.status, state.rule) == (Ne107.FAILURE, Rule.STALE)


def _exclude(
    db: Database, tag_id: int, start: datetime, end: datetime, cleared: datetime | None
) -> None:
    with db.session() as s:
        s.execute(
            text(
                "INSERT INTO sensor_exclusion (tag_id, reason, starts_at, expires_at, cleared_at) "
                "VALUES (:tag, 'calibration', :start, :end, :cleared)"
            ),
            {"tag": tag_id, "start": start, "end": end, "cleared": cleared},
        )


def test_manual_exclusions_are_read_until_they_expire_or_are_cleared(clean_dq: Database) -> None:
    flow, temp = _plant(clean_dq)
    _write(clean_dq, flow, _healthy(T0, 120))
    _write(clean_dq, temp, _healthy(T0, 120))
    _exclude(clean_dq, flow, T0, T0 + timedelta(minutes=60), None)
    _exclude(clean_dq, temp, T0, T0 + timedelta(minutes=60), T0 + timedelta(minutes=45))

    def rules_at(minute: int) -> dict[int, Rule]:
        with clean_dq.session() as s:
            states = evaluate_sensors(s, T0 + timedelta(minutes=minute))
        return {t: st.rule for t, st in states.items()}

    assert rules_at(40) == {flow: Rule.MANUAL_EXCLUSION, temp: Rule.MANUAL_EXCLUSION}
    assert rules_at(50) == {flow: Rule.MANUAL_EXCLUSION, temp: Rule.NONE}  # temp cleared
    assert rules_at(61) == {flow: Rule.NONE, temp: Rule.NONE}  # flow expired


def test_the_long_window_of_one_sensor_is_read_for_that_one_alone(
    clean_dq: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also one saved before it had a maximum, which no store could answer."""
    flow, temp = _plant(clean_dq)
    with clean_dq.session() as s:
        save_rule_set(s, ACTOR, RuleScope.tag(temp), {"flatline_window": 900})
        s.execute(text("""UPDATE dq_rule SET params = '{"flatline_window": 2000000000}'"""))
    for tag_id in (flow, temp):
        _write(clean_dq, tag_id, _healthy(T0, 40))
    asked: dict[int, int] = {}

    def spy(s: Session, ids: Iterable[int], at: datetime, limit: int) -> Any:
        ids = list(ids)
        asked.update(dict.fromkeys(ids, limit))
        return read_last_samples_side_by_side(s, ids, at, limit)

    monkeypatch.setattr(service, "read_last_samples_side_by_side", spy)
    with clean_dq.session() as s:
        readings = read_sensors(s, T0 + timedelta(minutes=39), [flow, temp])
    assert asked == {flow: 30, temp: 1000}
    assert {t: r.state.rule for t, r in readings.items()} == {flow: Rule.NONE, temp: Rule.NONE}


def test_reading_a_period_at_once_equals_reading_each_cycle(clean_dq: Database) -> None:
    """Re-scores and recoveries read the samples once; live cycles read them every time."""
    flow, temp = _plant(clean_dq)
    with clean_dq.session() as s:
        upsert_tag(s, ACTOR, TagSpec("gw-1", "SILENT", "EQ-1", "°C", 0.0, 100.0, 60))
        save_rule_set(s, ACTOR, RuleScope.tag(temp), {"flatline_window": 5})
    points = _healthy(T0 - timedelta(minutes=50), 90)  # then it stops: stale
    points[70] = (points[70][0], 99.0, Quality.GOOD)
    points[75] = (points[75][0], 50.0, Quality.BAD)
    _write(clean_dq, flow, points)
    # Between the cycles, on them, and stuck from the half hour on.
    late = timedelta(seconds=20)
    _write(
        clean_dq,
        temp,
        [
            (ts + (late if i % 3 else timedelta(0)), v if i < 80 else 50.0, q)
            for i, (ts, v, q) in enumerate(_healthy(T0 - timedelta(minutes=50), 120))
        ],
    )
    _exclude(clean_dq, flow, T0 + timedelta(minutes=5), T0 + timedelta(minutes=9), None)
    cycles = [T0 + timedelta(minutes=m) for m in range(60) if m not in (12, 13)]
    refs = {flow: Reference(range=6.0, std=2.0)}
    with clean_dq.session() as s:
        silent = find_tag(s, "gw-1", "SILENT")
        assert silent is not None
        tags = [flow, temp, silent.id]
        at_once = dict(read_sensors_over(s, cycles, tags, references=refs))
        each = {c: read_sensors(s, c, tags, references=refs, store=False) for c in cycles}
        assert list(read_sensors_over(s, [], tags)) == []
    assert at_once == each
    rules = {r.state.rule for readings in each.values() for r in readings.values()}
    assert len(rules) >= 4  # the comparison covers more than healthy sensors


def test_training_statistics_replace_the_instrument_range(clean_dq: Database) -> None:
    flow, _ = _plant(clean_dq)
    points = [
        *_healthy(T0, 38),
        (T0 + timedelta(minutes=38), 50.0, Quality.GOOD),
        (T0 + timedelta(minutes=39), 56.0, Quality.GOOD),
    ]
    _write(clean_dq, flow, points)
    at = T0 + timedelta(minutes=39)
    with clean_dq.session() as s:
        plain = evaluate_sensors(s, at, [flow])[flow]
        trained = evaluate_sensors(s, at, [flow], references={flow: Reference(range=20.0)})[flow]
    assert plain.rule is Rule.NONE  # a 6-unit jump is 6 % of the instrument range
    assert trained.rule is Rule.SPIKE  # but 30 % of the training range


def test_training_assesses_a_steady_signal_against_its_own_training_range(
    clean_dq: Database,
) -> None:
    """PHI-001 §8.2: flatline is 0.1 % of the training range. A pressure that steps with load
    (40 or 60 units) and moves 0.05 units minute to minute is steady, not stuck: against the
    instrument range (0 to 100) every 30-sample window would look flatlined."""
    flow, _ = _plant(clean_dq)
    rng = np.random.default_rng(1)
    minutes = 24 * 60
    points = [
        (
            T0 + timedelta(minutes=i),
            (40.0 if (i // 180) % 2 else 60.0) + rng.normal(0, 0.05),
            Quality.GOOD,
        )
        for i in range(minutes)
    ]
    _write(clean_dq, flow, points)
    grid = cycle_grid(T0 + timedelta(minutes=60), T0 + timedelta(minutes=minutes), 60)
    with clean_dq.session() as s:
        training = assess_series(s, [flow], grid)[flow]
        instrument = assess_series(s, [flow], grid, references={flow: Reference(range=100.0)})
    assert training.usable.sum() == len(grid) - 7 * 3  # after each step, until it is accepted
    assert training.reference is not None
    assert training.reference.range == pytest.approx(20.0, abs=1.0)
    assert training.reference.scatter == pytest.approx(0.05, rel=0.1)
    assert instrument[flow].usable.mean() < 0.5


def test_a_steady_running_speed_is_not_flatlined_by_the_stops_in_the_period(
    clean_dq: Database,
) -> None:
    """A speed of 9480 rpm that moves by 3 rpm is steady. Judged against a range that reaches
    down to standstill it would look stuck; the running cycles alone give the range."""
    flow, _ = _plant(clean_dq)
    rng = np.random.default_rng(1)
    minutes = 24 * 60
    stopped = [i % 480 < 60 for i in range(minutes)]
    _write(
        clean_dq,
        flow,
        [
            (
                T0 + timedelta(minutes=i),
                0.0 if stopped[i] else 94.8 + rng.normal(0, 0.03),
                Quality.GOOD,
            )
            for i in range(minutes)
        ],
    )
    grid = cycle_grid(T0, T0 + timedelta(minutes=minutes), 60)
    running = ~np.array(stopped)
    with clean_dq.session() as s:
        whole = assess_series(s, [flow], grid)[flow]
        in_mode = assess_series(s, [flow], grid, reference_cycles=running, range_floor=0.01)[flow]
    assert whole.usable[running].mean() < 0.2
    assert in_mode.reference is not None
    assert in_mode.reference.range == pytest.approx(1.0)  # the floor: it moves by 0.14
    assert in_mode.usable[running].mean() > 0.99


def test_what_lies_between_two_training_periods_is_not_part_of_the_reference(
    clean_dq: Database,
) -> None:
    """A fault left out between two periods used to widen the range and the scatter."""
    flow, _ = _plant(clean_dq)
    rng = np.random.default_rng(3)
    day = 24 * 60
    _write(
        clean_dq,
        flow,
        [
            (
                T0 + timedelta(minutes=i),
                (90.0 if day <= i < 2 * day else 50.0) + rng.normal(0, 0.5),
                Quality.GOOD,
            )
            for i in range(3 * day)
        ],
    )
    first = cycle_grid(T0, T0 + timedelta(days=1), 60)
    last = cycle_grid(T0 + timedelta(days=2), T0 + timedelta(days=3), 60)
    grid = np.concatenate([first, last])
    with clean_dq.session() as s:
        running = np.ones(len(grid), dtype=np.bool_)
        found = [
            assess_series(s, [flow], grid)[flow],
            assess_series(s, [flow], grid, reference_cycles=running)[flow],
        ]
    for assessed in found:
        assert assessed.reference is not None
        assert assessed.reference.range == pytest.approx(2.0, abs=1.5)  # it was 40


# ------------------------------------------------------------------ preview


def test_preview_warns_above_twenty_percent_and_saves_nothing(clean_dq: Database) -> None:
    flow, temp = _plant(clean_dq)
    day = 24 * 60
    _write(clean_dq, temp, _healthy(T0, 2 * day))
    # FLOW is healthy for the first day, then stuck at one value for the second
    stuck = [(T0 + timedelta(minutes=i), 42.0, Quality.GOOD) for i in range(day, 2 * day)]
    _write(clean_dq, flow, _healthy(T0, day) + stuck)
    end = T0 + timedelta(days=2)

    with clean_dq.session() as s:
        report = preview_rules(s, RuleScope.everywhere(), days=2, end=end)
        by_name = {t.source_name: t for t in report.tags}
        assert by_name["TEMP"].excluded_share == 0.0
        assert 0.45 < by_name["FLOW"].excluded_share < 0.5  # flatline after 30 stuck samples
        assert by_name["FLOW"].by_rule[Rule.FLATLINE] == by_name["FLOW"].excluded
        assert report.warning
        assert [t.source_name for t in report.over_limit] == ["FLOW"]
        assert "WARNING" in report.summary()

        relaxed = preview_rules(s, RuleScope.tag(flow), {"flatline_used": "on"}, days=2, end=end)
        assert [t.source_name for t in relaxed.tags] == ["FLOW"]
        assert not relaxed.warning  # flatlined but still used
        assert relaxed.excluded_share == 0
        assert relaxed.excluded_share_now == by_name["FLOW"].excluded_share  # as saved
        assert report.excluded_share_now == report.excluded_share
        assert get_rule_set(s, RuleScope.tag(flow)).version == 0


def test_preview_covers_only_the_scope(clean_dq: Database) -> None:
    _plant(clean_dq)
    with clean_dq.session() as s:
        report = preview_rules(s, RuleScope.role("pump", "flow"), days=1, end=T0)
    assert [t.source_name for t in report.tags] == ["FLOW"]
    assert report.tags[0].by_rule[Rule.STALE] == report.tags[0].cycles == 1440


# ------------------------------------------------------------------ exclusions (8.1, UC-14)


def _audit_after(db: Database, after: int) -> list[str]:
    with db.session() as s:
        return list(
            s.scalars(
                select(AuditLog.action)
                .where(AuditLog.entity == "sensor_exclusion", AuditLog.id > after)
                .order_by(AuditLog.id)
            ).all()
        )


def _audit_mark(db: Database) -> int:
    with db.session() as s:
        return int(s.scalar(select(func.coalesce(func.max(AuditLog.id), 0))) or 0)


def _flat(start: datetime, minutes: int) -> list[tuple[datetime, float, Quality]]:
    return [(start + timedelta(minutes=i), 50.0, Quality.GOOD) for i in range(minutes)]


def test_an_exclusion_applies_from_the_next_cycle_and_expires(clean_dq: Database) -> None:
    flow, temp = _plant(clean_dq)
    _write(clean_dq, flow, _healthy(T0, 120))
    _write(clean_dq, temp, _healthy(T0, 120))
    mark = _audit_mark(clean_dq)
    now = T0 + timedelta(minutes=40, seconds=10)
    with clean_dq.session() as s:
        made = add_exclusion(
            s, ACTOR, flow, ExclusionKind.EXCLUDE, " calibration ", now + timedelta(minutes=30), now
        )
    assert (made.reason, made.source_name, made.asset_code) == ("calibration", "FLOW", "EQ-1")

    def state_at(minute: int) -> tuple[Ne107, Rule]:
        with clean_dq.session() as s:
            found = evaluate_sensors(s, T0 + timedelta(minutes=minute), [flow])[flow]
        return found.status, found.rule

    assert state_at(40) == (Ne107.GOOD, Rule.NONE)  # the cycle before it was made
    assert state_at(41) == (Ne107.FUNCTION_CHECK, Rule.MANUAL_EXCLUSION)
    assert state_at(71) == (Ne107.GOOD, Rule.NONE)  # expired on its own
    with clean_dq.session() as s:
        assert [e.id for e in list_exclusions(s, active_at=now + timedelta(minutes=1))] == [made.id]
        assert list_exclusions(s, active_at=now + timedelta(hours=1)) == []
    assert _audit_after(clean_dq, mark) == ["exclude"]


def test_an_override_forces_good_but_not_over_bad_quality(clean_dq: Database) -> None:
    flow, _ = _plant(clean_dq)
    _write(clean_dq, flow, _flat(T0, 60))  # genuinely constant: flatline
    now = T0 + timedelta(minutes=59, seconds=10)
    with clean_dq.session() as s:
        before = evaluate_sensors(s, T0 + timedelta(minutes=59), [flow], store=False)[flow]
        add_exclusion(
            s,
            ACTOR,
            flow,
            ExclusionKind.OVERRIDE,
            "constant by design",
            now + timedelta(hours=1),
            now,
        )
    assert before.rule is Rule.FLATLINE
    with clean_dq.session() as s:
        after = evaluate_sensors(s, T0 + timedelta(minutes=60), [flow], store=False)[flow]
    assert (after.status, after.rule, after.usable) == (Ne107.GOOD, Rule.OVERRIDE, True)

    _write(clean_dq, flow, [(T0 + timedelta(minutes=61), 50.0, Quality.BAD)])
    with clean_dq.session() as s:
        bad = evaluate_sensors(s, T0 + timedelta(minutes=61, seconds=30), [flow], store=False)[flow]
    assert (bad.status, bad.rule) == (Ne107.FAILURE, Rule.BAD_QUALITY)  # FR-ING-05


def test_a_new_entry_ends_the_previous_and_ending_is_audited(clean_dq: Database) -> None:
    flow, _ = _plant(clean_dq)
    mark = _audit_mark(clean_dq)
    with clean_dq.session() as s:
        first = add_exclusion(
            s, ACTOR, flow, ExclusionKind.EXCLUDE, "a", T0 + timedelta(hours=8), T0
        )
        second = add_exclusion(
            s,
            ACTOR,
            flow,
            ExclusionKind.OVERRIDE,
            "b",
            T0 + timedelta(hours=8),
            T0 + timedelta(hours=1),
        )
    later = T0 + timedelta(hours=2)
    with clean_dq.session() as s:
        active = list_exclusions(s, active_at=later)
        assert [e.id for e in active] == [second.id]
        assert {e.id: e.ended_at for e in list_exclusions(s)}[first.id] == T0 + timedelta(hours=1)
        ended = end_exclusion(s, ACTOR, second.id, later)
        assert ended.ended_at == later
        with pytest.raises(DataQualityError, match="already ended"):
            end_exclusion(s, ACTOR, second.id, later)
    assert _audit_after(clean_dq, mark) == ["exclude", "end", "override", "end"]


@pytest.mark.parametrize(
    ("reason", "until", "message"),
    [
        ("", timedelta(hours=1), "Give a reason"),
        ("x", timedelta(hours=-1), "must be in the future"),
        ("x", timedelta(days=91), "at most 90 days"),
    ],
)
def test_an_exclusion_needs_a_reason_and_a_bounded_expiry(
    clean_dq: Database, reason: str, until: timedelta, message: str
) -> None:
    flow, _ = _plant(clean_dq)
    with clean_dq.session() as s, pytest.raises(DataQualityError, match=message):
        add_exclusion(s, ACTOR, flow, ExclusionKind.EXCLUDE, reason, T0 + until, T0)
