"""Time-to-threshold forecasting (plan 8.3, UCS §6.8, FR-PRG-01, -02).

"Done when": a forecast on a synthetic ramp returns the analytical crossing time within 5 %.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from pmp.prognostics import (
    MIN_POINTS,
    NOT_REACHED,
    Forecast,
    ForecastError,
    ForecastView,
    Method,
    Target,
    ThresholdKind,
    TimeLeft,
    Urgency,
    UrgencyBands,
    describe,
    forecast,
    interval_text,
    median_text,
    time_left,
)

T = np.arange(-7 * 96 + 1, 1) / 96.0  # 7 days of 15-minute means, in days up to now


def noise(scale: float, seed: int = 1) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, scale, len(T))


def test_a_linear_ramp_crosses_at_the_analytical_time() -> None:
    y = 50 + 2.0 * T + noise(0.5)  # reaches 80 in 15 days
    f = forecast(T, y, 80)
    assert f.valid
    assert f.fit is not None
    assert f.fit.method is Method.LINEAR
    assert f.median_h == pytest.approx(15 * 24, rel=0.05)
    assert f.lower_h is not None
    assert f.median_h is not None
    assert f.upper_h is not None
    assert f.lower_h <= f.median_h <= f.upper_h
    assert f.urgency is Urgency.MEDIUM  # lower bound between 7 and 30 days


def drawn(f: Forecast, days: float) -> float:
    """The curve as the page draws it from the stored parameters."""
    assert f.fit is not None
    p = f.fit.params
    u = max(1 + days / p["age_days"], 0.0)
    if f.fit.method is Method.EXPONENTIAL:
        grown = np.expm1(p["rate"] * u) / np.expm1(p["rate"])
    else:
        grown = u ** p["rate"]
    return float(p["level"] + p["size"] * grown)


def test_the_drawn_curve_goes_through_the_present_value_and_the_limit() -> None:
    ramp = forecast(T, 50 + 2.0 * T + noise(0.5), 80)
    assert [drawn(ramp, d) for d in (0, 15)] == pytest.approx([50, 80], rel=0.01)
    falling = forecast(T, 50 - 2.0 * T + noise(0.5), 20)
    assert [drawn(falling, d) for d in (0, 15)] == pytest.approx([50, 20], rel=0.02)
    # Started 5 days ago, grows with the square of time and reaches 1 on day 8.
    faster = forecast(T, np.clip((T + 5) / 8, 0, None) ** 2 + noise(0.02), 1.0)
    assert faster.median_h is not None
    assert drawn(faster, 0) == pytest.approx((5 / 8) ** 2, abs=0.02)
    assert drawn(faster, faster.median_h / 24) == pytest.approx(1, abs=0.06)


def test_close_to_the_limit_the_interval_has_the_width_of_the_noise() -> None:
    """12 hours ahead the curve is known, so the errors of its level and size decide: half or
    twice those errors would give a median width of 9 or 17 hours."""
    widths, held, cases = [], 0, 120
    for seed in range(cases):
        f = forecast(T, 50 + 2.0 * T + noise(2.0, seed), 51)
        if f.lower_h is None or f.upper_h is None:  # the noise hides the trend: no forecast
            continue
        held += f.lower_h <= 12 <= f.upper_h
        widths.append(f.upper_h - f.lower_h)
    assert len(widths) > 0.75 * cases
    assert 9.5 < np.median(widths) < 13.5
    assert 0.72 < held / cases < 0.95


def test_the_trend_starts_at_the_change_not_at_the_start_of_the_window() -> None:
    y = 20 + 10 * np.clip(T + 3, 0, None) + noise(0.5)  # steady, then 10 a day for 3 days
    f = forecast(T, y, 80)  # 50 now: 3 more days, where a line through 7 days says 5
    assert f.fit is not None
    assert f.fit.params["age_days"] == pytest.approx(3, abs=0.2)
    assert f.median_h == pytest.approx(72, rel=0.1)
    assert f.urgency is Urgency.HIGH


def test_an_accelerating_change_is_fitted_as_one() -> None:
    # Started 5 days ago, grows with the square of time and reaches 1 on day 8.
    y = np.clip((T + 5) / 8, 0, None) ** 2 + noise(0.02)
    f = forecast(T, y, 1.0)
    assert f.fit is not None
    assert f.fit.method in (Method.POWER, Method.EXPONENTIAL)
    assert f.median_h == pytest.approx(72, rel=0.15)


def test_a_change_that_has_settled_is_not_urgent() -> None:
    y = 0.4 * np.clip((T + 2) / 0.25, 0, 1) + noise(0.03)  # a step two days ago, then steady
    f = forecast(T, y, 1.0)
    assert f.fit is not None
    assert f.fit.method is Method.LEVELLING
    assert f.valid
    assert f.reason == NOT_REACHED
    assert (f.median_h, f.lower_h, f.upper_h) == (None, None, None)
    assert f.urgency is Urgency.LOW


GROWTH: dict[str, Callable[[np.ndarray], np.ndarray]] = {
    "decelerating": lambda s: s**0.7,
    "linear": lambda s: s,
    "square": lambda s: s**2,
    "cube": lambda s: s**3,
    "exponential": lambda s: np.expm1(3 * s) / np.expm1(3),
    "steep": lambda s: np.expm1(5 * s) / np.expm1(5),
}


def test_the_interval_holds_the_true_time_about_as_often_as_it_says() -> None:
    """Known answers: 240 faults of six growth curves, 4 to 25 days from the change to the
    limit, seen 40 to 95 % of the way, with independent and with correlated noise."""
    rng = np.random.default_rng(2026)
    held = late = answered = 0
    for growth in GROWTH.values():
        for _ in range(40):
            life, seen = rng.uniform(4, 25), rng.uniform(0.4, 0.95)
            size, keep = rng.uniform(0.01, 0.06), rng.choice([0.0, 0.8, 0.95])
            drift = np.zeros(len(T))
            steps = rng.normal(0, size * np.sqrt(1 - keep**2), len(T))
            for i in range(1, len(T)):
                drift[i] = keep * drift[i - 1] + steps[i]
            y = growth(np.clip((T + seen * life) / life, 0, None)) + drift
            true = (1 - seen) * life * 24
            f = forecast(T, y, 1.0, direction=1)
            if not f.valid or f.lower_h is None:
                continue
            answered += 1
            held += f.lower_h <= true and (f.upper_h is None or true <= f.upper_h)
            late += f.lower_h > true
    assert answered >= 220
    assert 0.75 <= held / answered <= 0.95
    assert late / answered <= 0.12  # a forecast that is too late is the costly error


def test_a_lower_limit_is_reached_falling() -> None:
    t = T[-96 * 2 :]  # two days
    level = 5 - 2.0 * t + noise(0.05)[: len(t)]  # 5 now, falling at 2 per day
    f = forecast(t, level, 1.0, direction=-1)
    assert f.valid
    assert f.direction == -1
    assert f.median_h == pytest.approx(2 * 24, rel=0.05)  # 5 -> 1 at 2 per day
    assert f.urgency is Urgency.HIGH


def test_a_flat_trend_has_no_trend_to_threshold() -> None:
    f = forecast(T, 50 + noise(1.0), 80)
    assert not f.valid
    assert f.urgency is Urgency.NONE
    assert f.median_h is None
    assert f.reason is not None
    assert "stands out" in f.reason


def test_a_trend_moving_away_has_no_trend_to_threshold() -> None:
    f = forecast(T, 50 - 2.0 * T + noise(0.5), 80)  # falling, away from the upper limit
    assert not f.valid
    assert f.urgency is Urgency.NONE
    assert f.reason is not None
    assert "not moving towards" in f.reason


def test_already_beyond_the_threshold_and_rising_is_immediate() -> None:
    f = forecast(T, 50 + 2.0 * T + noise(0.5), 45, direction=1)
    assert f.valid
    assert f.median_h == 0
    assert f.urgency is Urgency.IMMEDIATE


def test_already_beyond_the_threshold_with_a_noisy_trend_is_still_immediate() -> None:
    f = forecast(T, 60 + noise(8.0), 45, direction=1)  # flat, very noisy, above the limit
    assert f.valid
    assert (f.median_h, f.lower_h, f.upper_h) == (0.0, 0.0, 0.0)
    assert f.urgency is Urgency.IMMEDIATE


def test_below_the_threshold_with_a_noisy_trend_has_no_trend() -> None:
    f = forecast(T, 30 + noise(8.0), 45, direction=1)
    assert not f.valid
    assert f.urgency is Urgency.NONE


def test_a_forecast_is_repeatable_with_its_seed() -> None:
    y = 50 + 2.0 * T + noise(3.0)
    assert forecast(T, y, 80) == forecast(T, y, 80)
    assert forecast(T, y, 80, seed=7).median_h != forecast(T, y, 80).median_h


def test_a_forecast_needs_a_day_of_data() -> None:
    with pytest.raises(ForecastError, match="24 h"):
        forecast(T[: MIN_POINTS - 1], (50 + 2.0 * T)[: MIN_POINTS - 1], 80)


def test_urgency_follows_the_lower_bound_and_the_bands() -> None:
    bands = UrgencyBands()
    assert [bands.classify(h) for h in (None, 24, 25, 168, 169, 720, 721)] == [
        Urgency.NONE,
        Urgency.IMMEDIATE,
        Urgency.HIGH,
        Urgency.HIGH,
        Urgency.MEDIUM,
        Urgency.MEDIUM,
        Urgency.LOW,
    ]
    assert UrgencyBands(immediate_h=48).classify(30) is Urgency.IMMEDIATE


def test_urgency_follows_the_lower_bound_beyond_the_horizon_too() -> None:
    """PHI-001 §12.2: urgency comes from the interval's lower bound."""
    y = 50 + 0.5 * T + noise(0.5)  # reaches 80 in 60 days
    f = forecast(T, y, 80)
    assert f.valid
    assert f.median_h is not None
    assert f.median_h > 720
    assert f.urgency is UrgencyBands().classify(f.lower_h)


def test_the_wording_stops_at_the_horizon() -> None:
    DASH = "\N{EN DASH}"  # noqa: N806
    assert interval_text(18, 30) == f"18{DASH}30 h"
    assert interval_text(100, 300) == f"4{DASH}13 days"
    assert interval_text(18, 900) == "18 h to beyond 30 d"
    assert interval_text(18, None) == "18 h to beyond 30 d"
    assert median_text(720) == "30 d"


AT = datetime(2026, 12, 31, 23, 45, tzinfo=UTC)


def stored(lower: float | None, median: float | None, upper: float | None) -> ForecastView:
    """A forecast of AT as it is stored."""
    passed = upper == 0
    return ForecastView(
        id=1, model_id=1, version_id=1, alert_id=1, target=Target.CORRECTED, tag_id=1,
        source_name="VI-1", threshold_kind=ThresholdKind.ALARM, threshold=450, direction=1,
        window_days=7, at=AT, method=None if passed else "linear", params={}, r2=1, points=600,
        valid=True, reason=None, median_h=median, lower_h=lower, upper_h=upper, urgency="High",
        series=[], created_at=AT, created_by=None,
    )  # fmt: skip


def test_the_hours_and_the_urgency_count_from_now() -> None:
    """A day after the forecast it still read "High, 29-38 h", with 5 h to go."""
    view = stored(28.5, 33, 38)

    def after(hours: float) -> TimeLeft:
        return time_left(view, AT + timedelta(hours=hours))

    limit = AT + timedelta(hours=28.5)
    assert after(0) == TimeLeft(Urgency.HIGH, 33, 28.5, 38, limit)
    assert after(23.5) == TimeLeft(Urgency.IMMEDIATE, 9.5, 5, 14.5, limit)
    assert after(40) == TimeLeft(Urgency.IMMEDIATE, -7, -11.5, -2, limit)  # expected by now
    assert describe(view, now=AT + timedelta(hours=23.5)).startswith("Reaches 450 in 5\u201314 h")
    assert describe(view, now=AT + timedelta(hours=40)).startswith("Was to reach 450 by now")

    beyond = stored(725, None, None)
    assert time_left(beyond, AT) == TimeLeft(Urgency.LOW, None, 725)
    sooner = time_left(beyond, AT + timedelta(hours=10))
    assert (sooner.urgency, sooner.limit_at) == (Urgency.MEDIUM, AT + timedelta(hours=725))
    passed = time_left(stored(0, 0, 0), AT + timedelta(hours=10))
    assert (passed.urgency, passed.lower_h, passed.upper_h) == (Urgency.IMMEDIATE, 0, 0)
