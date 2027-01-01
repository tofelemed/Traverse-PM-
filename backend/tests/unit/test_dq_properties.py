"""Property-based tests of the data-quality rules with generated signals (ARC §12.1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
import numpy.typing as npt
from hypothesis import given, settings
from hypothesis import strategies as st

from pmp.dataquality import DEFAULTS, Ne107, Rule
from pmp.dataquality.domain import (
    RULE_ORDER,
    STATUS_OF,
    RuleParams,
    Samples,
    SensorConfig,
    evaluate_latest,
    evaluate_rules,
    evaluate_sensor,
    state_for,
    to_ns,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
CONFIG = SensorConfig(range_lo=0.0, range_hi=100.0, interval_s=60)

values = st.floats(min_value=-20.0, max_value=120.0, allow_nan=False, width=32)
qualities = st.sampled_from([0, 0, 0, 0, 1, 2])
signals = st.lists(st.tuples(values, qualities), min_size=1, max_size=80)
gaps = st.lists(st.integers(min_value=30, max_value=400), min_size=80, max_size=80)


def build(signal: list[tuple[float, int]], gap_s: list[int]) -> Samples:
    t = T0
    rows = []
    for (v, q), gap in zip(signal, gap_s, strict=False):
        t += timedelta(seconds=gap)
        rows.append((t, v, q))
    return Samples.from_rows(rows)


@settings(max_examples=200, deadline=None)
@given(signal=signals, gap_s=gaps, offset=st.integers(min_value=0, max_value=900))
def test_live_evaluation_matches_the_full_series(
    signal: list[tuple[float, int]], gap_s: list[int], offset: int
) -> None:
    """The live cycle sees only the last 30 samples; the preview sees the whole history.
    They must agree, so the preview predicts exactly what scoring will do."""
    full = build(signal, gap_s)
    at_ns = int(full.ts[-1]) + offset * 1_000_000_000
    at = datetime.fromtimestamp(at_ns / 1e9, tz=UTC)
    tail = Samples(full.ts[-30:], full.value[-30:], full.quality[-30:])
    whole = RULE_ORDER[evaluate_rules(full, CONFIG, DEFAULTS, np.array([at_ns]))[0]]
    assert evaluate_sensor(tail, CONFIG, DEFAULTS, at).rule is whole


@settings(max_examples=200, deadline=None)
@given(signal=signals, gap_s=gaps)
def test_every_cycle_has_exactly_one_consistent_status(
    signal: list[tuple[float, int]], gap_s: list[int]
) -> None:
    s = build(signal, gap_s)
    cycles = np.arange(
        int(s.ts[0]) - 60_000_000_000, int(s.ts[-1]) + 600_000_000_000, 60_000_000_000
    )
    for code in evaluate_rules(s, CONFIG, DEFAULTS, cycles):
        rule = RULE_ORDER[code]
        state = state_for(rule, DEFAULTS)
        assert state.status is STATUS_OF[rule]
        assert state.usable == (rule in (Rule.NONE, Rule.UNCERTAIN_QUALITY))


@settings(max_examples=200, deadline=None)
@given(signal=signals, gap_s=gaps)
def test_bad_quality_always_fails_the_sensor(
    signal: list[tuple[float, int]], gap_s: list[int]
) -> None:
    s = build([*signal[:-1], (signal[-1][0], 2)], gap_s)
    at = datetime.fromtimestamp(int(s.ts[-1]) / 1e9, tz=UTC)
    state = evaluate_sensor(s, CONFIG, DEFAULTS, at)
    assert state.rule is Rule.BAD_QUALITY
    assert state.status is Ne107.FAILURE


@settings(max_examples=200, deadline=None)
@given(
    phase=st.floats(min_value=0, max_value=6.3),
    amplitude=st.floats(min_value=1.0, max_value=10.0),
    level=st.floats(min_value=20.0, max_value=80.0),
)
def test_a_healthy_signal_is_always_good(phase: float, amplitude: float, level: float) -> None:
    """In range, good quality, on time, moving, and no jumps: never flagged."""
    rows = [
        (T0 + timedelta(minutes=i), level + amplitude * np.sin(phase + i / 4), 0) for i in range(60)
    ]
    s = Samples.from_rows(rows)
    cycles = to_ns([T0 + timedelta(minutes=i, seconds=30) for i in range(30, 60)])
    assert set(evaluate_rules(s, CONFIG, DEFAULTS, cycles)) == {RULE_ORDER.index(Rule.NONE)}


@settings(max_examples=100, deadline=None)
@given(level=st.floats(min_value=1.0, max_value=99.0), n=st.integers(min_value=30, max_value=60))
def test_a_constant_signal_is_always_a_flatline(level: float, n: int) -> None:
    rows = [(T0 + timedelta(minutes=i), level, 0) for i in range(n)]
    state = evaluate_sensor(
        Samples.from_rows(rows), CONFIG, DEFAULTS, T0 + timedelta(minutes=n - 1)
    )
    assert state.rule is Rule.FLATLINE


@dataclass(frozen=True)
class Table:
    ts: npt.NDArray[np.int64]
    value: npt.NDArray[np.float64]
    quality: npt.NDArray[np.int8]
    count: npt.NDArray[np.int64]


SETTINGS = (
    DEFAULTS,
    RuleParams(flatline_window=5, flatline_std_pct=5.0),
    RuleParams(flatline_window=45, spike_pct=5.0),
    RuleParams(flatline=False, uncertain_quality=False, stale_factor=1.0),
)
CONFIGS = (
    CONFIG,
    SensorConfig(0.0, 100.0, 60, reference_range=40.0, training_std=0.1, scatter=0.5),
    SensorConfig(0.0, 100.0, 120, reference_range=10.0, training_std=5.0, scatter=3.0),
)
# Mostly steady, so that flat lines and single spikes come up, not only noise.
steady = st.lists(
    st.tuples(st.sampled_from([50.0, 50.0, 50.0, 50.01, 52.0, 58.0, 90.0, 130.0]), qualities),
    max_size=60,
)


@settings(max_examples=300, deadline=None)
@given(
    sensors=st.lists(
        st.tuples(
            st.one_of(signals, steady),
            gaps,
            st.sampled_from(SETTINGS),
            st.sampled_from(CONFIGS),
            st.booleans(),
            st.booleans(),
        ),
        min_size=1,
        max_size=6,
    ),
    wait=st.integers(min_value=0, max_value=400),
)
def test_sensors_judged_together_get_what_each_gets_alone(
    sensors: list[tuple[list[tuple[float, int]], list[int], RuleParams, SensorConfig, bool, bool]],
    wait: int,
) -> None:
    """A scoring cycle judges all sensors at once. The rules for one sensor stay the
    reference, as for the preview and a re-score."""
    each = [build(signal, gap_s) for signal, gap_s, *_ in sensors]
    at_ns = max([int(s.ts[-1]) for s in each if len(s.ts)], default=int(to_ns(T0)[0]))
    at = datetime.fromtimestamp(at_ns / 1e9, tz=UTC) + timedelta(seconds=wait)
    params, configs = [s[2] for s in sensors], [s[3] for s in sensors]
    size = max(p.samples_needed for p in params)
    table = Table(
        np.zeros((len(each), size), dtype=np.int64),
        np.full((len(each), size), np.nan),
        np.zeros((len(each), size), dtype=np.int8),
        np.array([min(size, len(s.ts)) for s in each]),
    )
    for row, s in enumerate(each):
        if n := int(table.count[row]):
            table.ts[row, -n:] = s.ts[-n:]
            table.value[row, -n:] = s.value[-n:]
            table.quality[row, -n:] = s.quality[-n:]
    excluded = np.array([s[4] for s in sensors])
    overridden = np.array([s[5] for s in sensors])
    together = evaluate_latest(table, configs, params, at, excluded, overridden)
    alone = []
    for s, p, c, *flags in zip(each, params, configs, excluded, overridden, strict=True):
        n = p.samples_needed
        tail = Samples(s.ts[-n:], s.value[-n:], s.quality[-n:])
        alone.append(evaluate_sensor(tail, c, p, at, *map(bool, flags)).rule)
    assert [RULE_ORDER[code] for code in together] == alone
