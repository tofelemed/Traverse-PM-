"""Baseline training: assemble data, scale, fit, play back the validation period
(UC-05 steps 3, 7 and 8; UCS §6.2, §6.4; ARC §5.2).

Data is laid out on the model's cycle grid with sample-and-hold and the data-quality
rules, exactly as scoring will see it, so training and runtime agree. A cycle is retained
when it is in the operating mode and passes the coverage rule (at least 70 % of sensors
usable and every required sensor usable). Training cycles are then cleansed (manual
exclusions, outliers, multivariate outliers: pmp.modelling.cleansing); the validation
period is played back with the runtime rules only.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

from pmp.modelling.algorithms.contract import Detector
from pmp.modelling.cleansing import Cleansing, cleanse
from pmp.modelling.definitions import Period
from pmp.modelling.duty import DutyRange, duty_range, duty_sensors, outside_duty_frame
from pmp.modelling.expressions import Expression
from pmp.modelling.scaling import SensorScale, scale_with_floors
from pmp.modelling.validation import ValidationReport, deviation_index, validation_report

MIN_VECTORS = 2000  # UCS §6.4 minimum data
MIN_RETAINED_SHARE = 0.5
MIN_COVERAGE = 0.70  # UCS §6.1 model coverage rule
MAD_TO_SIGMA = 1.4826
REFERENCE_ROWS = 20_000  # training rows predicted for the reference operating point


class TrainingError(Exception):
    """Training cannot produce a valid version; the message is shown to the engineer."""


@dataclass(frozen=True)
class SensorInfo:
    name: str  # source name, also the column name
    required: bool
    instrument_range: float


@dataclass(frozen=True)
class Assembled:
    """One period set on the cycle grid: sensor values (NaN where not usable)."""

    frame: pd.DataFrame  # index: cycle times (UTC); columns: sensors in model order
    in_mode: npt.NDArray[np.bool_]
    covered: npt.NDArray[np.bool_]

    @property
    def cycles(self) -> int:
        return len(self.frame)

    @property
    def retained(self) -> npt.NDArray[np.bool_]:
        return np.asarray(self.in_mode & self.covered, dtype=bool)


def assemble(
    cycle_ns: npt.NDArray[np.int64],
    sensors: Sequence[SensorInfo],
    values: Mapping[str, npt.NDArray[np.float64]],
    usable: Mapping[str, npt.NDArray[np.bool_]],
    filters: Sequence[Expression],
) -> Assembled:
    """Build the frame from held values and usable flags per tag (sensors and filter tags)."""
    index = pd.DatetimeIndex(pd.to_datetime(cycle_ns, unit="ns", utc=True))
    columns = [s.name for s in sensors]
    data = {name: np.where(usable[name], values[name], np.nan) for name in columns}
    frame = pd.DataFrame(data, index=index, columns=columns)

    in_mode = np.ones(len(cycle_ns), dtype=bool)
    if filters:
        names = sorted(set().union(*(f.names for f in filters)))
        filter_frame = pd.DataFrame(
            {n: np.where(usable[n], values[n], np.nan) for n in names}, index=index
        )
        for expression in filters:
            in_mode &= expression.evaluate_frame(filter_frame)

    present = frame.notna().to_numpy()
    share = present.mean(axis=1) if columns else np.zeros(len(frame))
    required = [i for i, s in enumerate(sensors) if s.required]
    covered = share >= MIN_COVERAGE
    if required:
        covered &= present[:, required].all(axis=1)
    return Assembled(frame, in_mode, np.asarray(covered, dtype=bool))


@dataclass(frozen=True)
class SensorStats:
    median: float
    p1: float
    p99: float
    std: float  # standard deviation of the retained training values (flatline guard)
    raw_sigma: float
    scale: SensorScale
    validation_count: int
    bias: float  # mean residual over the validation period
    nrmse: float  # RMSE / R
    # The model's estimate over the retained training rows: its median is the reference
    # operating point x_ref of the load-corrected value (PHI-001 §12.1), its P90 the
    # optional higher-load reference.
    estimate_median: float | None = None
    estimate_p90: float | None = None
    scatter: float | None = None  # between neighbouring samples, for the spike rule

    def as_dict(self) -> dict[str, Any]:
        return {
            "median": self.median,
            "p1": self.p1,
            "p99": self.p99,
            "std": self.std,
            "scatter": self.scatter,
            "range": self.scale.range,
            "range_floored": self.scale.range_floored,
            "residual_sigma_raw": self.raw_sigma,
            "sigma": self.scale.sigma,
            "sigma_floored": self.scale.sigma_floored,
            "estimate_median": self.estimate_median,
            "estimate_p90": self.estimate_p90,
        }


@dataclass(frozen=True)
class TrainingResult:
    detector: Detector
    sensors: dict[str, SensorStats]  # in model order
    training_cycles: int
    training_retained: int
    validation_cycles: int
    validation_retained: int
    cleansing: Cleansing | None = None
    report: ValidationReport | None = None
    # The hold-out's DI per cycle (NaN: unscored), for the false-alert estimate at deploy.
    holdout_di: tuple[float, ...] = ()
    # Each sensor's |z| per hold-out cycle (NaN: not usable), for the sensor rules' share.
    holdout_z: dict[str, tuple[float, ...]] = field(default_factory=dict)
    # The duty sensors' trained ranges: cycles outside them are not scored.
    duty: dict[str, DutyRange] = field(default_factory=dict)

    def scaled(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Sensor values as the detector takes them."""
        out = {n: (frame[n] - s.median) / s.scale.range for n, s in self.sensors.items()}
        return pd.DataFrame(out, index=frame.index)

    def estimate(self, frame: pd.DataFrame) -> pd.DataFrame:
        """What the model expects for each cycle, in engineering units."""
        predicted = self.detector.predict(self.scaled(frame))
        out = {n: predicted[n] * s.scale.range + s.median for n, s in self.sensors.items()}
        return pd.DataFrame(out, index=frame.index)

    def scaling(self) -> dict[str, Any]:
        return {
            "sensor_order": list(self.sensors),
            "sensors": {name: s.as_dict() for name, s in self.sensors.items()},
        }

    def validation(self) -> dict[str, Any]:
        return {
            **({"report": self.report.as_dict()} if self.report else {}),
            "cycles": self.validation_cycles,
            "retained": self.validation_retained,
            "holdout_di": [None if math.isnan(v) else round(v, 4) for v in self.holdout_di],
            "holdout_z": {
                name: [None if math.isnan(v) else round(v, 3) for v in values]
                for name, values in self.holdout_z.items()
            },
            "sensors": {
                name: {
                    "count": s.validation_count,
                    "bias": s.bias,
                    "nrmse": s.nrmse,
                    "sigma": s.scale.sigma,
                }
                for name, s in self.sensors.items()
            },
        }


def check_minimum_data(data: Assembled | Cleansing) -> None:
    """UC-05 6a: at least 2,000 retained vectors and 50 % of the selected period."""
    retained = int(data.retained.sum())
    if retained < MIN_VECTORS:
        raise TrainingError(
            f"Training blocked: only {retained:,} clean samples; at least {MIN_VECTORS:,} are "
            "needed. Extend the training period or relax the operating-mode filter."
        )
    share = retained / data.cycles
    if share < MIN_RETAINED_SHARE:
        raise TrainingError(
            f"Training blocked: only {share:.0%} of the selected period is usable; at least "
            f"{MIN_RETAINED_SHARE:.0%} is needed. Choose a period with better data or relax "
            "the operating-mode filter."
        )


def _mad_sigma(residuals: npt.NDArray[np.float64]) -> float:
    if len(residuals) == 0:
        return 0.0
    centre = float(np.median(residuals))
    return MAD_TO_SIGMA * float(np.median(np.abs(residuals - centre)))


def train(
    detector_cls: type[Detector],
    params: Mapping[str, Any],
    sensors: Sequence[SensorInfo],
    training: Assembled,
    validation: Assembled,
    exclusions: Sequence[Period] = (),
    scatter: Mapping[str, float | None] | None = None,
) -> TrainingResult:
    """Cleanse the training cycles, fit on what is kept and play back the validation
    period. `scatter` is each sensor's normal scatter, kept with its statistics."""
    cleansing = cleanse(
        training.frame,
        training.in_mode,
        training.covered,
        exclusions,
        seed=int(params.get("seed", 0)),
    )
    check_minimum_data(cleansing)
    fit_rows = training.frame[cleansing.retained]
    medians: dict[str, float] = {}
    percentiles: dict[str, tuple[float, float]] = {}
    stds: dict[str, float] = {}
    ranges: dict[str, SensorScale] = {}
    for sensor in sensors:
        column = fit_rows[sensor.name].dropna().to_numpy(dtype=np.float64)
        if len(column) == 0:
            raise TrainingError(
                f"Training blocked: {sensor.name} has no usable value in the retained "
                "training data. Remove the sensor or choose another period."
            )
        p1, p99 = (float(v) for v in np.percentile(column, [1, 99]))
        medians[sensor.name] = float(np.median(column))
        stds[sensor.name] = float(np.std(column))
        percentiles[sensor.name] = (p1, p99)
        ranges[sensor.name] = scale_with_floors(p99 - p1, 0.0, sensor.instrument_range)

    def scaled(frame: pd.DataFrame) -> pd.DataFrame:
        out = frame.copy()
        for sensor in sensors:
            out[sensor.name] = (frame[sensor.name] - medians[sensor.name]) / ranges[
                sensor.name
            ].range
        return out

    detector = detector_cls()
    detector.fit(scaled(fit_rows), dict(params))

    duty = {
        name: duty_range(*percentiles[name], ranges[name].range) for name in duty_sensors(params)
    }
    # Runtime does not score a cycle outside the trained duty, so the hold-out leaves it out.
    retained = validation.retained & ~outside_duty_frame(validation.frame, duty)
    playback = validation.frame[retained]
    if playback.empty:
        raise TrainingError(
            "Validation blocked: no usable cycles in the validation period. Choose a period "
            "with data in the operating mode"
            + (" and at the duties of the training period." if duty else ".")
        )
    calibrate = getattr(detector, "calibrate", None)
    if callable(calibrate):  # the optional contract step (decision 7.1)
        calibrate(scaled(playback))
    # x_ref comes from the model as deployed, so after calibration has set its bandwidth.
    reference_rows = (
        fit_rows
        if len(fit_rows) <= REFERENCE_ROWS
        else fit_rows.sample(REFERENCE_ROWS, random_state=int(params.get("seed", 0)))
    )
    reference_estimates = detector.predict(scaled(reference_rows))
    predicted = detector.predict(scaled(playback))
    estimates = pd.DataFrame(index=playback.index)
    stats: dict[str, SensorStats] = {}
    for sensor in sensors:
        r = ranges[sensor.name].range
        estimate = predicted[sensor.name].to_numpy(dtype=np.float64) * r + medians[sensor.name]
        estimates[sensor.name] = estimate
        actual = playback[sensor.name].to_numpy(dtype=np.float64)
        residuals = (actual - estimate)[~np.isnan(actual)]
        raw_sigma = _mad_sigma(residuals)
        p1, p99 = percentiles[sensor.name]
        own = reference_estimates[sensor.name].to_numpy(dtype=np.float64) * r
        own = own[np.isfinite(own)] + medians[sensor.name]
        stats[sensor.name] = SensorStats(
            median=medians[sensor.name],
            p1=p1,
            p99=p99,
            std=stds[sensor.name],
            raw_sigma=raw_sigma,
            scale=scale_with_floors(p99 - p1, raw_sigma, sensor.instrument_range),
            validation_count=len(residuals),
            bias=float(residuals.mean()) if len(residuals) else 0.0,
            nrmse=float(np.sqrt(np.mean(residuals**2)) / r) if len(residuals) else 0.0,
            estimate_median=float(np.median(own)) if len(own) else None,
            estimate_p90=float(np.percentile(own, 90)) if len(own) else None,
            scatter=(scatter or {}).get(sensor.name),
        )
    # Plan 7.3: the hold-out scored as runtime scores it, and the limits it suggests.
    ranges_used = {name: st.scale.range for name, st in stats.items()}
    di = deviation_index(playback[list(stats)], estimates, ranges_used)
    holdout_z = {
        name: tuple(
            float(v)
            for v in np.abs(
                (playback[name].to_numpy(dtype=np.float64) - estimates[name].to_numpy())
                / st.scale.sigma
            )
        )
        for name, st in stats.items()
    }
    envelope = getattr(detector, "out_of_envelope", None)
    outside = (
        np.asarray(envelope(scaled(playback)).to_numpy(), dtype=bool)
        if callable(envelope)
        else None
    )
    try:
        report = validation_report(
            di,
            int(params.get("cycle_s", 60)),
            outside,
            {name: np.asarray(z, dtype=np.float64) for name, z in holdout_z.items()},
        )
    except ValueError:
        raise TrainingError(
            "Validation blocked: no cycle of the validation period has a usable sensor. "
            "Choose a period with data in the operating mode."
        ) from None
    return TrainingResult(
        report=report,
        detector=detector,
        sensors=stats,
        training_cycles=training.cycles,
        training_retained=cleansing.kept,
        cleansing=cleansing,
        validation_cycles=validation.cycles,
        validation_retained=len(playback),
        duty=duty,
        holdout_di=tuple(float(v) for v in di),
        holdout_z=holdout_z,
    )
