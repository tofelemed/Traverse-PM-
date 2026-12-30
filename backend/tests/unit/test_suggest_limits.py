"""Suggest limits (PHI-001 §7.6): the smallest raises that bring the hold-out estimate to
at most one false alert per model-week, the noisy rules carrying the change."""

from __future__ import annotations

from itertools import pairwise

import numpy as np

from pmp.modelling.acceptance import RuleShape, _Holdout, _steps, _suggest, _up_to_three_figures

WEEK = 7 * 1440  # one-minute cycles


def _rule(warning: float, tag_id: int | None = None) -> RuleShape:
    return RuleShape(warning, 3, 5, 0.10, 5, tag_id)


def _bursts(height: float, every: int, weeks: int = 4, base: float = 1.0) -> np.ndarray:
    """A quiet series with a 10-cycle burst to `height` every `every` cycles."""
    series = np.full(weeks * WEEK, base)
    for start in range(every, len(series), every):
        series[start : start + 10] = height
    return series


def _holdout(di: np.ndarray, z: dict[int, np.ndarray]) -> _Holdout:
    return _Holdout(di=di, z=z, weeks=len(di) / WEEK, days=len(di) / 1440)


def test_only_the_noisy_rule_is_raised_and_just_enough() -> None:
    holdout = _holdout(
        _bursts(5.0, 2000),  # DI: quiet below its warning 10
        {1: _bursts(4.0, 1000), 2: np.full(4 * WEEK, 0.5)},  # sensor 1 bursts to z 4
    )
    rules = [_rule(10.0), _rule(3.0, 1), _rule(3.0, 2)]
    suggestion = _suggest(holdout, rules)
    assert suggestion.before.per_week > 1
    assert suggestion.met
    di, noisy, quiet = suggestion.warnings
    assert (di, quiet) == (10.0, 3.0)  # the quiet rules keep their limits
    assert 4.0 < noisy <= 4.2  # first step above the bursts (z 4), no further
    assert [r.alerts for r in suggestion.after.rules] == [0, 0, 0]


def test_no_limit_is_lowered_and_a_met_estimate_is_left_alone() -> None:
    holdout = _holdout(np.full(2 * WEEK, 1.0), {1: np.full(2 * WEEK, 0.5)})
    rules = [_rule(12.0), _rule(6.0, 1)]
    suggestion = _suggest(holdout, rules)
    assert suggestion.warnings == (12.0, 6.0)
    assert suggestion.before == suggestion.after


def test_the_budget_is_one_alert_per_week_of_hold_out() -> None:
    # 4 weeks: 4 alerts are allowed; a rule raising exactly 4 is kept.
    holdout = _holdout(_bursts(20.0, WEEK - 1), {})
    suggestion = _suggest(holdout, [_rule(10.0)])
    assert suggestion.before.rules[0].alerts == 4
    assert suggestion.warnings == (10.0,)
    assert suggestion.met


def test_a_rule_that_cannot_be_quietened_is_reported_unmet() -> None:
    # a sensor stuck far above any reachable limit (20 x the start)
    holdout = _holdout(np.full(WEEK, 1.0), {1: _bursts(100.0, 500, weeks=1)})
    suggestion = _suggest(holdout, [_rule(10.0), _rule(3.0, 1)])
    assert not suggestion.met
    # raising it would not remove an alert, so it is left as it was; the estimate names it
    assert suggestion.warnings == (10.0, 3.0)
    assert [r.tag_id for r in suggestion.after.rules if r.alerts] == [1]


def test_steps_are_rounded_up_to_three_figures() -> None:
    assert _up_to_three_figures(3.1500001) == 3.16
    assert _up_to_three_figures(12.34) == 12.4
    assert _up_to_three_figures(0.012341) == 0.0124
    steps = _steps(3.0)
    assert steps[0] == 3.0
    assert all(b > a for a, b in pairwise(steps))
    assert steps[-1] >= 60.0
