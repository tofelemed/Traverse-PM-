"""When a model in service no longer fits its machine (plan step 7)."""

from __future__ import annotations

import pytest

from pmp.scoring.drift import Drift


def _drift(**changes: float | None) -> Drift:
    healthy: dict[str, float | None] = {
        "outside_duty": 0.02,
        "outside_envelope": 0.01,
        "median_di": 5.0,
        "normal_di": 12.0,
    }
    return Drift(judged=10_000, **{**healthy, **changes})  # type: ignore[arg-type]


def test_a_model_that_fits_asks_for_nothing() -> None:
    assert _drift().reason(alerted=False) is None
    assert _drift(median_di=None).reason(alerted=False) is None
    assert _drift(normal_di=None, median_di=90.0).reason(alerted=False) is None  # not known


def test_time_outside_the_trained_duty_asks_for_retraining_even_after_an_alert() -> None:
    drift = _drift(outside_duty=0.34)
    for alerted in (False, True):
        reason = drift.reason(alerted)
        assert reason is not None
        assert "outside the trained duty for 34%" in reason
        assert "First rule out a fault that causes it" in reason


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"outside_envelope": 0.19}, "21% of the running time"),
        ({"median_di": 12.5}, "median Deviation Index was 12.5 %, above the 12.0 %"),
    ],
)
def test_what_a_fault_can_also_cause_counts_only_without_an_alert(
    changes: dict[str, float], says: str
) -> None:
    drift = _drift(**changes)
    reason = drift.reason(alerted=False)
    assert reason is not None
    assert says in reason
    assert "First rule out a fault that develops slowly" in reason
    assert drift.reason(alerted=True) is None
