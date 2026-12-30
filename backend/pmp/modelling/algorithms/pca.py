"""Principal component analysis as a normal-behaviour model (T² and SPE monitoring).

Normal operation is described by a few directions in which the sensors move together. A
cycle is predicted as its projection on them, so what is left over, x - x_hat, is the part
that does not follow the normal correlation: its square sum is the SPE (Q) statistic, which
the Deviation Index is the root mean of. Hotelling's T² tells how far the cycle lies along
the directions themselves, and serves as the envelope: beyond its limit the operating point
is outside what training saw (Jackson and Mudholkar, 1979; Kourti and MacGregor, 1995).

- components: the fewest that explain config["variance"] (95 %) of the variance, always at
  least one fewer than the sensors, because a full set would reproduce any fault exactly
- a cycle with unusable sensors is projected from the usable ones by least squares, held
  near the normal scores by the eigenvalues; an unusable sensor is predicted from the others
- the T² limit is the 99.5th percentile over the validation period, or over training until
  calibrate() is called

The model is linear: a pump curve or a square-law vibration is only followed approximately.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

from pmp.modelling.algorithms.contract import DetectorError

Array = npt.NDArray[np.float64]

VARIANCE = 0.95
ENVELOPE_PERCENTILE = 99.5
_META, _ARRAYS = "pca.json", "pca.npz"
_TINY = 1e-12


class PcaDetector:
    name = "pca"
    version = "1.0.0"

    def __init__(self) -> None:
        self._columns: list[str] | None = None
        self._mean: Array = np.empty(0)
        self._directions: Array = np.empty((0, 0))  # sensors x components
        self._variances: Array = np.empty(0)  # of the kept components
        self._noise = 0.0  # mean variance of the directions left out
        self._explained = 0.0
        self._envelope = np.inf

    # ------------------------------------------------------------------ contract

    def fit(self, X: pd.DataFrame, config: Mapping[str, Any]) -> None:
        if X.empty or len(X.columns) == 0:
            raise DetectorError("Training data is empty")
        columns = [str(c) for c in X.columns]
        if len(set(columns)) != len(columns):
            raise DetectorError("Training data has duplicate sensor columns")
        if len(columns) < 2:
            raise DetectorError("PCA needs at least two sensors")
        wanted = float(config.get("variance", VARIANCE))
        if not 0 < wanted < 1:
            raise DetectorError("variance must be between 0 and 1")
        values = X.to_numpy(dtype=np.float64)
        missing = [c for c, gone in zip(columns, np.isnan(values).all(axis=0), strict=True) if gone]
        if missing:
            raise DetectorError(f"No training values for: {', '.join(missing)}")
        complete = np.where(np.isnan(values), np.nanmedian(values, axis=0), values)
        mean = complete.mean(axis=0)
        covariance = np.atleast_2d(np.cov(complete - mean, rowvar=False, bias=True))
        variances, directions = np.linalg.eigh(covariance)
        order = np.argsort(variances)[::-1]
        variances = np.maximum(variances[order], 0.0)
        directions = directions[:, order]
        # An eigenvector's sign is arbitrary; fix it so equal data gives equal files.
        directions = directions * np.sign(
            directions[np.abs(directions).argmax(axis=0), np.arange(len(columns))]
        )
        share = np.cumsum(variances) / max(float(variances.sum()), _TINY)
        kept = min(int(np.searchsorted(share, wanted)) + 1, len(columns) - 1)
        self._columns, self._mean = columns, mean
        self._directions, self._variances = directions[:, :kept], variances[:kept]
        self._noise = float(variances[kept:].mean())
        self._explained = float(share[kept - 1])
        self._envelope = float(np.percentile(self._t2(values), ENVELOPE_PERCENTILE))

    def predict(self, X: pd.DataFrame) -> pd.DataFrame:
        estimates = self._scores(self._values(X)) @ self._directions.T + self._mean
        return pd.DataFrame(estimates, index=X.index, columns=self._columns)

    def save(self, directory: Path) -> None:
        if self._columns is None:
            raise DetectorError("The detector has not been fitted")
        directory.mkdir(parents=True, exist_ok=True)
        np.savez(
            directory / _ARRAYS,
            mean=self._mean,
            directions=self._directions,
            variances=self._variances,
        )
        meta = {
            "name": self.name,
            "version": self.version,
            "columns": self._columns,
            "noise": self._noise,
            "explained": self._explained,
            "envelope": self._envelope,
        }
        (directory / _META).write_text(json.dumps(meta, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, directory: Path) -> PcaDetector:
        detector = cls()
        try:
            meta = json.loads((directory / _META).read_text(encoding="utf-8"))
            with np.load(directory / _ARRAYS, allow_pickle=False) as arrays:
                detector._mean = arrays["mean"].astype(np.float64)
                detector._directions = arrays["directions"].astype(np.float64)
                detector._variances = arrays["variances"].astype(np.float64)
            columns = [str(c) for c in meta["columns"]]
            detector._noise = float(meta["noise"])
            detector._explained = float(meta["explained"])
            detector._envelope = float(meta["envelope"])
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise DetectorError(f"Cannot read a PCA model from {directory}: {error}") from None
        shape = (len(columns), len(detector._variances))
        if (
            meta.get("name") != cls.name
            or detector._directions.shape != shape
            or detector._mean.shape != shape[:1]
        ):
            raise DetectorError(f"{directory} does not hold a valid PCA model")
        detector._columns = columns
        return detector

    # ------------------------------------------------------------------ optional steps

    def calibrate(self, X: pd.DataFrame) -> None:
        """Set the T² limit on the validation period (scaled)."""
        values = self._values(X)
        usable = ~np.isnan(values).all(axis=1)
        if not usable.any():
            raise DetectorError("The validation period has no usable cycle")
        self._envelope = float(np.percentile(self._t2(values[usable]), ENVELOPE_PERCENTILE))

    def out_of_envelope(self, X: pd.DataFrame) -> pd.Series:
        """True where T² is beyond what normal operation reached."""
        outside = self._t2(self._values(X)) > self._envelope
        return pd.Series(outside, index=X.index, name="out_of_envelope")

    @property
    def summary(self) -> dict[str, Any]:
        """What was learnt, for the training report."""
        return {
            "components": len(self._variances),
            "explained_variance": round(self._explained, 4),
            "envelope": self._envelope,
        }

    # ------------------------------------------------------------------ internals

    def _values(self, X: pd.DataFrame) -> Array:
        if self._columns is None:
            raise DetectorError("The detector has not been fitted")
        if [str(c) for c in X.columns] != self._columns:
            raise DetectorError("Input columns differ from the training columns")
        return X.to_numpy(dtype=np.float64)

    def _scores(self, values: Array) -> Array:
        """Each cycle's position along the kept directions, from its usable sensors."""
        centred = values - self._mean
        usable = ~np.isnan(centred)
        scores = np.zeros((len(values), len(self._variances)))
        patterns, inverse = np.unique(usable, axis=0, return_inverse=True)
        for p, pattern in enumerate(patterns):
            rows = np.flatnonzero(inverse.ravel() == p)
            if pattern.all():
                scores[rows] = centred[rows] @ self._directions
            elif pattern.any():
                seen = self._directions[pattern]
                hold = np.diag((self._noise + _TINY) / np.maximum(self._variances, _TINY))
                solved = np.linalg.solve(seen.T @ seen + hold, seen.T)
                scores[rows] = centred[np.ix_(rows, pattern)] @ solved.T
        return scores

    def _t2(self, values: Array) -> Array:
        out: Array = (self._scores(values) ** 2 / np.maximum(self._variances, _TINY)).sum(axis=1)
        return out
