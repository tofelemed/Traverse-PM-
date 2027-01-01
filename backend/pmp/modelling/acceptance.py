"""Acceptance of a version for deployment (PHI-001 §7.6).

At most one estimated false alert per model-week on the hold-out, counted with the limits
and the rules the version is deployed with, the DI rule and every sensor |z| rule: the
hold-out is normal operation, so every alert a rule raises on it is a false alert. A
hold-out shorter than a week gives an uncertain estimate, which is stated but does not
block.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.modelling.artefacts import ArtefactError, read_validation
from pmp.modelling.definitions import ModelError
from pmp.modelling.models import ModelSensor, ModelVersion
from pmp.modelling.training import TrainingResult
from pmp.modelling.validation import (
    CLEAR_CYCLES,
    DEADBAND,
    MAX_FALSE_PER_WEEK,
    MIN_CERTAIN_DAYS,
    PERSISTENCE_M,
    PERSISTENCE_N,
    WEEK_S,
    acceptance_text,
    count_alerts,
)
from pmp.registry import get_tags


@dataclass(frozen=True)
class RuleShape:
    """A rule a version is deployed with: the DI rule (tag_id None) or a sensor |z| rule."""

    warning: float
    persistence_n: int
    persistence_m: int
    deadband: float
    clear_cycles: int
    tag_id: int | None = None


@dataclass(frozen=True)
class RuleCount:
    """What one rule raised on the hold-out."""

    tag_id: int | None  # None: the DI rule
    warning: float
    alerts: int
    per_week: float


@dataclass(frozen=True)
class FalseAlertEstimate:
    per_week: float
    holdout_days: float
    with_deployed_limits: bool  # False: the proposed limits (version trained before 0026)
    rules: tuple[RuleCount, ...] = ()  # one per rule, in the order given

    @property
    def accepted(self) -> bool:
        return self.per_week <= MAX_FALSE_PER_WEEK

    @property
    def uncertain(self) -> bool:
        return self.holdout_days < MIN_CERTAIN_DAYS


def _count(series: npt.NDArray[np.float64], rule: RuleShape, warning: float | None = None) -> int:
    return count_alerts(
        series,
        rule.warning if warning is None else warning,
        persistence_n=rule.persistence_n,
        persistence_m=rule.persistence_m,
        deadband=rule.deadband,
        clear_cycles=rule.clear_cycles,
    )


@dataclass(frozen=True)
class _Holdout:
    di: npt.NDArray[np.float64]
    z: dict[int, npt.NDArray[np.float64]]  # |z| per sensor tag id
    weeks: float
    days: float

    def series(self, rule: RuleShape) -> npt.NDArray[np.float64] | None:
        """What the rule is judged on; None: a sensor the hold-out does not hold."""
        return self.di if rule.tag_id is None else self.z.get(rule.tag_id)


def _array(values: Sequence[float | None]) -> npt.NDArray[np.float64]:
    return np.array([math.nan if v is None else float(v) for v in values], dtype=np.float64)


def _holdout(session: Session, version_id: int) -> _Holdout | FalseAlertEstimate:
    """The version's hold-out, or for a version trained before the hold-out was kept, the
    estimate its validation report made with the proposed limits."""
    row = session.get(ModelVersion, version_id)
    if row is None or row.artefact_path is None or row.artefact_sha256 is None:
        raise ModelError("Only a trained version can be deployed")
    cycle_s = int((row.params or {}).get("cycle_s", 60))
    try:
        validation = read_validation(Path(row.artefact_path), row.artefact_sha256)
    except ArtefactError as error:
        raise ModelError(f"Cannot check the version's hold-out: {error}") from None
    series = validation.get("holdout_di")
    if series is None:  # trained before the hold-out DI was kept
        report = validation.get("report") or {}
        cycles = int(validation.get("cycles") or 0)
        return FalseAlertEstimate(
            per_week=float(report.get("alerts_per_week", 0.0)),
            holdout_days=round(cycles * cycle_s / 86_400, 2),
            with_deployed_limits=False,
        )
    by_name = validation.get("holdout_z") or {}
    tag_ids = session.scalars(
        select(ModelSensor.tag_id).where(ModelSensor.version_id == version_id)
    ).all()
    z = {
        t.id: _array(by_name[t.source_name])
        for t in get_tags(session, tag_ids)
        if t.source_name in by_name
    }
    return _Holdout(
        di=_array(series),
        z=z,
        weeks=len(series) * cycle_s / WEEK_S,
        days=round(len(series) * cycle_s / 86_400, 2),
    )


def _estimate(
    holdout: _Holdout, rules: Sequence[RuleShape], warnings: Sequence[float]
) -> FalseAlertEstimate:
    counts = []
    for rule, warning in zip(rules, warnings, strict=True):
        series = holdout.series(rule)
        alerts = 0 if series is None else _count(series, rule, warning)
        counts.append(RuleCount(rule.tag_id, warning, alerts, _per_week(alerts, holdout.weeks)))
    return FalseAlertEstimate(
        per_week=_per_week(sum(c.alerts for c in counts), holdout.weeks),
        holdout_days=holdout.days,
        with_deployed_limits=True,
        rules=tuple(counts),
    )


def _per_week(alerts: int, weeks: float) -> float:
    return round(alerts / weeks, 2) if weeks > 0 else 0.0


def estimate_false_alerts(
    session: Session, version_id: int, rules: Sequence[RuleShape]
) -> FalseAlertEstimate:
    """The false alerts the rules raise on the version's hold-out, in all and per rule.
    The one estimate behind the validation report, the limits screen and the deploy
    check (PHI-001 §7.6)."""
    holdout = _holdout(session, version_id)
    if isinstance(holdout, FalseAlertEstimate):
        return holdout
    return _estimate(holdout, rules, [r.warning for r in rules])


def count_on(
    di: Sequence[float],
    z: Mapping[int, Sequence[float]],
    rules: Sequence[RuleShape],
    days: float,
) -> FalseAlertEstimate:
    """The alerts the rules raise on a series other than the hold-out, such as the scores a
    version made in shadow: DI and |z| per sensor tag id, over `days` of scored cycles."""
    series = _Holdout(
        di=np.asarray(di, dtype=np.float64),
        z={t: np.asarray(v, dtype=np.float64) for t, v in z.items()},
        weeks=days / 7,
        days=round(days, 2),
    )
    return _estimate(series, rules, [r.warning for r in rules])


# Suggest limits: each rule's warning is tried on steps of 5 % above where it starts, up to
# 20 times it, each step rounded up to three significant figures.
STEP, CEILING = 1.05, 20.0


@dataclass(frozen=True)
class LimitSuggestion:
    warnings: tuple[float, ...]  # one per rule, never below where it started
    before: FalseAlertEstimate
    after: FalseAlertEstimate

    @property
    def met(self) -> bool:
        return self.after.accepted


def up_to_three_figures(value: float) -> float:
    """Limits are typed and read by people: 184, not 183.918. Never below the value."""
    if value <= 0:
        return value
    step = 10.0 ** (math.floor(math.log10(value)) - 2)
    return round(math.ceil(value / step - 1e-9) * step, 10)


def _steps(start: float) -> list[float]:
    found, value = [start], start
    while value < start * CEILING:
        value *= STEP
        rounded = up_to_three_figures(value)
        if rounded > found[-1]:
            found.append(rounded)
    return found


def suggest_limits(
    session: Session, version_id: int, rules: Sequence[RuleShape]
) -> LimitSuggestion:
    """The smallest raises of the rules' warning limits that bring the hold-out estimate
    to at most one false alert per model-week (PHI-001 §7.6). Rules start where they are
    (the proposed limits, or the engineer's); none is lowered. Each step raises the rule
    that removes the most alerts for the least raise, so quiet rules keep their limits and
    the noisy ones carry the change."""
    holdout = _holdout(session, version_id)
    if isinstance(holdout, FalseAlertEstimate):
        raise ModelError(
            "This version was trained before the hold-out was kept; retrain it to have "
            "limits suggested"
        )
    return _suggest(holdout, rules)


def _suggest(holdout: _Holdout, rules: Sequence[RuleShape]) -> LimitSuggestion:
    starts = [r.warning for r in rules]
    before = _estimate(holdout, rules, starts)
    allowed = math.floor(MAX_FALSE_PER_WEEK * holdout.weeks + 1e-9)
    steps = [_steps(w) for w in starts]
    cache: dict[tuple[int, int], int] = {}

    def alerts(rule: int, step: int) -> int:
        if (rule, step) not in cache:
            series = holdout.series(rules[rule])
            limit = steps[rule][step]
            cache[rule, step] = 0 if series is None else _count(series, rules[rule], limit)
        return cache[rule, step]

    at = [0] * len(rules)
    while sum(alerts(i, at[i]) for i in range(len(rules))) > allowed:
        best: tuple[float, int, int] | None = None  # (alerts removed per step, rule, step)
        for i in range(len(rules)):
            now = alerts(i, at[i])
            if now == 0:
                continue
            for j in range(at[i] + 1, len(steps[i])):
                if alerts(i, j) < now:
                    gain = (now - alerts(i, j)) / (j - at[i])
                    if best is None or gain > best[0]:
                        best = (gain, i, j)
                    break
        if best is None:
            break  # no raise within 20 times the start removes another alert
        at[best[1]] = best[2]
    warnings = tuple(steps[i][at[i]] for i in range(len(rules)))
    return LimitSuggestion(warnings, before, _estimate(holdout, rules, warnings))


@dataclass(frozen=True)
class DeployableLimits:
    """The alert limits a training result would be deployed with."""

    di: float
    sensors: Mapping[str, float]  # |z| per sensor


def deployable_limits(result: TrainingResult, cycle_s: int) -> DeployableLimits:
    """The proposed limits after Suggest limits, with the default alert rules on the DI and
    on every sensor. A version is refused without this step when its proposed limits raise
    too many false alerts, so it is what an engineer would deploy."""
    assert result.report is not None
    proposed, names = result.report.proposed, list(result.sensors)

    def rule(warning: float, sensor: int | None = None) -> RuleShape:
        return RuleShape(
            warning, PERSISTENCE_N, PERSISTENCE_M, DEADBAND, CLEAR_CYCLES, tag_id=sensor
        )

    holdout = _Holdout(
        di=np.asarray(result.holdout_di, dtype=np.float64),
        z={i: np.asarray(result.holdout_z[n], dtype=np.float64) for i, n in enumerate(names)},
        weeks=len(result.holdout_di) * cycle_s / WEEK_S,
        days=round(len(result.holdout_di) * cycle_s / 86_400, 2),
    )
    rules = [rule(proposed.di_warning)]
    rules += [rule(proposed.sensor_warning, i) for i in range(len(names))]
    di, *z = _suggest(holdout, rules).warnings
    per_warning = proposed.sensor_alert / proposed.sensor_warning
    return DeployableLimits(
        di=di * proposed.di_alert / proposed.di_warning,
        sensors={n: w * per_warning for n, w in zip(names, z, strict=True)},
    )


def require_acceptance(estimate: FalseAlertEstimate) -> None:
    """Refuse a version above one estimated false alert per model-week. No override."""
    if not estimate.accepted:
        text = acceptance_text(estimate.per_week, estimate.holdout_days)
        basis = "" if estimate.with_deployed_limits else " (with the proposed limits)"
        raise ModelError(f"Deployment blocked{basis}: {text}")
