"""Sensor data-quality rules (UCS §6.1, FR-DQ-01 to -03). Pure logic, no database.

Rules are evaluated per sensor on every scoring cycle, before prediction. The first
matching rule, in the order of the UCS §6.1 table, sets the NAMUR NE 107 status:

    1 Bad source quality     Failure               excluded
    2 Stale                  Failure               excluded
    3 Manual exclusion       Function check        excluded
    4 Out of instrument range Out of specification excluded
    5 Flatline               Maintenance required  excluded (configurable to "used")
    6 Spike                  Maintenance required  sample excluded for that cycle
    7 Uncertain quality      Maintenance required  used, flagged
    8 None of the above      Good                  used

The same evaluator serves the live cycle (one cycle time) and the 30-day preview (one
cycle time per minute), so the two can never disagree.

Flatline and spike thresholds are percentages of the sensor's training range
(P99 - P1, UCS §6.2). Until a model is deployed there is no training range, so the
caller passes the instrument range instead and the flatline guard (training standard
deviation above 1 % of range) is skipped (implementation plan, decision for 2.1).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

from pmp.core import Event

# Quality codes as stored in sample.quality (0 Good, 1 Uncertain, 2 Bad).
_UNCERTAIN = 1
QUALITY_BAD = 2
_BAD = QUALITY_BAD

MIN_COVERAGE = 0.70  # UCS §6.1 model coverage rule
SPIKE_NEIGHBOURS = 5  # a value is a spike against the median of this many before it
SPIKE_SCATTER = 6.0  # and only beyond this many times the signal's normal scatter
MAX_SPIKE_PCT = 1000.0
# Every cycle reads that many samples of the sensor: sixteen hours of one a minute.
MAX_FLATLINE_WINDOW = 1000
STD_AT_ONCE = 4_000_000  # numbers, of 8 bytes
MIN_SAMPLES = 12  # what the spike rule needs to have recovered from an earlier step
PREVIEW_WARN_SHARE = 0.20  # UC-04 3a


class DataQualityError(ValueError):
    """Invalid rule parameters or scope."""


class Ne107(StrEnum):
    """NAMUR NE 107 sensor status categories (FR-DQ-02)."""

    GOOD = "Good"
    FAILURE = "Failure"
    FUNCTION_CHECK = "Function check"
    OUT_OF_SPECIFICATION = "Out of specification"
    MAINTENANCE_REQUIRED = "Maintenance required"


class Rule(StrEnum):
    """The rule that set a sensor's status, in evaluation order."""

    BAD_QUALITY = "bad_quality"
    STALE = "stale"
    MANUAL_EXCLUSION = "manual_exclusion"
    OUT_OF_RANGE = "out_of_range"
    FLATLINE = "flatline"
    SPIKE = "spike"
    UNCERTAIN_QUALITY = "uncertain_quality"
    OVERRIDE = "override"  # an engineer forced Good, with reason and expiry (UC-14 1a)
    NONE = "none"


class Effect(StrEnum):
    """What scoring does with the sensor this cycle."""

    USED = "used"
    USED_FLAGGED = "used_flagged"
    EXCLUDED = "excluded"
    SAMPLE_EXCLUDED = "sample_excluded"

    @property
    def usable(self) -> bool:
        return self in (Effect.USED, Effect.USED_FLAGGED)


RULE_ORDER: tuple[Rule, ...] = tuple(Rule)

STATUS_OF: Mapping[Rule, Ne107] = {
    Rule.BAD_QUALITY: Ne107.FAILURE,
    Rule.STALE: Ne107.FAILURE,
    Rule.MANUAL_EXCLUSION: Ne107.FUNCTION_CHECK,
    Rule.OUT_OF_RANGE: Ne107.OUT_OF_SPECIFICATION,
    Rule.FLATLINE: Ne107.MAINTENANCE_REQUIRED,
    Rule.SPIKE: Ne107.MAINTENANCE_REQUIRED,
    Rule.UNCERTAIN_QUALITY: Ne107.MAINTENANCE_REQUIRED,
    Rule.OVERRIDE: Ne107.GOOD,
    Rule.NONE: Ne107.GOOD,
}

# An override forces Good over a flatline only, for a sensor that is genuinely constant, with
# a reason and an end time (PHI-001 §15: a faulty sensor is never treated as an equipment
# problem). Bad, stale, out-of-range and spiking samples are always set aside, and a manual
# exclusion is ended, not overridden.
OVERRIDABLE: frozenset[Rule] = frozenset({Rule.FLATLINE, Rule.NONE})
# The rules that set a faulty value aside cannot be switched off (PHI-001 §15).
ALWAYS_ON = ("stale", "out_of_range", "spike")


# ------------------------------------------------------------------ parameters


@dataclass(frozen=True)
class RuleParams:
    """Thresholds and on/off switches. Defaults are the UCS §6.1 defaults.

    Percentages are of the sensor's reference range (training range once a model is
    deployed, instrument range before). Bad source quality, staleness, out-of-range,
    spikes and manual exclusion cannot be switched off (PHI-001 §15, PRD FR-ING-05): only
    their thresholds change. A sensor with no sample at all is always reported Stale.
    """

    stale: bool = True
    stale_factor: float = 3.0  # times the expected sampling interval
    out_of_range: bool = True
    flatline: bool = True
    flatline_window: int = 30  # samples
    flatline_std_pct: float = 0.1  # % of range
    flatline_guard_pct: float = 1.0  # % of range (training standard deviation)
    flatline_used: bool = False  # True: flatlined sensors stay in scoring
    spike: bool = True
    spike_pct: float = 25.0  # % of range, against the samples before it
    uncertain_quality: bool = True

    @property
    def samples_needed(self) -> int:
        """The latest samples from which the rules can judge one moment."""
        return max(self.flatline_window, MIN_SAMPLES)

    def with_overrides(self, overrides: Mapping[str, Any]) -> RuleParams:
        return replace(self, **parse_overrides(overrides))

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULTS = RuleParams()
PARAM_NAMES: tuple[str, ...] = tuple(f.name for f in fields(RuleParams))
_BOOL_PARAMS = frozenset(f.name for f in fields(RuleParams) if f.type in ("bool", bool))
_INT_PARAMS = frozenset({"flatline_window"})
_TRUE = {"true", "on", "yes", "1"}
_FALSE = {"false", "off", "no", "0"}


def parse_overrides(overrides: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a partial set of parameters; strings like 'off' or '30' are accepted."""
    parsed: dict[str, Any] = {}
    for name, raw in overrides.items():
        if name == "bad_quality":
            raise DataQualityError(
                "The bad-quality rule cannot be changed: bad samples are always excluded "
                "from scoring (FR-ING-05)"
            )
        if name not in PARAM_NAMES:
            raise DataQualityError(
                f"Unknown rule parameter {name!r}; known: {', '.join(PARAM_NAMES)}"
            )
        if name in _BOOL_PARAMS:
            parsed[name] = _parse_bool(name, raw)
            if name in ALWAYS_ON and not parsed[name]:
                raise DataQualityError(
                    f"The {name.replace('_', '-')} rule cannot be switched off: it sets a "
                    "faulty value aside, so it is never read as an equipment problem. "
                    "Its threshold can be changed."
                    if name != "stale"
                    else "The stale rule cannot be switched off: a sensor that stops "
                    "reporting is never scored on an old value. Its factor can "
                    "be changed."
                )
        elif name in _INT_PARAMS:
            value = _parse_number(name, raw)
            if value != int(value) or value < 2:
                raise DataQualityError(f"{name} must be a whole number of at least 2")
            if value > MAX_FLATLINE_WINDOW:
                raise DataQualityError(f"{name} must be at most {MAX_FLATLINE_WINDOW} samples")
            parsed[name] = int(value)
        else:
            value = _parse_number(name, raw)
            if value <= 0:
                raise DataQualityError(f"{name} must be greater than 0")
            if name == "spike_pct" and value > MAX_SPIKE_PCT:
                raise DataQualityError(f"{name} must be at most {MAX_SPIKE_PCT:g}")
            parsed[name] = value
    return parsed


def _parse_bool(name: str, raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in _TRUE | _FALSE:
        return raw.strip().lower() in _TRUE
    raise DataQualityError(f"{name} must be on or off")


def _parse_number(name: str, raw: Any) -> float:
    if isinstance(raw, bool):
        raise DataQualityError(f"{name} must be a number")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise DataQualityError(f"{name} must be a number") from None
    if not np.isfinite(value):
        raise DataQualityError(f"{name} must be a finite number")
    return value


def resolve_params(*layers: Mapping[str, Any]) -> RuleParams:
    """Defaults, then each override layer in turn (global, role, tag). A window saved before
    it had a maximum counts as the maximum."""
    params = DEFAULTS
    for layer in layers:
        window = layer.get("flatline_window")
        if isinstance(window, int) and window > MAX_FLATLINE_WINDOW:
            layer = {**layer, "flatline_window": MAX_FLATLINE_WINDOW}
        params = params.with_overrides(layer)
    return params


# ------------------------------------------------------------------ sensor and result


@dataclass(frozen=True)
class SensorConfig:
    """What the rules need to know about one sensor."""

    range_lo: float
    range_hi: float
    interval_s: int
    reference_range: float | None = None  # training range; None → instrument range
    training_std: float | None = None  # None → flatline guard skipped
    scatter: float | None = None  # normal difference between neighbouring samples (sigma)

    @property
    def range(self) -> float:
        if self.reference_range is not None and self.reference_range > 0:
            return self.reference_range
        return self.range_hi - self.range_lo


@dataclass(frozen=True)
class SensorState:
    status: Ne107
    rule: Rule
    effect: Effect

    @property
    def usable(self) -> bool:
        return self.effect.usable


def state_for(rule: Rule, params: RuleParams) -> SensorState:
    if rule is Rule.FLATLINE:
        effect = Effect.USED if params.flatline_used else Effect.EXCLUDED
    elif rule is Rule.SPIKE:
        effect = Effect.SAMPLE_EXCLUDED
    elif rule is Rule.UNCERTAIN_QUALITY:
        effect = Effect.USED_FLAGGED
    elif rule in (Rule.NONE, Rule.OVERRIDE):
        effect = Effect.USED
    else:
        effect = Effect.EXCLUDED
    return SensorState(STATUS_OF[rule], rule, effect)


@dataclass(frozen=True)
class Samples:
    """One sensor's samples, oldest first: timestamps as int64 ns, values, quality codes."""

    ts: npt.NDArray[np.int64]
    value: npt.NDArray[np.float64]
    quality: npt.NDArray[np.int8]

    @classmethod
    def from_rows(cls, rows: Sequence[tuple[datetime, float, int]]) -> Samples:
        if not rows:
            return cls.empty()
        return cls(
            ts=_epoch_ns([r[0] for r in rows]),
            value=np.asarray([r[1] for r in rows], dtype=np.float64),
            quality=np.asarray([int(r[2]) for r in rows], dtype=np.int8),
        )

    @classmethod
    def empty(cls) -> Samples:
        return cls(
            np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64), np.empty(0, dtype=np.int8)
        )


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)
_NS = 1_000_000_000


def _epoch_ns(moments: Sequence[datetime]) -> npt.NDArray[np.int64]:
    """Nanoseconds since the Unix epoch (UTC), exact to the microsecond; naive times are
    taken as UTC. Plain integer arithmetic: the scoring cycle converts thousands of
    short lists, where building pandas indexes would dominate the cycle time."""
    out = np.empty(len(moments), dtype=np.int64)
    for i, moment in enumerate(moments):
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        out[i] = (moment - _EPOCH) // _MICROSECOND * 1000
    return out


def to_ns(moments: Sequence[datetime] | datetime) -> npt.NDArray[np.int64]:
    return _epoch_ns([moments] if isinstance(moments, datetime) else list(moments))


def moment_of(ns: int) -> datetime:
    return _EPOCH + timedelta(microseconds=ns // 1000)


# ------------------------------------------------------------------ evaluation


def evaluate_rules(
    samples: Samples,
    config: SensorConfig,
    params: RuleParams,
    cycle_ns: npt.NDArray[np.int64],
    excluded: npt.NDArray[np.bool_] | None = None,
    overridden: npt.NDArray[np.bool_] | None = None,
) -> npt.NDArray[np.int8]:
    """The rule that sets the status at each cycle time, as an index into RULE_ORDER.

    Each cycle uses the latest sample at or before the cycle time (sample-and-hold, UCS
    §6.2). `excluded` marks cycles with an active manual exclusion, `overridden` cycles
    with an active override to Good (UC-14 1a; see OVERRIDABLE).
    """
    return _overrule(_evaluate(samples, config, params, cycle_ns, excluded), overridden)


def _overrule(
    codes: npt.NDArray[np.integer[Any]], overridden: npt.NDArray[np.bool_] | None
) -> npt.NDArray[np.int8]:
    if overridden is not None and overridden.any():
        allowed = np.array([rule in OVERRIDABLE for rule in RULE_ORDER])
        codes = np.where(overridden & allowed[codes], RULE_ORDER.index(Rule.OVERRIDE), codes)
    return codes.astype(np.int8)


def _evaluate(
    samples: Samples,
    config: SensorConfig,
    params: RuleParams,
    cycle_ns: npt.NDArray[np.int64],
    excluded: npt.NDArray[np.bool_] | None,
) -> npt.NDArray[np.int8]:
    n = len(cycle_ns)
    if excluded is None:
        excluded = np.zeros(n, dtype=bool)
    idx = np.searchsorted(samples.ts, cycle_ns, side="right") - 1
    has = idx >= 0
    safe = np.where(has, idx, 0)
    if len(samples.ts) == 0:
        return np.full(n, RULE_ORDER.index(Rule.STALE), dtype=np.int8)

    quality = samples.quality[safe]
    value = samples.value[safe]
    age_ns = cycle_ns - samples.ts[safe]
    width = config.range

    no_data = ~has
    bad = has & (quality == _BAD)
    stale = has & (age_ns > params.stale_factor * config.interval_s * _NS)
    out = has & ((value < config.range_lo) | (value > config.range_hi))

    rolling_std = _rolling_std(samples.value, params.flatline_window)
    guard_ok = (
        config.training_std is None or config.training_std > params.flatline_guard_pct / 100 * width
    )
    flat_at_sample = np.nan_to_num(rolling_std, nan=np.inf) < params.flatline_std_pct / 100 * width
    flat = has & flat_at_sample[safe] & guard_ok

    spike = has & _spikes(samples, config, params)[safe]
    uncertain = has & (quality == _UNCERTAIN)

    conditions = [
        bad,
        no_data | (stale & params.stale),
        excluded,
        out & params.out_of_range,
        flat & params.flatline,
        spike & params.spike,
        uncertain & params.uncertain_quality,
    ]
    choices = list(range(len(conditions)))
    return np.select(conditions, choices, default=RULE_ORDER.index(Rule.NONE)).astype(np.int8)


def _rolling_std(values: npt.NDArray[np.float64], window: int) -> npt.NDArray[np.float64]:
    """The std of each `window` samples, at the last of them; no number before there are so
    many. In parts, because numpy copies every window to work it out."""
    found = np.full(len(values), np.nan)
    if len(values) >= window:
        windows = np.lib.stride_tricks.sliding_window_view(values, window)
        part = max(1, STD_AT_ONCE // window)
        for at in range(0, len(windows), part):
            found[window - 1 + at :][:part] = windows[at : at + part].std(axis=1)
    return found


def normal_scatter(values: npt.NDArray[np.float64]) -> float | None:
    """The noise of a signal (sigma), from the differences between neighbouring samples:
    slow changes hardly count, and the median ignores spikes and steps."""
    if len(values) < 2:
        return None
    return float(1.4826 * np.median(np.abs(np.diff(values))) / np.sqrt(2))


def _spikes(samples: Samples, config: SensorConfig, params: RuleParams) -> npt.NDArray[np.bool_]:
    """The samples that are spikes: further than the limit both from the last accepted value
    and from the median of the values before it. So a burst of bad readings is set aside as a
    whole and the good reading after it is kept, a steep ramp passes, and a new level is
    accepted once it makes up most of the values before (three samples).

    Bad and out-of-range samples have rules of their own and are not compared with."""
    limit = max(params.spike_pct / 100 * config.range, SPIKE_SCATTER * (config.scatter or 0.0))
    found = np.zeros(len(samples.value), dtype=bool)
    sound = np.flatnonzero(
        (samples.quality != _BAD)
        & (samples.value >= config.range_lo)
        & (samples.value <= config.range_hi)
    )
    values = samples.value[sound]
    at = 0
    for jump in np.flatnonzero(np.abs(np.diff(values)) > limit) + 1:
        if jump < at:
            continue
        at, accepted = int(jump), values[jump - 1]
        while at < len(values):
            before = np.median(values[max(0, at - SPIKE_NEIGHBOURS) : at])
            if min(abs(values[at] - accepted), abs(values[at] - before)) <= limit:
                break
            found[sound[at]] = True
            at += 1
        at += 1  # `at` was accepted: only a later jump can start another spike
    return found


def evaluate_sensor(
    samples: Samples,
    config: SensorConfig,
    params: RuleParams,
    at: datetime,
    excluded: bool = False,
    overridden: bool = False,
) -> SensorState:
    """The sensor's status at one cycle time (the live scoring cycle)."""
    code = evaluate_rules(
        samples, config, params, to_ns(at), np.array([excluded]), np.array([overridden])
    )[0]
    return state_for(RULE_ORDER[int(code)], params)


class SideBySide(Protocol):
    """The latest samples of many sensors: a row each, the newest sample in the last column.
    Where a sensor has fewer samples than there are columns, the first hold no number."""

    @property
    def ts(self) -> npt.NDArray[np.int64]: ...
    @property
    def value(self) -> npt.NDArray[np.float64]: ...
    @property
    def quality(self) -> npt.NDArray[np.int8]: ...
    @property
    def count(self) -> npt.NDArray[np.int64]: ...


def evaluate_latest(
    samples: SideBySide,
    configs: Sequence[SensorConfig],
    params: Sequence[RuleParams],
    at: datetime,
    excluded: npt.NDArray[np.bool_],
    overridden: npt.NDArray[np.bool_],
) -> npt.NDArray[np.int8]:
    """What `evaluate_rules` says of each sensor at one cycle time, for many sensors at once: a
    scoring cycle judges thousands. All samples are from before `at`.

    The two must agree (test_dq_properties.py). Only a sensor with a jump, a bad or an
    out-of-range sample among its latest ones is looked at by itself, for spikes."""
    size = samples.value.shape[1]
    column = np.arange(size)
    needed = np.array([p.samples_needed for p in params], dtype=np.int64)
    count = np.minimum(samples.count, needed)
    there = column >= size - count[:, None]
    value = np.where(there, samples.value, np.nan)
    quality = samples.quality
    last, last_quality = value[:, -1], quality[:, -1]

    low = np.array([c.range_lo for c in configs])
    high = np.array([c.range_hi for c in configs])
    width = np.array([c.range for c in configs])
    hold_ns = np.array(
        [p.stale_factor * c.interval_s * _NS for p, c in zip(params, configs, strict=True)]
    )
    stale = to_ns(at)[0] - samples.ts[:, -1] > hold_ns
    out = (last < low) | (last > high)

    spread = np.full(len(value), np.inf)
    windows = np.array([p.flatline_window for p in params])
    for window in np.unique(windows):
        rows = np.flatnonzero((windows == window) & (count >= window))
        if len(rows):
            spread[rows] = value[rows, -window:].std(axis=1)
    flat = spread < np.array([p.flatline_std_pct for p in params]) / 100 * width
    guard = np.array([p.flatline_guard_pct for p in params]) / 100 * width
    training_std = np.array([np.inf if c.training_std is None else c.training_std for c in configs])
    flat &= training_std > guard

    limit = np.maximum(
        np.array([p.spike_pct for p in params]) / 100 * width,
        SPIKE_SCATTER * np.array([c.scatter or 0.0 for c in configs]),
    )
    sound = (quality != _BAD) & (value >= low[:, None]) & (value <= high[:, None])
    jumps = np.abs(np.diff(value, axis=1)) > limit[:, None]
    spike = np.zeros(len(value), dtype=bool)
    for row in np.flatnonzero(jumps.any(axis=1) | (there & ~sound).any(axis=1)).tolist():
        own = slice(size - int(count[row]), None)
        if count[row]:
            one = Samples(samples.ts[row, own], value[row, own], quality[row, own])
            spike[row] = _spikes(one, configs[row], params[row])[-1]

    codes = np.select(
        [
            count == 0,
            last_quality == _BAD,
            stale & np.array([p.stale for p in params]),
            excluded,
            out & np.array([p.out_of_range for p in params]),
            flat & np.array([p.flatline for p in params]),
            spike & np.array([p.spike for p in params]),
            (last_quality == _UNCERTAIN) & np.array([p.uncertain_quality for p in params]),
        ],
        [RULE_ORDER.index(Rule.STALE), *range(7)],
        default=RULE_ORDER.index(Rule.NONE),
    )
    return _overrule(codes, overridden)


# ------------------------------------------------------------------ coverage


@dataclass(frozen=True)
class Coverage:
    usable: int
    total: int
    missing_required: tuple[int, ...]

    @property
    def share(self) -> float:
        return self.usable / self.total if self.total else 0.0

    @property
    def scoreable(self) -> bool:
        """UCS §6.1: at least 70 % of sensors usable and every required sensor usable."""
        return self.total > 0 and self.share >= MIN_COVERAGE and not self.missing_required


def coverage(states: Mapping[int, SensorState], required: Collection[int] = ()) -> Coverage:
    """Model coverage over its sensors (tag ID → state)."""
    missing = tuple(sorted(t for t in required if t not in states or not states[t].usable))
    usable = sum(1 for s in states.values() if s.usable)
    return Coverage(usable=usable, total=len(states), missing_required=missing)


# ------------------------------------------------------------------ events


@dataclass(frozen=True, kw_only=True)
class SensorStatusChanged(Event):
    """Published when a sensor's NE 107 status or the rule that set it changes."""

    tag_id: int
    previous: Ne107 | None
    status: Ne107
    rule: Rule
