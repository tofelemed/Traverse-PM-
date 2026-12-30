"""The trained duty range: what training, scoring and the definition check do with it."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from pmp.modelling import MedianDetector, ModelError, check_definition
from pmp.modelling.acceptance import deployable_limits
from pmp.modelling.training import SensorInfo, TrainingError, TrainingResult, assemble, train
from pmp.modelling.validation import count_alerts
from pmp.scoring import Band, RuntimeStatus, evaluate
from tests.unit.test_model_definitions import GOOD, TAGS
from tests.unit.test_scoring_runtime import GOOD as USABLE
from tests.unit.test_scoring_runtime import LIMITS, STALE, _model, readings

SENSORS = [SensorInfo(n, False, 100.0) for n in ("FLOW", "TEMP", "VIB")]
STEP = 600 * 1_000_000_000


def _train(low_flow: slice, params: dict[str, object], noise_seed: int = 2) -> TrainingResult:
    """Trained on a flow of 45 to 55; the hold-out has the flow at 20 in `low_flow`."""

    def built(n: int, seed: int, low: slice | None) -> object:
        rng = np.random.default_rng(seed)
        values = {
            "FLOW": rng.uniform(45, 55, n),
            "TEMP": 70 + rng.normal(0, 1, n),
            "VIB": 2 + rng.normal(0, 0.5, n),
        }
        if low is not None:
            values["VIB"][(np.arange(n) % 200) < 5] += 2  # a short rise now and then
            values["FLOW"][low] = 20.0
            values["TEMP"][low] += 15
        usable = {k: np.ones(n, dtype=bool) for k in values}
        return assemble(np.arange(n, dtype=np.int64) * STEP, SENSORS, values, usable, [])

    return train(
        MedianDetector,
        params,
        SENSORS,
        built(4000, 1, None),  # type: ignore[arg-type]
        built(2016, noise_seed, low_flow),  # type: ignore[arg-type]
    )


def test_the_hold_out_leaves_out_duties_that_were_not_trained() -> None:
    every = _train(slice(500, 700), {})
    known = _train(slice(500, 700), {"duty_sensors": ["FLOW"]})
    assert every.duty == {}
    low, high = known.duty["FLOW"]
    assert (low, high) == pytest.approx((44.1, 55.9), abs=0.3)  # P1 and P99, plus a tenth
    assert every.validation_retained == 2016
    assert known.validation_retained == 1816
    assert known.report
    assert every.report
    assert known.report.proposed.di_warning < every.report.proposed.di_warning


def test_a_hold_out_entirely_at_another_duty_is_refused() -> None:
    with pytest.raises(TrainingError, match="at the duties of the training period"):
        _train(slice(None), {"duty_sensors": ["FLOW"]})


def test_the_deployable_limits_keep_to_one_false_alert_a_week() -> None:
    result = _train(slice(0, 0), {})  # two weeks of hold-out
    limits = deployable_limits(result, 600)
    proposed = result.report.proposed  # type: ignore[union-attr]

    def alerts(di: float, z: dict[str, float]) -> int:
        return count_alerts(np.array(result.holdout_di), di) + sum(
            count_alerts(np.array(result.holdout_z[n]), limit) for n, limit in z.items()
        )

    warning = proposed.sensor_warning / proposed.sensor_alert
    raised = {n: limit * warning for n, limit in limits.sensors.items()}
    assert alerts(proposed.di_warning, dict.fromkeys(raised, proposed.sensor_warning)) > 2
    assert alerts(limits.di * proposed.di_warning / proposed.di_alert, raised) <= 2
    assert limits.sensors["VIB"] > proposed.sensor_alert  # the noisy one carries the change
    assert limits.sensors["TEMP"] == pytest.approx(proposed.sensor_alert)


def test_a_cycle_outside_the_trained_duty_is_not_scored() -> None:
    model = replace(_model(), duty={"T2": (10.0, 30.0)})
    at = {"T1": (90.0, USABLE), "T3": (100.0, USABLE), "T4": (0.0, USABLE), "MOTOR": (150, USABLE)}
    status, reason, out = evaluate(model, readings(**at, T2=(9.0, USABLE)), LIMITS)
    assert status is RuntimeStatus.NOT_IN_OPERATING_MODE
    assert reason == "Outside the trained duty: T2 is not within 10 to 30"
    assert (out.band, out.di) == (Band.UNKNOWN, None)
    # Inside it, or with the duty unknown because the instrument failed, the model scores.
    for duty in ((30.0, USABLE), (9.0, STALE)):
        status, _, out = evaluate(model, readings(**at, T2=duty), LIMITS)
        assert status is RuntimeStatus.RUNNING
        assert out.band is not Band.UNKNOWN


@pytest.mark.parametrize(
    ("named", "expected"),
    [
        (["T1", "P9"], "Duty sensors that are not in the model: P9"),
        (["MOTOR"], "not in the model: MOTOR"),
        ("T1", "must be a list"),
        ([1], "must be a list"),
    ],
)
def test_duty_sensors_are_checked(named: object, expected: str) -> None:
    with pytest.raises(ModelError, match=expected):
        check_definition(replace(GOOD, params={"duty_sensors": named}), TAGS, {"aakr", "median"})
    check_definition(replace(GOOD, params={"duty_sensors": ["T1"]}), TAGS, {"aakr", "median"})
