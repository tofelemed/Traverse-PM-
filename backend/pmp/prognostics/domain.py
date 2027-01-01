"""Time-to-threshold forecasting (UCS §6.8, FR-PRG-01, -02). Pure: no database.

A fault begins at some moment and grows from there (ISO 13381-1: prognosis starts from the
detected change, and its uncertainty is part of the result). A trend fitted to the whole
window mixes the healthy time before the change with the growth after it, and one assumed
growth curve is too sure of itself. So the value is described as

    y = level + size · g(1 + t / age)      g(0) = 0, g(1) = 1

flat until the change `age` days ago, then growing along g: a power (1 is a straight line),
an exponential, or a rise that levels off. Every pair of age and curve on a grid is fitted in
closed form, weighted by how well it explains the data (Bayesian model averaging), and
extrapolated. The answer is the weighted median crossing with the 10th and 90th percentile,
so a change that is still hard to read gives a wide interval instead of a wrong one.

Neighbouring 15-minute means are not independent. The weights and the spread use the number
of independent values the residual's autocorrelation leaves.

Times are in days relative to the forecast time (the newest point is at or before 0). A
crossing is the first time at or after 0 at which a curve reaches the threshold in the
direction of concern (up for an upper limit).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray

DRAWS = 4000
SEED = 0
MIN_POINTS = 96  # UC-11 precondition: at least 24 h of valid data, as 15-minute means
MIN_EVIDENCE = 7.5  # variance explained by the change, in units of its uncertainty
RECENT_POINTS = 4  # the last hour of 15-minute means: the level now, before any trend
MAX_LAG = 64  # 15-minute means over which the residual's autocorrelation is summed (16 h)
# An autocorrelation read from the residual of a fit is too small. 2 gives 80 % intervals
# that hold the true time for about 80 % of known growth curves (tests/unit/test_prognostics).
CORRELATION_MARGIN = 2.0
LINEAR_WITHIN = 2.0  # log-likelihood a straight line may lose to be shown as the trend

POWERS = np.linspace(0.6, 3.6, 31)
EXPONENTS = np.array([1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 8.0])  # e-folds since the change
LEVELLING = np.array([-2.0, -5.0, -12.0, -30.0])  # the change happened and has settled
# How likely each kind of growth is before the data speaks.
POWER_SHARE, EXPONENT_SHARE, LEVELLING_SHARE = 0.48, 0.48, 0.04
# Ages of the change as shares of the window: inside it, then before it began.
AGES = np.concatenate([np.geomspace(0.05, 1.0, 50), np.geomspace(1.05, 4.0, 16)])


class ForecastError(ValueError):
    pass


class Method(StrEnum):
    LINEAR = "linear"
    POWER = "power"
    EXPONENTIAL = "exponential"
    LEVELLING = "levelling"


class Urgency(StrEnum):
    IMMEDIATE = "Immediate"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"
    NONE = "None"


NOT_REACHED = "Not reached within the horizon at the current trend"


@dataclass(frozen=True)
class UrgencyBands:
    """Upper bounds in hours of the lower interval bound (UCS §6.8, configurable)."""

    immediate_h: float = 24.0
    high_h: float = 24.0 * 7
    medium_h: float = 24.0 * 30

    def classify(self, lower_h: float | None) -> Urgency:
        if lower_h is None:
            return Urgency.NONE
        if lower_h <= self.immediate_h:
            return Urgency.IMMEDIATE
        if lower_h <= self.high_h:
            return Urgency.HIGH
        if lower_h <= self.medium_h:
            return Urgency.MEDIUM
        return Urgency.LOW


def _growth(power: bool, rate: float, u: NDArray[np.float64]) -> NDArray[np.float64]:
    since = np.clip(u, 0.0, None)
    if power:
        return np.asarray(since**rate)
    return np.asarray(np.expm1(rate * since) / np.expm1(rate))


@dataclass(frozen=True)
class Fit:
    """The curve shown for a forecast: level + size · g(1 + t / age_days), t in days, with
    g(u) = u^rate, or (e^(rate·u) - 1) / (e^rate - 1) for the exponential."""

    method: Method
    params: dict[str, float]  # level, size, age_days, rate (power or e-folds)
    r2: float


@dataclass(frozen=True)
class Forecast:
    threshold: float
    direction: int  # +1: the threshold is an upper limit; -1: a lower limit
    points: int
    fit: Fit | None
    valid: bool
    reason: str | None  # why there is no trend to threshold
    median_h: float | None  # None: no crossing
    lower_h: float | None
    upper_h: float | None  # None: beyond the reach of over 10 % of the curves
    urgency: Urgency

    @property
    def passed(self) -> bool:
        """The value is at or beyond the threshold already."""
        return self.valid and self.fit is None


@dataclass(frozen=True)
class _Curves:
    """Every pair of age and growth curve, with its values at the data's times."""

    age: NDArray[np.float64]
    power: NDArray[np.bool_]
    rate: NDArray[np.float64]
    prior: NDArray[np.float64]  # log; even over the logarithm of the age and over the curves
    mean: NDArray[np.float64]
    centred: NDArray[np.float64]  # (curves, times)
    spread: NDArray[np.float64]  # sum of squares


@lru_cache(maxsize=4)
def _curves(times: bytes) -> _Curves:
    t = np.frombuffer(times, dtype=float)
    ages = AGES * max(-float(t[0]), 1e-9)
    kinds = (
        (True, POWERS, POWER_SHARE),
        (False, EXPONENTS, EXPONENT_SHARE),
        (False, LEVELLING, LEVELLING_SHARE),
    )
    shapes = [(power, float(r)) for power, rates, _ in kinds for r in rates]
    share = np.concatenate([np.full(len(rates), part / len(rates)) for _, rates, part in kinds])
    values = np.stack([_growth(power, r, 1 + t / a) for a in ages for power, r in shapes])
    mean = values.mean(axis=1)
    centred = values - mean[:, None]
    return _Curves(
        age=np.repeat(ages, len(shapes)),
        power=np.tile([power for power, _ in shapes], len(ages)),
        rate=np.tile([r for _, r in shapes], len(ages)),
        prior=np.log(np.outer(np.gradient(np.log(ages)), share)).ravel(),
        mean=mean,
        centred=centred,
        spread=np.maximum(np.sum(centred**2, axis=1), 1e-12),
    )


def _correlation_length(residual: NDArray[np.float64]) -> float:
    """How many neighbouring values count as one independent value (at least 1)."""
    n, total = len(residual), float(residual @ residual)
    length = 1.0
    for lag in range(1, min(MAX_LAG, n // 4) + 1):
        r = float(residual[lag:] @ residual[:-lag]) / total if total > 0 else 0.0
        if r < 2 / np.sqrt(n):
            break
        length += 2 * r
    return length


def _quantile(values: NDArray[np.float64], q: float) -> float | None:
    """A sample quantile that keeps infinities (no interpolation across them)."""
    found = float(np.quantile(values, q, method="inverted_cdf"))
    return None if not np.isfinite(found) else found


def level_now(values: NDArray[np.float64]) -> float:
    """The value now, before any trend: the median of the last hour."""
    return float(np.median(values[-RECENT_POINTS:]))


def forecast(
    t_days: NDArray[np.float64] | list[float],
    y: NDArray[np.float64] | list[float],
    threshold: float,
    *,
    direction: int | None = None,
    bands: UrgencyBands | None = None,
    draws: int = DRAWS,
    seed: int = SEED,
) -> Forecast:
    """UCS §6.8: the median crossing, its 80 % interval, validity and urgency. `direction`
    None: up if the threshold is above the value now, else down."""
    bands = bands or UrgencyBands()
    t = np.asarray(t_days, dtype=float)
    values = np.asarray(y, dtype=float)
    keep = np.isfinite(t) & np.isfinite(values)
    t, values = t[keep], values[keep]
    n = len(t)
    if n < MIN_POINTS:
        raise ForecastError(
            f"A forecast needs at least 24 h of valid data ({MIN_POINTS} 15-minute means); "
            f"the window has {n}"
        )
    recent = level_now(values)
    if direction is None:
        direction = 1 if threshold >= recent else -1
    if direction not in (1, -1):
        raise ForecastError("direction must be +1 (upper limit) or -1 (lower limit)")

    # Already beyond the threshold: the time left is zero whatever the trend looks like.
    if (recent - threshold) * direction >= 0:
        return Forecast(
            threshold, direction, n, None, True, None,
            0.0, 0.0, 0.0, Urgency.IMMEDIATE,
        )  # fmt: skip

    def no_trend(reason: str) -> Forecast:
        return Forecast(
            threshold, direction, n, None, False, f"No trend to threshold: {reason}",
            None, None, None, Urgency.NONE,
        )  # fmt: skip

    curves = _curves(t.tobytes())
    level = float(values.mean())
    centred = (values - level) * direction  # upwards is towards the threshold
    total = float(centred @ centred)
    cross = curves.centred @ centred
    size = cross / curves.spread
    explained = cross**2 / curves.spread
    best = int(np.argmax(explained))
    residual = centred - size[best] * curves.centred[best]
    length = _correlation_length(residual) * CORRELATION_MARGIN
    noise = float(residual @ residual) / max(n - 4 * length, n / 4)
    # A noiseless series would weigh one curve only; rounding is never that exact.
    noise = max(noise, 1e-9 * total / n)
    if total <= 0 or explained[best] < MIN_EVIDENCE * noise * length:
        return no_trend("no change in the window stands out from the usual variation")
    if size[best] <= 0:
        return no_trend("the value is not moving towards the threshold")

    towards = size > 0
    independent = max(n / length, 8.0)
    misfit = np.maximum(total - explained, 1e-9 * total)
    likelihood = np.where(towards, -0.5 * independent * np.log(misfit / misfit[best]), -np.inf)
    log_weight = likelihood + curves.prior - 0.5 * np.log(curves.spread / n)
    weight = np.exp(log_weight - log_weight.max())
    weight /= weight.sum()

    # Draws of curve, level and size; the level and size errors are independent because the
    # curves are centred.
    rng = np.random.default_rng(seed)
    even = (np.arange(draws) + 0.5) / draws
    pick = np.minimum(np.searchsorted(np.cumsum(weight), even), len(weight) - 1)
    error = np.sqrt(noise * length)
    sizes = size[pick] + error / np.sqrt(curves.spread[pick]) * rng.standard_normal(draws)
    levels = error / np.sqrt(n) * rng.standard_normal(draws) - sizes * curves.mean[pick]
    limit = (threshold - level) * direction
    hours = 24 * _crossing_days(curves, pick, sizes, limit - levels)
    median, lower, upper = (_quantile(hours, q) for q in (0.5, 0.1, 0.9))

    shown = _shown(curves, likelihood, size, limit, lower, upper, best)
    fit = Fit(
        _method(curves, shown),
        {
            "level": level - float(direction * size[shown] * curves.mean[shown]),
            "size": float(direction * size[shown]),
            "age_days": float(curves.age[shown]),
            "rate": float(curves.rate[shown]),
        },
        1.0 - float(misfit[shown]) / total,
    )
    urgency = Urgency.LOW if lower is None else bands.classify(lower)
    # A valid trend towards the threshold that most curves never complete is beyond any
    # horizon (PHI-001 §12.2); its urgency still comes from the lower bound.
    reason = NOT_REACHED if median is None else None
    return Forecast(threshold, direction, n, fit, True, reason, median, lower, upper, urgency)


def _crossing_days(
    curves: _Curves,
    pick: NDArray[np.intp],
    size: NDArray[np.float64],
    rise: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Days until each curve has risen by `rise`; 0 if it already has, inf if never."""
    age, power, rate = curves.age[pick], curves.power[pick], curves.rate[pick]
    with np.errstate(all="ignore"):
        ratio = rise / size
        u = np.where(power, ratio ** (1 / rate), np.log1p(ratio * np.expm1(rate)) / rate)
        days = np.where(ratio > 0, (u - 1) * age, 0.0)
    days = np.where(size > 0, np.nan_to_num(days, nan=np.inf, posinf=np.inf), np.inf)
    return np.asarray(np.maximum(days, 0.0))


def _method(curves: _Curves, i: int) -> Method:
    if not curves.power[i]:
        return Method.EXPONENTIAL if curves.rate[i] > 0 else Method.LEVELLING
    return Method.LINEAR if np.isclose(curves.rate[i], 1.0) else Method.POWER


def _shown(
    curves: _Curves,
    likelihood: NDArray[np.float64],
    size: NDArray[np.float64],
    limit: float,
    lower: float | None,
    upper: float | None,
    best: int,
) -> int:
    """The one curve to draw: a straight line if it explains the data about as well as the
    best curve and crosses inside the interval, else the best curve."""
    line = curves.power & np.isclose(curves.rate, 1.0)
    straight = int(np.argmax(np.where(line, likelihood, -np.inf)))
    if likelihood[straight] < likelihood[best] - LINEAR_WITHIN:
        return best
    pick = np.array([straight])
    rise = limit + size[pick] * curves.mean[pick]
    hours = 24 * float(_crossing_days(curves, pick, size[pick], rise)[0])
    inside = (lower or 0.0) <= hours <= (np.inf if upper is None else upper)
    return straight if inside else best
