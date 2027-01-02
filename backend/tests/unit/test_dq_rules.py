"""Data-quality rules, one test per row of the UCS §6.1 table (FR-DQ-01 to -03, AC-03).

Every rule triggers on a synthetic signal and clears when the condition ends
(FR-DQ-01 acceptance), and the first matching rule wins.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from pmp.dataquality import (
    DEFAULTS,
    PARAM_NAMES,
    DataQualityError,
    Effect,
    Ne107,
    Rule,
    RuleParams,
    domain,
)
from pmp.dataquality.domain import (
    RULE_ORDER,
    Samples,
    SensorConfig,
    SensorState,
    evaluate_rules,
    evaluate_sensor,
    normal_scatter,
    parse_overrides,
    resolve_params,
    to_ns,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
GOOD, UNCERTAIN, BAD = 0, 1, 2
CONFIG = SensorConfig(range_lo=0.0, range_hi=100.0, interval_s=60)  # range 100


def minute(i: int) -> datetime:
    return T0 + timedelta(minutes=i)


def healthy(n: int = 40) -> list[float]:
    """A live signal: ±3 % of range, well above the flatline threshold."""
    return [50.0 + 3.0 * np.sin(i / 3) for i in range(n)]


def samples(values: Sequence[float], quality: Sequence[int] | None = None) -> Samples:
    q = quality if quality is not None else [GOOD] * len(values)
    return Samples.from_rows([(minute(i), v, q[i]) for i, v in enumerate(values)])


def at_last(values: Sequence[float], **kwargs: object) -> SensorState:
    params = kwargs.pop("params", DEFAULTS)
    config = kwargs.pop("config", CONFIG)
    quality = kwargs.pop("quality", None)
    excluded = bool(kwargs.pop("excluded", False))
    return evaluate_sensor(
        samples(values, quality),  # type: ignore[arg-type]
        config,  # type: ignore[arg-type]
        params,  # type: ignore[arg-type]
        minute(len(values) - 1),
        excluded,
    )


def rules_over_time(values: Sequence[float], quality: Sequence[int] | None = None) -> list[Rule]:
    cycles = to_ns([minute(i) for i in range(len(values))])
    codes = evaluate_rules(samples(values, quality), CONFIG, DEFAULTS, cycles)
    return [RULE_ORDER[c] for c in codes]


# ------------------------------------------------------------------ one row each


def test_good_signal_is_good_and_used() -> None:
    state = at_last(healthy())
    assert state == SensorState(Ne107.GOOD, Rule.NONE, Effect.USED)
    assert state.usable


def test_bad_source_quality_is_failure_and_excluded() -> None:
    quality = [GOOD] * 39 + [BAD]
    state = at_last(healthy(), quality=quality)
    assert state == SensorState(Ne107.FAILURE, Rule.BAD_QUALITY, Effect.EXCLUDED)


def test_stale_after_more_than_three_intervals() -> None:
    s = samples(healthy())
    last = minute(39)
    at_limit = evaluate_sensor(s, CONFIG, DEFAULTS, last + timedelta(seconds=180))
    beyond = evaluate_sensor(s, CONFIG, DEFAULTS, last + timedelta(seconds=181))
    assert at_limit.rule is Rule.NONE  # exactly 3 times the interval is not yet stale
    assert beyond == SensorState(Ne107.FAILURE, Rule.STALE, Effect.EXCLUDED)


def test_no_samples_at_all_is_stale() -> None:
    state = evaluate_sensor(Samples.empty(), CONFIG, DEFAULTS, T0)
    assert state.rule is Rule.STALE
    assert state.status is Ne107.FAILURE


def test_manual_exclusion_is_function_check() -> None:
    state = at_last(healthy(), excluded=True)
    assert state == SensorState(Ne107.FUNCTION_CHECK, Rule.MANUAL_EXCLUSION, Effect.EXCLUDED)


@pytest.mark.parametrize("value", [-0.1, 100.1])
def test_out_of_instrument_range(value: float) -> None:
    values = [*healthy(39), value]
    values[-2] = value  # no jump, so only the range rule applies
    state = at_last(values)
    assert state == SensorState(Ne107.OUT_OF_SPECIFICATION, Rule.OUT_OF_RANGE, Effect.EXCLUDED)


def test_range_limits_themselves_are_in_range() -> None:
    assert at_last([*healthy(38), 100.0, 100.0]).rule is not Rule.OUT_OF_RANGE


def test_flatline_is_maintenance_required_and_excluded() -> None:
    values = [*healthy(10), *[42.0] * 30]
    state = at_last(values)
    assert state == SensorState(Ne107.MAINTENANCE_REQUIRED, Rule.FLATLINE, Effect.EXCLUDED)


def test_flatline_needs_a_full_window() -> None:
    assert at_last([*healthy(20), *[42.0] * 29]).rule is Rule.NONE


def test_flatline_threshold_is_point_one_percent_of_range() -> None:
    # standard deviation 0.09 (below 0.1) flags; 0.11 does not
    low = [42.0 + (0.09 if i % 2 else -0.09) for i in range(30)]
    high = [42.0 + (0.11 if i % 2 else -0.11) for i in range(30)]
    assert at_last(low).rule is Rule.FLATLINE
    assert at_last(high).rule is Rule.NONE


def test_flatline_can_be_configured_to_used() -> None:
    params = DEFAULTS.with_overrides({"flatline_used": True})
    state = at_last([*[42.0] * 30], params=params)
    assert state == SensorState(Ne107.MAINTENANCE_REQUIRED, Rule.FLATLINE, Effect.USED)


def test_flatline_guard_uses_training_standard_deviation() -> None:
    constant_in_training = SensorConfig(0.0, 100.0, 60, reference_range=100.0, training_std=0.5)
    lively_in_training = SensorConfig(0.0, 100.0, 60, reference_range=100.0, training_std=5.0)
    flat = [42.0] * 30
    assert at_last(flat, config=constant_in_training).rule is Rule.NONE  # 0.5 ≤ 1 % of 100
    assert at_last(flat, config=lively_in_training).rule is Rule.FLATLINE


def test_training_guard_uses_the_period_spread() -> None:
    """Before a model exists, the guard uses the assessed period's own spread (6.0): a
    steady signal (rod drop: 0.4 µm noise on a 1,000 µm range) is not a flatline, but a
    signal that varies over the period and then freezes still is."""
    from pmp.dataquality.service import _period_std

    rng = np.random.default_rng(1)
    wide = SensorConfig(0.0, 1000.0, 60)
    steady = samples(list(300 + rng.normal(0, 0.4, 600)))
    assert at_last(list(steady.value), config=wide).rule is Rule.FLATLINE  # no guard
    guarded = SensorConfig(0.0, 1000.0, 60, training_std=_period_std(steady))
    assert at_last(list(steady.value), config=guarded).rule is Rule.NONE
    frozen = samples([*list(300 + 40 * np.sin(np.arange(600) / 50)), *[300.0] * 30])
    guarded = SensorConfig(0.0, 1000.0, 60, training_std=_period_std(frozen))
    assert at_last(list(frozen.value), config=guarded).rule is Rule.FLATLINE


def test_spike_excludes_the_sample_for_that_cycle() -> None:
    values = [*healthy(39), 50.0 + 26.0]  # jump > 25 % of range
    values[-2] = 50.0
    state = at_last(values)
    assert state == SensorState(Ne107.MAINTENANCE_REQUIRED, Rule.SPIKE, Effect.SAMPLE_EXCLUDED)
    assert not state.usable


def test_jump_of_exactly_25_percent_is_not_a_spike() -> None:
    values = [*healthy(38), 50.0, 75.0]
    assert at_last(values).rule is Rule.NONE


def test_uncertain_quality_is_used_and_flagged() -> None:
    quality = [GOOD] * 39 + [UNCERTAIN]
    state = at_last(healthy(), quality=quality)
    assert state == SensorState(
        Ne107.MAINTENANCE_REQUIRED, Rule.UNCERTAIN_QUALITY, Effect.USED_FLAGGED
    )
    assert state.usable


def test_training_range_replaces_instrument_range() -> None:
    narrow = SensorConfig(0.0, 100.0, 60, reference_range=20.0)
    values = [*healthy(38), 50.0, 56.0]  # 6 is 30 % of 20 but only 6 % of 100
    assert at_last(values).rule is Rule.NONE
    assert at_last(values, config=narrow).rule is Rule.SPIKE


# ------------------------------------------------------------------ order


@pytest.mark.parametrize(
    ("winner", "loser", "values", "quality", "excluded", "late_s"),
    [
        (Rule.BAD_QUALITY, Rule.STALE, healthy(), [GOOD] * 39 + [BAD], False, 600),
        (Rule.STALE, Rule.MANUAL_EXCLUSION, healthy(), None, True, 600),
        (Rule.MANUAL_EXCLUSION, Rule.OUT_OF_RANGE, [*healthy(38), 150.0, 150.0], None, True, 0),
        (Rule.OUT_OF_RANGE, Rule.FLATLINE, [150.0] * 30, None, False, 0),
        (Rule.FLATLINE, Rule.UNCERTAIN_QUALITY, [42.0] * 30, [UNCERTAIN] * 30, False, 0),
        (
            Rule.SPIKE,
            Rule.UNCERTAIN_QUALITY,
            [*healthy(38), 50.0, 90.0],
            [GOOD] * 39 + [UNCERTAIN],
            False,
            0,
        ),
        (Rule.OUT_OF_RANGE, Rule.SPIKE, [*healthy(38), 50.0, 150.0], None, False, 0),
    ],
)
def test_first_matching_rule_wins(
    winner: Rule,
    loser: Rule,
    values: list[float],
    quality: list[int] | None,
    excluded: bool,
    late_s: int,
) -> None:
    at = minute(len(values) - 1) + timedelta(seconds=late_s)
    state = evaluate_sensor(samples(values, quality), CONFIG, DEFAULTS, at, excluded)
    assert state.rule is winner
    assert RULE_ORDER.index(winner) < RULE_ORDER.index(loser)


def test_rule_order_matches_ucs_table() -> None:
    assert [r.value for r in RULE_ORDER] == [
        "bad_quality",
        "stale",
        "manual_exclusion",
        "out_of_range",
        "flatline",
        "spike",
        "uncertain_quality",
        "override",  # not a UCS rule: an engineer's override to Good (UC-14 1a, plan 8.1)
        "none",
    ]


# ------------------------------------------------------------------ clearing


def test_bad_quality_clears_when_good_returns() -> None:
    q = [GOOD] * 10 + [BAD] * 5 + [GOOD] * 5
    rules = rules_over_time(healthy(20), q)
    assert rules[12] is Rule.BAD_QUALITY
    assert rules[-1] is Rule.NONE


def test_flatline_clears_when_the_signal_moves_again() -> None:
    values = [*[42.0] * 30, *healthy(40)[10:]]
    rules = rules_over_time(values)
    assert rules[29] is Rule.FLATLINE
    assert rules[-1] is Rule.NONE


def spikes_in(
    values: Sequence[float], reference_range: float | None = None, scatter: float | None = None
) -> list[int]:
    found = replace(CONFIG, reference_range=reference_range, scatter=scatter)
    codes = evaluate_rules(
        samples(values), found, DEFAULTS, to_ns([minute(i) for i in range(len(values))])
    )
    return [i for i, code in enumerate(codes) if RULE_ORDER[code] is Rule.SPIKE]


@pytest.mark.parametrize("length", [1, 2, 3])
def test_a_burst_of_bad_readings_is_set_aside_as_a_whole(length: int) -> None:
    """The first good reading after it is kept."""
    values = healthy(20)
    for i in range(10, 10 + length):
        values[i] += 40.0
    assert spikes_in(values) == list(range(10, 10 + length))


def test_a_new_level_is_accepted_after_three_samples() -> None:
    values = [v + (35.0 if i >= 20 else 0.0) for i, v in enumerate(healthy(40))]
    assert spikes_in(values) == [20, 21, 22]


def test_a_steep_ramp_is_not_a_spike() -> None:
    assert spikes_in([10.0] * 10 + [10.0 + 15 * i for i in range(1, 6)] + [85.0] * 10) == []


def test_the_reading_after_a_bad_one_is_compared_with_the_last_good_one() -> None:
    values, quality = healthy(20), [GOOD] * 20
    values[10], quality[10] = 0.0, BAD
    values[14] = 120.0  # out of range
    assert [r for r in rules_over_time(values, quality) if r is not Rule.NONE] == [
        Rule.BAD_QUALITY,
        Rule.OUT_OF_RANGE,
    ]


def test_the_normal_noise_of_a_sensor_is_never_a_spike() -> None:
    """A signal that hardly follows the load: its training range is mostly noise."""
    values = 50.0 + np.random.default_rng(3).normal(0, 1, 5000)
    spread = float(np.subtract(*np.percentile(values, [99, 1])))
    without = spikes_in(list(values), reference_range=spread)
    assert len(without) > 100
    scatter = normal_scatter(values)
    assert scatter == pytest.approx(1.0, rel=0.05)
    assert spikes_in(list(values), reference_range=spread, scatter=scatter) == []
    values[2500] += 12.0
    assert spikes_in(list(values), reference_range=spread, scatter=scatter) == [2500]


def test_scatter_ignores_slow_changes_and_spikes() -> None:
    noise = np.random.default_rng(4).normal(0, 0.5, 5000)
    ramp = np.linspace(0, 40, 5000)
    ramp[::50] += 30.0
    assert normal_scatter(noise + ramp) == pytest.approx(0.5, rel=0.1)
    assert normal_scatter(np.array([1.0])) is None


def test_the_latest_samples_are_enough_to_judge_a_moment() -> None:
    """The live cycle reads only these; training judges the whole period at once."""
    rng = np.random.default_rng(5)
    values = 50.0 + rng.normal(0, 1, 2000) + (rng.random(2000) < 0.1) * 35.0
    whole = set(spikes_in(list(values)))
    needed = replace(DEFAULTS, flatline_window=2).samples_needed
    alone = {
        i
        for i in range(needed, 2000)
        if spikes_in(list(values[i + 1 - needed : i + 1]))[-1:] == [needed - 1]
    }
    assert len(whole ^ alone - set(range(needed))) <= 4


def test_stale_clears_when_data_arrives() -> None:
    s = samples(healthy(20))
    gap = to_ns([minute(19) + timedelta(minutes=10)])
    resumed = Samples.from_rows(
        [(minute(i), 50.0 + 3.0 * np.sin(i / 3), GOOD) for i in [*range(20), 30]]
    )
    assert RULE_ORDER[evaluate_rules(s, CONFIG, DEFAULTS, gap)[0]] is Rule.STALE
    assert evaluate_sensor(resumed, CONFIG, DEFAULTS, minute(30)).rule is Rule.NONE


def test_out_of_range_clears_when_back_in_range() -> None:
    values = [*healthy(10), 101.0, 101.0, *healthy(20)[12:]]
    rules = rules_over_time(values)
    assert rules[11] is Rule.OUT_OF_RANGE
    assert rules[-1] is Rule.NONE


# ------------------------------------------------------------------ switches and parameters


def test_a_disabled_rule_is_skipped() -> None:
    params = DEFAULTS.with_overrides({"flatline": "off"})
    assert at_last([42.0] * 30, params=params).rule is Rule.NONE


def test_manual_exclusion_cannot_be_switched_off() -> None:
    with pytest.raises(DataQualityError, match="Unknown rule parameter"):
        parse_overrides({"manual_exclusion": False})


def test_thresholds_can_be_overridden() -> None:
    params = DEFAULTS.with_overrides({"spike_pct": "40"})
    values = [*healthy(38), 50.0, 80.0]  # 30 % jump
    assert at_last(values).rule is Rule.SPIKE
    assert at_last(values, params=params).rule is Rule.NONE


def test_layers_apply_global_then_role_then_tag() -> None:
    params = resolve_params(
        {"spike_pct": 30}, {"spike_pct": 35, "stale_factor": 5}, {"spike_pct": 40}
    )
    assert (params.spike_pct, params.stale_factor) == (40.0, 5.0)


def test_defaults_are_the_ucs_defaults() -> None:
    assert RuleParams() == DEFAULTS
    assert (DEFAULTS.stale_factor, DEFAULTS.flatline_window) == (3.0, 30)
    assert (DEFAULTS.flatline_std_pct, DEFAULTS.flatline_guard_pct) == (0.1, 1.0)
    assert (DEFAULTS.spike_pct, DEFAULTS.flatline_used) == (25.0, False)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"spike_pct": 0}, "greater than 0"),
        ({"spike_pct": 1_000_000}, "at most 1000"),
        ({"spike_pct": "abc"}, "must be a number"),
        ({"spike_pct": True}, "must be a number"),
        ({"spike_pct": "nan"}, "finite"),
        ({"flatline_window": 2.5}, "whole number"),
        ({"flatline_window": 1}, "whole number"),
        ({"flatline_window": 1001}, "at most 1000"),
        ({"stale": "maybe"}, "on or off"),
        ({"bogus": 1}, "Unknown rule parameter"),
    ],
)
def test_invalid_parameters_are_rejected(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(DataQualityError, match=message):
        parse_overrides(overrides)


def test_switches_accept_on_off_words() -> None:
    assert parse_overrides({"flatline": "OFF", "stale": "on", "flatline_window": "20"}) == {
        "flatline": False,
        "stale": True,
        "flatline_window": 20,
    }


def test_a_window_saved_before_it_had_a_maximum_counts_as_the_maximum() -> None:
    assert resolve_params({"flatline_window": 2_000_000_000}, {"spike_pct": 30}) == replace(
        DEFAULTS, flatline_window=1000, spike_pct=30.0
    )


def test_a_long_history_is_judged_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    values = samples([*healthy(40), *[50.0] * 30, *healthy(40)])
    cycles = to_ns([minute(i) for i in range(110)])
    whole = evaluate_rules(values, CONFIG, DEFAULTS, cycles)
    monkeypatch.setattr(domain, "STD_AT_ONCE", 200)  # six windows of 30
    assert evaluate_rules(values, CONFIG, DEFAULTS, cycles).tolist() == whole.tolist()
    assert RULE_ORDER.index(Rule.FLATLINE) in whole


@pytest.mark.parametrize("rule", ["stale", "out_of_range", "spike"])
def test_the_rules_that_set_faulty_values_aside_stay_on(rule: str) -> None:
    """PHI-001 §15: a faulty sensor is never treated as an equipment problem."""
    with pytest.raises(DataQualityError, match="cannot be switched off"):
        parse_overrides({rule: "off"})


def test_the_bad_quality_rule_cannot_be_switched_off() -> None:
    """PRD FR-ING-05: bad-quality samples are always excluded from scoring."""
    with pytest.raises(DataQualityError, match="cannot be changed"):
        parse_overrides({"bad_quality": "off"})
    assert "bad_quality" not in PARAM_NAMES
