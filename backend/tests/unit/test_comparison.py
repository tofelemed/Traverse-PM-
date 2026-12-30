"""Judging candidates: what counts as found, as false, and at equal false alerts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from pmp.comparison import format_comparison, judge
from pmp.evaluation import Event
from pmp.modelling import Candidate, Trial
from pmp.modelling.acceptance import DeployableLimits
from pmp.modelling.validation import ProposedLimits

T0 = datetime(2026, 6, 1, tzinfo=UTC)
DAY = timedelta(days=1)
CYCLES = 14 * 24  # two weeks of hours
FAULT = Event("P-1", T0 + 8 * DAY, T0 + 12 * DAY, "bearing")
DRIFT = Event("P-1", T0 + 3 * DAY, T0 + 4 * DAY, "drifting gauge", detectable=False)


def _trial(di: dict[int, float], z: dict[int, float] | None = None, asset: str = "P-1") -> Trial:
    """A Deviation Index of 2, and from each hour given ten hours at the value given."""

    def series(steps: dict[int, float], base: float) -> np.ndarray:
        out = np.full(CYCLES, base)
        for at, value in steps.items():
            out[at : at + 10] = value
        return out

    return Trial(
        candidate=Candidate("aakr"),
        asset=asset,
        limits=ProposedLimits(di_warning=8, di_alert=10),
        deployable=DeployableLimits(di=10, sensors={"T": 5}),
        times=pd.date_range(T0, periods=CYCLES, freq="h"),
        di=series(di, 2.0),
        sensor_z={"T": series(z or {}, 0.5)},
        nrmse=0.02,
        following=0.3,
        spillover=0.1,
        training_s=1.0,
        cycle_ms=0.5,
    )


def test_an_alert_in_a_fault_finds_it_and_any_other_is_false() -> None:
    trial = _trial({3 * 24: 12.0, 9 * 24: 15.0, 13 * 24: 12.0})
    result = judge([(Candidate("aakr"), [trial])], [FAULT, DRIFT]).results[0]
    verdict = result.as_deployed
    # The third cycle over the limit raises: 3 of the last 5.
    assert verdict.lead_times == {FAULT: 3 * DAY - timedelta(hours=2)}
    assert verdict.false_alerts == 2  # the drifting gauge and the one after the repair
    assert verdict.false_per_model_week == pytest.approx(1.0, abs=0.01)


def test_equal_false_alerts_raises_a_strict_limit_and_lowers_a_loose_one() -> None:
    noisy = _trial({24: 12.0, 48: 12.0, 9 * 24: 30.0})
    quiet = _trial({9 * 24: 6.0})
    result = judge([(Candidate("a"), [noisy]), (Candidate("b"), [quiet])], [FAULT])
    a, b = result.results
    assert (a.as_deployed.false_alerts, a.as_deployed.found) == (2, 1)
    assert a.factor
    assert a.factor > 1
    assert a.equal_false
    assert (a.equal_false.false_alerts, a.equal_false.found) == (0, 1)
    assert b.as_deployed.found == 0
    assert b.factor
    assert b.factor < 1
    assert b.equal_false
    assert b.equal_false.found == 1


def test_sensor_rules_are_judged_apart() -> None:
    trial = _trial({}, z={9 * 24: 6.0, 24: 6.0})
    result = judge([(Candidate("aakr"), [trial])], [FAULT]).results[0]
    assert (result.as_deployed.found, result.as_deployed.false_alerts) == (0, 0)
    assert (result.with_sensor_rules.found, result.with_sensor_rules.false_alerts) == (1, 1)


def test_faults_of_other_assets_or_outside_the_period_do_not_count() -> None:
    before = Event("P-1", T0 - 5 * DAY, T0 - DAY, "earlier")
    other = Event("P-9", T0 + DAY, T0 + 2 * DAY, "not modelled")
    result = judge([(Candidate("aakr"), [_trial({})])], [before, other, FAULT])
    assert result.faults == (FAULT,)


def test_the_report_names_what_was_missed_and_a_target_out_of_reach() -> None:
    restless = _trial(dict.fromkeys(range(0, CYCLES, 24), 1000.0))
    candidate = Candidate("pca", {"variance": 0.99})
    text = "\n".join(
        format_comparison(
            judge([(candidate, [restless]), (Candidate("aakr"), [_trial({})])], [FAULT])
        )
    )
    assert "pca (variance=0.99)" in text
    assert "the false-alert target is not met at any limit tried" in text
    assert "0/1" in text
    assert "missed" in text


def test_a_sensor_without_values_leaves_the_sensitivity_of_the_others() -> None:
    from pmp.modelling.scaling import SensorScale
    from pmp.modelling.training import SensorStats, TrainingResult
    from pmp.modelling.trials import _sensitivity

    class Mean:
        """Every sensor is expected at the mean of the usable ones."""

        def predict(self, x: pd.DataFrame) -> pd.DataFrame:
            return pd.DataFrame({c: x.mean(axis=1) for c in x.columns})

    stats = SensorStats(0.0, -1, 1, 1, 1, SensorScale(1.0, 1.0), 10, 0.0, 0.0)
    result = TrainingResult(Mean(), dict.fromkeys("abc", stats), 9, 9, 9, 9)  # type: ignore[arg-type]
    holdout = pd.DataFrame({"a": [0.0, 1.0], "b": [1.0, 0.0], "c": [np.nan, np.nan]})
    assert _sensitivity(result, holdout) == pytest.approx((0.5, 0.5))
