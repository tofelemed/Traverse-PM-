"""Virtual sensors by gradient-boosted regression trees.

Every sensor gets its own model, which predicts it from the other sensors and never from
itself. A fault in one sensor therefore cannot pull its own prediction along, and curved
relations, such as a pump curve, are followed without being named (Friedman, 2001).

- inputs: config["inputs"] names the sensors that describe how the machine is run (speed,
  flow, suction conditions). Then only those are used, so a fault that moves several
  condition sensors together cannot explain itself away. Without it each sensor is
  predicted from all others.
- training: scikit-learn's histogram gradient boosting on at most 20,000 rows, seeded by
  config["seed"]; the trees are few and shallow, so a cycle is scored in about a millisecond
- an unusable input follows the branch training chose for missing values. Training hides a
  random 5 % of the inputs, so that branch has been learnt.
- the model is stored as plain arrays, not as a pickle: loading it cannot run code, and it
  does not depend on the scikit-learn version

Outside the range seen in training a tree gives its outermost value: it does not
extrapolate, and the residual grows with the distance.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from threadpoolctl import threadpool_limits

from pmp.modelling.algorithms.contract import DetectorError

Array = npt.NDArray[np.float64]

MAX_ROWS = 20_000
TREES, DEPTH, LEARNING_RATE, MIN_LEAF = 150, 5, 0.08, 20
HIDDEN_SHARE = 0.05
_META, _TREES = "boosted.json", "trees.npz"


@dataclass(frozen=True)
class _Forest:
    """One sensor's trees, side by side: every array is trees x nodes."""

    base: float
    feature: npt.NDArray[np.int32]  # position in the model's inputs; -1 for a leaf
    threshold: Array
    missing_left: npt.NDArray[np.bool_]
    left: npt.NDArray[np.int32]
    right: npt.NDArray[np.int32]
    value: Array

    def predict(self, inputs: Array) -> Array:
        trees = np.arange(len(self.feature))
        rows = np.arange(len(inputs))[:, None]
        node = np.zeros((len(inputs), len(trees)), dtype=np.int32)
        while True:
            feature = self.feature[trees, node]
            inner = feature >= 0
            if not inner.any():
                out: Array = self.base + self.value[trees, node].sum(axis=1)
                return out
            x = inputs[rows, np.maximum(feature, 0)]
            go_left = np.where(
                np.isnan(x), self.missing_left[trees, node], x <= self.threshold[trees, node]
            )
            onward = np.where(go_left, self.left[trees, node], self.right[trees, node])
            node = np.where(inner, onward, node)

    @classmethod
    def of(cls, model: Any) -> _Forest:
        """The trees of a fitted scikit-learn model."""
        trees = [stage[0].nodes for stage in model._predictors]
        size = max((len(t) for t in trees), default=1)

        def padded(field: str, dtype: Any) -> npt.NDArray[Any]:
            out = np.zeros((len(trees), size), dtype=dtype)
            for i, tree in enumerate(trees):
                out[i, : len(tree)] = tree[field]
            return out

        leaf = padded("is_leaf", np.bool_)
        return cls(
            base=float(np.ravel(model._baseline_prediction)[0]),
            feature=np.where(leaf, -1, padded("feature_idx", np.int32)).astype(np.int32),
            threshold=padded("num_threshold", np.float64),
            missing_left=padded("missing_go_to_left", np.bool_),
            left=padded("left", np.int32),
            right=padded("right", np.int32),
            value=np.where(leaf, padded("value", np.float64), 0.0),
        )


_ARRAYS = ("feature", "threshold", "missing_left", "left", "right", "value")


class BoostedDetector:
    name = "boosted"
    version = "1.0.0"

    def __init__(self) -> None:
        self._columns: list[str] | None = None
        self._inputs: list[list[int]] = []  # per sensor: the columns it is predicted from
        self._forests: list[_Forest] = []

    # ------------------------------------------------------------------ contract

    def fit(self, X: pd.DataFrame, config: Mapping[str, Any]) -> None:
        if X.empty or len(X.columns) == 0:
            raise DetectorError("Training data is empty")
        columns = [str(c) for c in X.columns]
        if len(set(columns)) != len(columns):
            raise DetectorError("Training data has duplicate sensor columns")
        if len(columns) < 2:
            raise DetectorError("Virtual sensors need at least two sensors")
        values = X.to_numpy(dtype=np.float64)
        missing = [c for c, gone in zip(columns, np.isnan(values).all(axis=0), strict=True) if gone]
        if missing:
            raise DetectorError(f"No training values for: {', '.join(missing)}")
        inputs = self._choose_inputs(columns, config.get("inputs"))
        seed = int(config.get("seed", 0))
        rng = np.random.default_rng(seed)
        if len(values) > MAX_ROWS:
            values = values[np.sort(rng.permutation(len(values))[:MAX_ROWS])]
        seen = np.where(rng.random(values.shape) < HIDDEN_SHARE, np.nan, values)
        forests = []
        for i, chosen in enumerate(inputs):
            known = ~np.isnan(values[:, i])
            model = HistGradientBoostingRegressor(
                max_iter=TREES,
                max_depth=DEPTH,
                learning_rate=LEARNING_RATE,
                min_samples_leaf=min(MIN_LEAF, max(int(known.sum()) // 10, 1)),
                early_stopping=False,
                random_state=seed,
            )
            # One thread: more gain nothing at this size, and they wait for each other in a
            # busy loop when another process (scoring, say) has the processor.
            with threadpool_limits(1, user_api="openmp"):
                model.fit(seen[np.ix_(known, chosen)], values[known, i])
            forests.append(_Forest.of(model))
        self._columns, self._inputs, self._forests = columns, inputs, forests

    def predict(self, X: pd.DataFrame) -> pd.DataFrame:
        if self._columns is None:
            raise DetectorError("The detector has not been fitted")
        if [str(c) for c in X.columns] != self._columns:
            raise DetectorError("Input columns differ from the training columns")
        values = X.to_numpy(dtype=np.float64)
        estimates = np.column_stack(
            [
                forest.predict(values[:, chosen])
                for forest, chosen in zip(self._forests, self._inputs, strict=True)
            ]
        )
        return pd.DataFrame(estimates, index=X.index, columns=self._columns)

    def save(self, directory: Path) -> None:
        if self._columns is None:
            raise DetectorError("The detector has not been fitted")
        directory.mkdir(parents=True, exist_ok=True)
        arrays = {
            f"{i}_{name}": getattr(forest, name)
            for i, forest in enumerate(self._forests)
            for name in _ARRAYS
        }
        np.savez_compressed(directory / _TREES, **arrays)
        meta = {
            "name": self.name,
            "version": self.version,
            "columns": self._columns,
            "inputs": self._inputs,
            "base": [forest.base for forest in self._forests],
        }
        (directory / _META).write_text(json.dumps(meta, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, directory: Path) -> BoostedDetector:
        try:
            meta = json.loads((directory / _META).read_text(encoding="utf-8"))
            columns = [str(c) for c in meta["columns"]]
            inputs = [[int(i) for i in chosen] for chosen in meta["inputs"]]
            with np.load(directory / _TREES, allow_pickle=False) as arrays:
                forests = [
                    _Forest(float(base), **{name: arrays[f"{i}_{name}"] for name in _ARRAYS})
                    for i, base in enumerate(meta["base"])
                ]
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise DetectorError(f"Cannot read virtual sensors from {directory}: {error}") from None
        if meta.get("name") != cls.name or not len(columns) == len(inputs) == len(forests):
            raise DetectorError(f"{directory} does not hold valid virtual sensors")
        detector = cls()
        detector._columns, detector._inputs, detector._forests = columns, inputs, forests
        return detector

    @property
    def summary(self) -> dict[str, Any]:
        """What was learnt, for the training report."""
        columns = self._columns or []
        used = sorted({i for chosen in self._inputs for i in chosen})
        return {
            "trees": sum(len(f.feature) for f in self._forests),
            "inputs": [columns[i] for i in used],
        }

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _choose_inputs(columns: list[str], named: Any) -> list[list[int]]:
        if named is None:
            chosen = list(range(len(columns)))
        else:
            unknown = sorted({str(n) for n in named} - set(columns))
            if unknown:
                raise DetectorError(f"inputs names no sensor of the model: {', '.join(unknown)}")
            chosen = [i for i, c in enumerate(columns) if c in {str(n) for n in named}]
            if len(chosen) < 2:
                raise DetectorError("inputs needs at least two sensors")
        return [[j for j in chosen if j != i] for i in range(len(columns))]
