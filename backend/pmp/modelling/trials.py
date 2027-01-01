"""Trying several algorithms on one model's data (plan step 6).

A trial trains an algorithm on the periods, sensors and operating-mode filters of an
existing model version, exactly as training does, and scores a later period with the
result. Nothing is stored and no alert is raised, so a candidate can be judged beside the
model in service. All trials of a model read the data once and see the same cycles.

Each trial also measures how the algorithm behaves when a single instrument is wrong
(Hines and Garvey, 2006). A step of a quarter of its training range is added to one sensor
at a time over the hold-out:

- following: how much of the step the sensor's own prediction takes over. At 1 the model
  repeats the faulty value and the fault cannot be seen; at 0 it is not misled.
- spillover: how much of the step appears in the predictions of the other sensors. These
  then deviate as well, and the fault points to the wrong place.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd
from sqlalchemy.orm import Session

from pmp.modelling.acceptance import DeployableLimits, deployable_limits
from pmp.modelling.algorithms.registry import get_detector
from pmp.modelling.definitions import ModelError, Period
from pmp.modelling.duty import outside_duty_frame
from pmp.modelling.service import data_sources, get_model
from pmp.modelling.training import TrainingResult, train
from pmp.modelling.validation import ProposedLimits, deviation_index

Array = npt.NDArray[np.float64]

STEP = 0.25  # x training range
SENSITIVITY_ROWS = 500
TIMED_CYCLES = 20


@dataclass(frozen=True)
class Candidate:
    """An algorithm to try, with the parameters that differ from the model's own."""

    algorithm: str
    params: Mapping[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        if not self.params:
            return self.algorithm
        return f"{self.algorithm} ({', '.join(f'{k}={v}' for k, v in self.params.items())})"


@dataclass(frozen=True)
class Trial:
    candidate: Candidate
    asset: str
    limits: ProposedLimits  # from the hold-out, as training proposes them
    deployable: DeployableLimits  # after Suggest limits, for the DI and every sensor
    times: pd.DatetimeIndex
    di: Array  # per cycle; NaN: not scored
    sensor_z: Mapping[str, Array]  # z per cycle, signed
    nrmse: float  # mean over the sensors, on the hold-out
    following: float
    spillover: float
    training_s: float
    cycle_ms: float  # to score one cycle


def run_trials(
    session: Session,
    asset_code: str,
    name: str,
    candidates: Sequence[Candidate],
    start: datetime | None,
    end: datetime,
) -> list[Trial]:
    """Train every candidate on the latest version's definition and score [start, end);
    without a start, from the end of the hold-out. Raises TrainingError or DetectorError
    as training would."""
    model = get_model(session, asset_code, name)
    view = model.versions[-1]
    if view.validation_period is None:
        raise ModelError(f"{asset_code} / {name} has no validation period")
    first = max(start, view.validation_period.end) if start else view.validation_period.end
    if not first < end:
        raise ModelError(f"{asset_code} / {name}: nothing to score after the hold-out")
    sources = data_sources(session, asset_code, view)
    training, references = sources.gather(session, view.training_periods)
    holdout, _ = sources.gather(session, [view.validation_period], references)
    later, _ = sources.gather(session, [Period(first, end)], references)

    trials = []
    for candidate in candidates:
        began = time.perf_counter()
        result = train(
            get_detector(candidate.algorithm),
            {**sources.params, **candidate.params},
            sources.sensors,
            training,
            holdout,
            view.exclusion_periods,
            sources.scatter(references),
        )
        training_s = time.perf_counter() - began
        assert result.report is not None
        following, spillover = _sensitivity(result, holdout.frame[holdout.retained])
        scored = later.retained & ~outside_duty_frame(later.frame, result.duty)
        di, sensor_z = _scores(result, later.frame, scored)
        trials.append(
            Trial(
                candidate=candidate,
                asset=asset_code,
                limits=result.report.proposed,
                deployable=deployable_limits(result, sources.cycle_s),
                times=pd.DatetimeIndex(later.frame.index),
                di=di,
                sensor_z=sensor_z,
                nrmse=float(np.mean([s.nrmse for s in result.sensors.values()])),
                following=following,
                spillover=spillover,
                training_s=training_s,
                cycle_ms=_cycle_ms(result, holdout.frame[holdout.retained]),
            )
        )
    return trials


def _scores(
    result: TrainingResult, frame: pd.DataFrame, scored: npt.NDArray[np.bool_]
) -> tuple[Array, dict[str, Array]]:
    rows = frame[scored]
    di = np.full(len(frame), np.nan)
    sensor_z = {name: np.full(len(frame), np.nan) for name in result.sensors}
    if len(rows):
        estimates = result.estimate(rows)
        ranges = {name: s.scale.range for name, s in result.sensors.items()}
        di[scored] = deviation_index(rows, estimates, ranges)
        for name, s in result.sensors.items():
            residual = (rows[name] - estimates[name]).to_numpy(dtype=np.float64)
            sensor_z[name][scored] = residual / s.scale.sigma
    return di, sensor_z


def _sensitivity(result: TrainingResult, holdout: pd.DataFrame) -> tuple[float, float]:
    """Following and spillover (see the module notes), each a mean over the sensors."""
    x = result.scaled(holdout)
    following, spillover = [], []
    for i, column in enumerate(x.columns):
        rows = x[x[column].notna()]  # a sensor may be unusable for part of the hold-out
        if rows.empty:
            continue
        rows = rows.iloc[:: max(len(rows) // SENSITIVITY_ROWS, 1)]
        before = result.detector.predict(rows).to_numpy(dtype=np.float64)
        wrong = rows.assign(**{column: rows[column] + STEP})
        after = result.detector.predict(wrong).to_numpy(dtype=np.float64)
        moved = np.abs(after - before).mean(axis=0) / STEP
        following.append(moved[i])
        spillover.append(np.delete(moved, i).mean())
    return float(np.mean(following)), float(np.mean(spillover))


def _cycle_ms(result: TrainingResult, holdout: pd.DataFrame) -> float:
    rows = result.scaled(holdout.iloc[:TIMED_CYCLES])
    began = time.perf_counter()
    for i in range(len(rows)):
        result.detector.predict(rows.iloc[[i]])
    return 1000 * (time.perf_counter() - began) / max(len(rows), 1)
