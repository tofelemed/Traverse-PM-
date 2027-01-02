"""The limits judged beside the model: vibration zones, and alarm limits while settling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest

from pmp.alerting import Source
from pmp.dataquality import Rule, SensorReading
from pmp.dataquality.domain import RuleParams, state_for
from pmp.modelling import LoadedModel, RunningSignal, Settling, StartupBand
from pmp.modelling.startup import SensorStarts
from pmp.registry import RegistryError, TagLimits, TagSpec, VibrationZones
from pmp.scoring.fixed_limits import (
    Watched,
    check_alarm,
    check_zone,
    limit_checks,
    stands,
    watched,
    zone_health,
    zone_value,
)

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)
ZONES = VibrationZones(2.0, 4.0, 7.0)


def _tag(tag_id: int = 1, *, asset: int = 1, **fields: Any) -> TagLimits:
    values: dict[str, Any] = {
        "alarm_lo": None,
        "alarm_hi": None,
        "zones": VibrationZones(),
        "range_lo": 0.0,
        "range_hi": 20.0,
    }
    return TagLimits(tag_id=tag_id, asset_id=asset, unit="mm/s", **{**values, **fields})


def _reading(value: float | None, rule: Rule = Rule.NONE) -> SensorReading:
    return SensorReading(value, state_for(rule, RuleParams()))


@pytest.mark.parametrize(
    ("zones", "value", "zone"),
    [
        (ZONES, 1.9, "A"),
        (ZONES, 2.0, "B"),
        (ZONES, 6.9, "C"),
        (ZONES, 7.0, "D"),
        (VibrationZones(None, 4.0, 7.0), 1.0, "A/B"),
        (VibrationZones(None, 4.0, None), 9.0, "C/D"),  # which of them is not known
        (VibrationZones(None, None, 7.0), 1.0, "A/B/C"),
        (VibrationZones(), 9.0, None),
    ],
)
def test_the_zone_of_a_value(zones: VibrationZones, value: float, zone: str | None) -> None:
    assert zones.zone(value) == zone


@pytest.mark.parametrize("limits", [(4.0, 2.0, None), (None, 7.0, 7.0), (0.0, 4.0, None)])
def test_zone_limits_rise_from_above_zero(limits: tuple[float | None, ...]) -> None:
    ab, bc, cd = limits
    spec = TagSpec("gw", "VI-1", "P-1", "mm/s", 0, 20, 60, zone_ab=ab, zone_bc=bc, zone_cd=cd)
    with pytest.raises(RegistryError, match="zone"):
        spec.validated()


@pytest.mark.parametrize(
    ("value", "level", "clear"), [(3.5, 0, True), (3.7, 0, False), (4.0, 1, False), (7.0, 2, False)]
)
def test_zone_c_warns_and_zone_d_alerts(value: float, level: int, clear: bool) -> None:
    check = check_zone(_tag(zones=ZONES), value)
    assert (check.level, check.clear) == (level, clear)
    assert (check.text, check.alert_text) == ("Zone C, above 4 mm/s", "Zone D, above 7 mm/s")


def test_without_a_usable_value_a_limit_is_not_judged() -> None:
    assert check_zone(_tag(zones=ZONES), None).level is None
    assert check_alarm(_tag(alarm_hi=9.0), None, None, raises=True).level is None


def test_what_earlier_starts_reach_themselves_is_no_alarm() -> None:
    tag = _tag(alarm_lo=1.0, alarm_hi=9.0, zones=ZONES)
    usual = (0.5, 5.0)  # below the low alarm, and into zone C
    assert check_alarm(tag, 0.5, usual, raises=True).level == 0
    assert check_alarm(tag, 9.5, usual, raises=True).level == 2
    assert check_zone(tag, 5.0, usual).level == 0
    assert check_zone(tag, 7.5, usual).level == 2


def _model(version: int, sensors: dict[str, int], **fields: Any) -> LoadedModel:
    """`version` is also the number of the model."""
    values = {
        "model_id": version,
        "asset_id": 1,
        "cycle_s": 60,
        "mode_filters": (),
        "settle_s": 0,
        "startup": None,
        "duty": {},
        **fields,
    }
    return cast(LoadedModel, SimpleNamespace(version_id=version, tag_ids=sensors, **values))


def test_a_zoned_tag_is_judged_with_one_model_of_its_equipment() -> None:
    plain, filtered = _model(1, {"A": 1}), _model(2, {"A": 1, "B": 2}, mode_filters=("M > 1",))
    other = _model(3, {"X": 9}, settle_s=600, asset_id=2)
    tags = [
        _tag(1, zones=ZONES),
        _tag(2, zones=ZONES),
        _tag(5, zones=ZONES),  # of no model: goes with the one that knows whether it runs
        _tag(6, zones=VibrationZones(2.0)),  # nothing to alert on
        _tag(1, alarm_hi=9.0),
        _tag(9, asset=2, alarm_hi=9.0),
    ]
    found = watched([plain, filtered, other], tags)
    assert [[t.tag_id for t in found[v].zones] for v in (1, 2, 3)] == [[1], [2, 5], []]
    # An alarm limit matters to a model that settles; otherwise the model judges the sensor.
    assert [[t.tag_id for t in found[v].alarms] for v in (1, 2, 3)] == [[], [], [9]]


def test_a_zoned_tag_stays_with_the_model_that_has_its_alert() -> None:
    hourly, often, late = _model(1, {"A": 1}, cycle_s=3600), _model(2, {"A": 1}), _model(3, {})
    tags = [_tag(1, zones=ZONES)]

    def with_which(holding: dict[int, int]) -> list[int]:
        found = watched([late, often, hourly], tags, holding)
        return [v for v, judged in found.items() if judged.zones]

    assert with_which({}) == [2]  # the one that is scored most often
    assert with_which({1: 1}) == [1]
    assert with_which({1: 3}) == [3]
    assert with_which({1: 9}) == [2]  # that model is out of service


@pytest.mark.parametrize(
    ("current", "flow", "rests"),
    [
        (0.4, 900.0, True),  # what flows comes from the pump beside it
        (60.0, 900.0, False),  # part load: outside the mode, and running
        (12.1, 0.0, False),  # idles: a tenth of the current is more than none
        (None, 0.0, False),  # not known: it may run
    ],
)
def test_an_equipment_stands_when_its_drive_does(
    current: float | None, flow: float, rests: bool
) -> None:
    signals = [RunningSignal(1, 12.0, True), RunningSignal(2, 50.0, False)]
    frozen = _reading(current, Rule.FLATLINE)  # as the current of a stopped motor is
    assert stands(signals, {1: frozen, 2: _reading(flow)}) is rests
    assert stands(signals[1:], {2: _reading(flow)}) is (flow == 0)  # all there is to go by
    assert stands([], {1: frozen}) is False


@pytest.mark.parametrize(
    ("value", "rule", "judged"),
    [
        (8.0, Rule.NONE, 8.0),
        (8.0, Rule.FLATLINE, 8.0),  # steady, and still that high
        (8.0, Rule.SPIKE, None),
        (20.5, Rule.OUT_OF_RANGE, 20.0),  # at least the top of its range
        (21.25, Rule.OUT_OF_RANGE, None),  # the failure signal, 21 mA
        (-0.5, Rule.OUT_OF_RANGE, None),
        (20.5, Rule.MANUAL_EXCLUSION, None),
    ],
)
def test_what_the_zones_are_judged_by(value: float, rule: Rule, judged: float | None) -> None:
    usable = state_for(rule, RuleParams()).usable
    assert zone_value(_tag(zones=ZONES), value, rule, usable) == judged


def test_what_is_judged_changes_with_the_settling_time() -> None:
    flat = SensorStarts((3.0,) * 3, (2.0,) * 3, (4.0,) * 3, margin=1.0)
    model = _model(1, {"A": 1}, startup=StartupBand(300, (), {"A": flat}))
    tags = Watched(alarms=(_tag(alarm_hi=9.0),))
    at = NOW + timedelta(minutes=5)

    def judged(settling: Settling | None, value: float, first: float = 3.0) -> dict[Source, Any]:
        checks = limit_checks(model, tags, {1: value}, {}, at, settling, {1: first})
        return {c.source: (c.level, c.raises) for c in checks}

    start = Settling(NOW, NOW + timedelta(minutes=10), from_standstill=True)
    assert judged(start, 5.5) == {Source.ALARM: (0, True), Source.STARTUP: (1, True)}
    # It was that much warmer before the machine started: no matter of the start.
    assert judged(start, 5.5, first=4.6)[Source.STARTUP] == (0, True)
    # After a short stop it is not the kind of start the band is for.
    brief = Settling(NOW, NOW + timedelta(minutes=10))
    assert judged(brief, 9.5) == {Source.ALARM: (2, True)}
    assert judged(None, 9.5) == {Source.ALARM: (2, False)}  # keeps an alert, raises none


def test_a_start_into_another_duty_is_not_compared() -> None:
    flat = SensorStarts((3.0,) * 3, (2.0,) * 3, (4.0,) * 3, margin=1.0)
    band = StartupBand(300, (), {"FLOW": flat, "T": flat})
    model = _model(1, {"FLOW": 1, "T": 2}, startup=band, duty={"FLOW": (0.0, 9.0)})
    start = Settling(NOW, NOW + timedelta(minutes=10), from_standstill=True)

    def level(flow: float) -> list[tuple[int, int | None]]:
        checks = limit_checks(model, Watched(), {1: flow, 2: 6.0}, {}, NOW, start)
        return [(c.tag_id, c.level) for c in checks]

    assert level(3.0) == [(2, 1)]
    assert level(0.5) == [(2, None)]


def test_zones_lower_health_on_its_own_scale() -> None:
    tags = Watched(zones=(_tag(zones=ZONES), _tag(2, zones=VibrationZones(None, 4.0))))
    assert zone_health(tags, {1: 7.0, 2: 4.0}, {1}) == 50
    assert zone_health(tags, {1: 7.0, 2: 4.0}, {2}) == 75
    assert zone_health(tags, {1: 7.0, 2: 4.0}, set()) == 100
