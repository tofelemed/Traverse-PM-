"""PCA and boosted virtual sensors: what each promises beyond the detector contract."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from pmp.modelling import DetectorError, check_detector
from pmp.modelling.algorithms.boosted import BoostedDetector
from pmp.modelling.algorithms.pca import PcaDetector

BOTH = pytest.mark.parametrize("cls", [PcaDetector, BoostedDetector])


def _pump(rows: int = 3000, seed: int = 1) -> pd.DataFrame:
    """Flow drives everything: pressure falls with its square, current rises with it."""
    rng = np.random.default_rng(seed)
    flow = rng.uniform(-0.5, 0.5, rows)
    clean = {"flow": flow, "pressure": -(flow**2), "current": 0.8 * flow, "vibration": 0.3 * flow}
    return pd.DataFrame({k: v + rng.normal(0, 0.01, rows) for k, v in clean.items()})


def _fitted(cls: Any, config: dict[str, Any] | None = None) -> Any:
    detector = cls()
    detector.fit(_pump(), {"seed": 3, **(config or {})})
    return detector


@BOTH
def test_the_contract_is_met(cls: Any) -> None:
    assert check_detector(cls).failures == []


@BOTH
def test_a_sensor_that_is_not_usable_is_estimated_from_the_others(cls: Any) -> None:
    detector, later = _fitted(cls), _pump(200, seed=2)
    gappy = later.assign(current=np.nan)
    error = (detector.predict(gappy)["current"] - later["current"]).abs()
    assert error.mean() < 0.05


@BOTH
def test_a_model_saved_with_damage_is_refused(cls: Any, tmp_path: Path) -> None:
    _fitted(cls).save(tmp_path)
    next(tmp_path.glob("*.json")).write_text("{}")
    with pytest.raises(DetectorError, match="Cannot read"):
        cls.load(tmp_path)


@BOTH
def test_unusable_training_data_is_refused(cls: Any) -> None:
    for frame, message in (
        (_pump().assign(flow=np.nan), "No training values for: flow"),
        (_pump()[["flow"]], "at least two sensors"),
    ):
        with pytest.raises(DetectorError, match=message):
            cls().fit(frame, {})


def test_pca_keeps_the_fewest_directions_that_explain_the_wanted_share() -> None:
    few, many = _fitted(PcaDetector), _fitted(PcaDetector, {"variance": 0.9999})
    assert few.summary["components"] == 1
    assert few.summary["explained_variance"] >= 0.95 or few.summary["components"] == 3
    assert many.summary["components"] == 3  # never all four: that would hide any fault
    with pytest.raises(DetectorError, match="variance"):
        _fitted(PcaDetector, {"variance": 1.0})


def test_pca_marks_an_operating_point_beyond_training() -> None:
    detector = _fitted(PcaDetector)
    detector.calibrate(_pump(1000, seed=5))
    inside = pd.DataFrame({"flow": [0.1], "pressure": [-0.01], "current": [0.08], "vibration": [0]})
    beyond = inside * 0 + [1.5, 0.0, 1.2, 0.45]
    assert not detector.out_of_envelope(inside).iloc[0]
    assert detector.out_of_envelope(beyond).iloc[0]


def test_a_virtual_sensor_follows_a_curve_and_not_its_own_fault() -> None:
    detector, later = _fitted(BoostedDetector), _pump(500, seed=2)
    expected = detector.predict(later)
    assert (expected["pressure"] - later["pressure"]).abs().mean() < 0.02
    wrong = detector.predict(later.assign(pressure=later["pressure"] + 0.4))
    assert wrong["pressure"].equals(expected["pressure"])


def test_named_inputs_are_the_only_ones_used() -> None:
    detector, later = _fitted(BoostedDetector, {"inputs": ["flow", "current"]}), _pump(50, seed=2)
    assert detector.summary["inputs"] == ["flow", "current"]
    changed = detector.predict(later.assign(vibration=5.0, pressure=5.0))
    assert changed.equals(detector.predict(later))
    for inputs, message in ((["flow", "speed"], "speed"), (["flow"], "at least two")):
        with pytest.raises(DetectorError, match=message):
            _fitted(BoostedDetector, {"inputs": inputs})


def test_the_stored_trees_predict_as_scikit_learn_does() -> None:
    from sklearn.ensemble import HistGradientBoostingRegressor

    from pmp.modelling.algorithms.boosted import _Forest

    x = _pump()
    x.iloc[::7, 1] = np.nan
    inputs, target = x[["flow", "pressure", "current"]].to_numpy(), x["vibration"].to_numpy()
    model = HistGradientBoostingRegressor(max_iter=40, max_depth=5, random_state=0)
    model.fit(inputs, target)
    assert np.allclose(_Forest.of(model).predict(inputs), model.predict(inputs), atol=1e-12)
