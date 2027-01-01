"""The trained duty range: cycles at a duty the model never saw are not scored.

A model knows the machine only at the duties it was trained at. ISO 17359 asks for baselines
at the operating conditions they are compared with: at a load far below the trained ones
every estimate is an extrapolation, and the deviation says nothing about the machine.

params.duty_sensors of a model definition names the sensors that describe the duty, such as
speed or a set point. A cycle is not scored while one of them is outside its trained range, P1 to
P99 of the training data widened on each side by a tenth of the sensor's range. A duty
sensor without a usable value does not stop scoring: the duty is unknown then, and a lost
instrument should not hide the machine.

Name only what the process sets, such as the speed or a set point. A sensor that a fault
moves, such as a bearing temperature or the flow of a worn pump, would stop the scoring exactly
when it is needed; the model builder warns of one that is a symptom in the failure-mode library.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import numpy as np
import numpy.typing as npt
import pandas as pd

MARGIN = 0.10  # x the sensor's range

DutyRange = tuple[float, float]


def duty_range(p1: float, p99: float, value_range: float) -> DutyRange:
    return p1 - MARGIN * value_range, p99 + MARGIN * value_range


def outside_duty(value: float | None, limits: DutyRange) -> bool:
    return value is not None and not limits[0] <= value <= limits[1]


def outside_duty_frame(
    frame: pd.DataFrame, ranges: Mapping[str, DutyRange]
) -> npt.NDArray[np.bool_]:
    """Per row, whether any duty sensor is outside its range (NaN: not usable, not outside)."""
    outside = np.zeros(len(frame), dtype=bool)
    for name, (low, high) in ranges.items():
        values = frame[name].to_numpy(dtype=np.float64)
        with np.errstate(invalid="ignore"):
            outside |= (values < low) | (values > high)
    return outside


def duty_sensors(params: Mapping[str, object]) -> tuple[str, ...]:
    """The names in params.duty_sensors, which check_definition has checked."""
    named = params.get("duty_sensors") or ()
    return tuple(str(n) for n in named) if isinstance(named, Iterable) else ()
