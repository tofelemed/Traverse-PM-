"""Training-data cleansing (UC-05 steps 3 to 6, FR-MOD-02, -03, UCS §6.4, plan 7.2).

The rules run in this order on the training periods' cycle grid; each sees only the
cycles the rules before it kept, so the effect of every rule can be shown on its own
(SCR-06 step 3):

1. quality: the data-quality rules and the coverage rule (70 % of sensors usable, every
   required sensor usable)
2. mode: outside the operating-mode filters
3. outlier: a first k-means pass groups the cycles kept into operating states (2 to 8
   clusters on the robust-scaled cycles by silhouette score, seeded); then any sensor with
   |robust z| > 4 against the median and MAD of its own state removes the whole cycle, so
   the model remembers only clean states. A state with fewer than 50 cycles is judged
   against all the cycles kept instead, so a burst of bad values cannot form a state of
   its own and pass as normal.
4. multivariate: further from the nearest state centre (the mean of the state's cycles
   that passed rule 3) than 99.9 % of the cycles kept
5. excluded: inside a period the engineer excluded on the trend

This is the order of PHI-001 §7.3. The median and MAD of rule 3 are taken per operating
state so that every normal operating mode stays in training (PHI-001 §7.2): against the
whole training set, a rarer normal state such as a turndown sits more than four MADs from
the usual value and would be removed as an outlier.

The clusters are reported with the cycles retained in each, so an operating state with
little data shows up before training. Validation playback applies rules 1 and 2 only:
it is scored as runtime will score it.
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score

from pmp.modelling.definitions import Period

OUTLIER_Z = 4.0
MULTIVARIATE_PERCENTILE = 99.9
CLUSTER_RANGE = range(2, 9)
MIN_FOR_CLUSTERS = 50  # fewer kept cycles: no clustering (the minimum-data rule blocks)
MIN_PER_STATE = 50  # a smaller state is judged against all the cycles kept
SILHOUETTE_SAMPLE = 2_000
MAD_TO_SIGMA = 1.4826

RULES = ("quality", "mode", "outlier", "multivariate", "excluded")

Mask = npt.NDArray[np.bool_]


@dataclass(frozen=True)
class Cluster:
    cycles: int  # retained cycles nearest this centre
    share: float  # of all retained cycles


@dataclass(frozen=True)
class Cleansing:
    retained: Mask  # per cycle of the training grid
    removed: dict[str, int]  # cycles each rule removed, in RULES order
    clusters: tuple[Cluster, ...]

    @property
    def cycles(self) -> int:
        return len(self.retained)

    @property
    def kept(self) -> int:
        return int(self.retained.sum())


def in_periods(index: pd.DatetimeIndex, periods: Sequence[Period]) -> Mask:
    """True for cycles inside any of the periods (start inclusive, end exclusive)."""
    times = index.to_numpy(dtype="datetime64[ns]").astype(np.int64)  # ns since the epoch
    inside = np.zeros(len(index), dtype=bool)
    for period in periods:
        start, end = pd.Timestamp(period.start).value, pd.Timestamp(period.end).value
        inside |= (times >= start) & (times < end)
    return inside


def robust_z(frame: pd.DataFrame) -> npt.NDArray[np.float64]:
    """(x - median) / (1.4826 x MAD) per column; a constant column gives 0."""
    values = frame.to_numpy(dtype=np.float64)
    with warnings.catch_warnings():  # a sensor with no value at all: its z is 0
        warnings.simplefilter("ignore", RuntimeWarning)
        median = np.nanmedian(values, axis=0)
        sigma = MAD_TO_SIGMA * np.nanmedian(np.abs(values - median), axis=0)
    safe = np.where(sigma > 0, sigma, 1.0)
    z = (values - median) / safe
    z[:, ~(sigma > 0)] = 0.0
    return np.asarray(z, dtype=np.float64)


def cleanse(
    frame: pd.DataFrame,
    in_mode: Mask,
    covered: Mask,
    exclusions: Sequence[Period] = (),
    seed: int = 0,
) -> Cleansing:
    """Apply the five rules to the training cycles; see the module notes for the order."""
    kept = np.ones(len(frame), dtype=bool)
    removed: dict[str, int] = {}

    def drop(rule: str, out: Mask) -> None:
        nonlocal kept
        hit = kept & out
        removed[rule] = int(hit.sum())
        kept = kept & ~out

    drop("quality", ~covered)
    drop("mode", ~in_mode)

    labels_of = np.full(len(frame), -1)
    if kept.sum() >= MIN_FOR_CLUSTERS:
        # Outlier (PHI-001 §7.3, §7.2): group the cycles into operating states, then any
        # sensor with |robust z| > 4 against the median and MAD of the cycle's own state.
        rows = np.flatnonzero(kept)
        scaled = np.nan_to_num(robust_z(frame.iloc[rows]), nan=0.0)
        labels, _ = _clusters(scaled, seed)
        z = np.abs(robust_z(frame.iloc[rows]))
        for label in np.unique(labels):
            members = labels == label
            if members.sum() >= MIN_PER_STATE:
                z[members] = np.abs(robust_z(frame.iloc[rows[members]]))
        extreme = np.zeros(len(frame), dtype=bool)
        extreme[rows] = np.nan_to_num(z, nan=0.0).max(axis=1) > OUTLIER_Z
        drop("outlier", extreme)

        # Multivariate: further from the nearest state centre than 99.9 % of the cycles kept.
        passed = ~extreme[rows]
        far = np.zeros(len(frame), dtype=bool)
        if passed.sum() >= MIN_FOR_CLUSTERS:
            states = [x for x in np.unique(labels) if (passed & (labels == x)).any()]
            centres = np.stack([scaled[passed & (labels == x)].mean(axis=0) for x in states])
            distances = np.linalg.norm(scaled[passed][:, None, :] - centres[None], axis=2)
            labels_of[rows[passed]] = np.asarray(states)[distances.argmin(axis=1)]
            nearest = distances.min(axis=1)
            far[rows[passed]] = nearest > float(np.percentile(nearest, MULTIVARIATE_PERCENTILE))
        drop("multivariate", far)
    else:
        removed["outlier"] = removed["multivariate"] = 0

    drop("excluded", in_periods(pd.DatetimeIndex(frame.index), exclusions))

    clusters: tuple[Cluster, ...] = ()
    survivors = labels_of[kept & (labels_of >= 0)]
    if len(survivors):
        counts = np.bincount(survivors)
        total = len(survivors)
        clusters = tuple(
            Cluster(int(c), round(float(c) / total, 4))
            for c in sorted(counts, reverse=True)
            if c > 0
        )
    return Cleansing(np.asarray(kept, dtype=bool), removed, clusters)


def _clusters(
    values: npt.NDArray[np.float64], seed: int
) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.float64]]:
    """Labels and centres, k from 2 to 8 by silhouette score on a seeded sample."""
    rng = np.random.default_rng(seed)
    sample = values[rng.permutation(len(values))[:SILHOUETTE_SAMPLE]]
    distinct = len(np.unique(values, axis=0))
    best: tuple[float, KMeans] | None = None
    for k in CLUSTER_RANGE:
        if k >= distinct:
            break
        model = KMeans(n_clusters=k, random_state=seed, n_init=3).fit(values)
        labels = model.predict(sample)
        score = (
            float(silhouette_score(sample, labels, random_state=seed))
            if 1 < len(set(labels.tolist())) < len(sample)
            else -1.0
        )
        if best is None or score > best[0]:
            best = (score, model)
    if best is None:  # everything identical: one cluster at its centre
        return np.zeros(len(values), dtype=np.int64), values[:1].copy()
    model = best[1]
    labels = np.asarray(model.predict(values), dtype=np.int64)
    return labels, np.asarray(model.cluster_centers_, dtype=np.float64)
