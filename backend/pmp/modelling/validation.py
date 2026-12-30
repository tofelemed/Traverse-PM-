"""Validation report and proposed limits (FR-MOD-06, UCS §6.4, UC-05 steps 7 and 8, plan 7.3).

The validation period is played back exactly as runtime scores it, then summarised:

- per sensor: normalised RMSE (RMSE / R) and bias, already in the training statistics
- the Deviation Index of every cycle, DI = 100 x sqrt(mean q^2) over the usable sensors with
  q = |residual| / R (UCS §6.2), and its percentiles P50, P95, P99 and P99.9
- the share of cycles outside the model's envelope, for detectors that have one (AAKR)
- proposed limits: DI warning 1.2 x P99; DI alert 1.5 x P99.9 with a minimum of 10 % (DI is
  a percentage: the alert limit is never below DI 10); sensor |z| warning 3 and alert 5
- the alerts the proposed limits (DI, and |z| on every sensor) would have raised over the
  hold-out, per model-week,
  with the default alert rule (3 of 5 cycles to raise; below the limit less a 10 % deadband
  for 5 cycles to clear). The hold-out is normal operation, so each one is a false alert.
  PHI-001 §7.6: a version is accepted only at one a week or fewer, counted with the limits
  it is deployed with; a hold-out shorter than a week makes the estimate uncertain.

Alerting sits above modelling (the import contract), so the rule is simulated here rather
than taken from the alert engine; the defaults are the same (pmp.alerting.domain).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

PERCENTILES = (50.0, 95.0, 99.0, 99.9)
WARNING_FACTOR, ALERT_FACTOR, ALERT_MINIMUM = 1.2, 1.5, 10.0
SENSOR_WARNING_Z, SENSOR_ALERT_Z = 3.0, 5.0
PERSISTENCE_N, PERSISTENCE_M = 3, 5  # pmp.alerting.domain defaults
DEADBAND, CLEAR_CYCLES = 0.10, 5
MAX_FALSE_PER_WEEK = 1.0
WEEK_S = 7 * 86_400
MIN_CERTAIN_DAYS = 7.0  # a shorter hold-out gives an uncertain false-alert estimate


@dataclass(frozen=True)
class ProposedLimits:
    di_warning: float
    di_alert: float
    sensor_warning: float = SENSOR_WARNING_Z
    sensor_alert: float = SENSOR_ALERT_Z


@dataclass(frozen=True)
class ValidationReport:
    cycles: int  # validation cycles scored
    di_percentiles: dict[str, float]  # "P50", "P95", "P99", "P99.9"
    outside_envelope: float | None  # share of cycles; None: the detector has no envelope
    proposed: ProposedLimits
    alerts: int  # raised over the hold-out with the proposed limits: DI and every sensor
    alerts_per_week: float
    warning: str | None  # UC-05 8a, in plain language
    histogram: dict[str, Any] | None = None  # {"top": DI upper edge, "counts": per bin}
    holdout_days: float | None = None
    uncertain: bool = False  # the hold-out is shorter than a week

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def deviation_index(
    actual: pd.DataFrame, predicted: pd.DataFrame, ranges: Mapping[str, float]
) -> npt.NDArray[np.float64]:
    """DI per cycle over the usable sensors (actual not NaN); NaN when none is usable."""
    columns = list(actual.columns)
    r = np.array([ranges[c] for c in columns], dtype=np.float64)
    q = np.abs(actual.to_numpy(dtype=np.float64) - predicted[columns].to_numpy(dtype=np.float64))
    q = q / r
    usable = ~np.isnan(q)
    count = usable.sum(axis=1)
    total = np.where(usable, q**2, 0.0).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        di = 100.0 * np.sqrt(total / count)
    return np.asarray(np.where(count > 0, di, np.nan), dtype=np.float64)


def _round_up(value: float) -> float:
    """Limits to one decimal, rounded up so a proposal is never below its formula."""
    return math.ceil(value * 10 - 1e-9) / 10


def propose_limits(percentiles: Mapping[str, float]) -> ProposedLimits:
    """UCS §6.4. P99.9 >= P99, so the alert limit is always above the warning limit."""
    warning = max(_round_up(WARNING_FACTOR * percentiles["P99"]), 0.1)  # 0.1: a perfect fit
    alert = _round_up(max(ALERT_FACTOR * percentiles["P99.9"], ALERT_MINIMUM))
    return ProposedLimits(di_warning=warning, di_alert=alert)


def count_alerts(
    di: Sequence[float] | npt.NDArray[np.float64],
    limit: float,
    *,
    persistence_n: int = PERSISTENCE_N,
    persistence_m: int = PERSISTENCE_M,
    deadband: float = DEADBAND,
    clear_cycles: int = CLEAR_CYCLES,
) -> int:
    """How many alerts a rule raises on a series (see alert_raises)."""
    return len(
        alert_raises(
            di,
            limit,
            persistence_n=persistence_n,
            persistence_m=persistence_m,
            deadband=deadband,
            clear_cycles=clear_cycles,
        )
    )


def alert_raises(
    di: Sequence[float] | npt.NDArray[np.float64],
    limit: float,
    *,
    persistence_n: int = PERSISTENCE_N,
    persistence_m: int = PERSISTENCE_M,
    deadband: float = DEADBAND,
    clear_cycles: int = CLEAR_CYCLES,
) -> list[int]:
    """The cycles at which a rule raises an alert on a series: n of the last m cycles at or
    above the limit raises; clear after `clear_cycles` cycles below limit x (1 - deadband).
    A cycle without a value (NaN) counts as below and does not clear.

    Counted with arrays rather than cycle by cycle, so a limit can be tried many times
    (Suggest limits). It gives the cycle-by-cycle result exactly: after a clear the last
    `clear_cycles` cycles were all below the limit, so when m <= clear_cycles the window
    restarts empty, as the rule says. Otherwise the cycles are taken one by one."""
    values = np.asarray(di, dtype=np.float64)
    if persistence_m > clear_cycles or len(values) == 0:
        return _raises_by_cycle(values, limit, persistence_n, persistence_m, deadband, clear_cycles)
    finite = ~np.isnan(values)
    above = finite & (values >= limit)
    in_window = np.convolve(above.astype(np.int64), np.ones(persistence_m, np.int64))
    raises = np.flatnonzero(in_window[: len(values)] >= persistence_n)
    low = finite & (values < limit * (1 - deadband))
    index = np.arange(len(values))
    last_break = np.maximum.accumulate(np.where(low, -1, index))
    run = np.where(low, index - last_break, 0)  # cycles below in a row, ending here
    clears = np.flatnonzero(run == clear_cycles)
    found: list[int] = []
    start = 0
    while True:
        at = np.searchsorted(raises, start)
        if at == len(raises):
            return found
        raised = int(raises[at])
        found.append(raised)
        after = np.searchsorted(clears, raised, side="right")
        if after == len(clears):
            return found
        start = int(clears[after]) + 1


def _raises_by_cycle(
    di: npt.NDArray[np.float64],
    limit: float,
    persistence_n: int,
    persistence_m: int,
    deadband: float,
    clear_cycles: int,
) -> list[int]:
    """alert_raises, one cycle after another."""
    window: list[bool] = []
    raised, below = False, 0
    found: list[int] = []
    for cycle, value in enumerate(di):
        finite = not math.isnan(float(value))
        above = finite and value >= limit
        window = [*window[-(persistence_m - 1) :], above]
        if not raised:
            if sum(window) >= persistence_n:
                raised, below = True, 0
                found.append(cycle)
        elif finite and value < limit * (1 - deadband):
            below += 1
            if below >= clear_cycles:
                raised, window = False, []
        else:
            below = 0
    return found


HISTOGRAM_BINS = 30


def di_histogram(scored: npt.NDArray[np.float64], alert: float) -> dict[str, Any]:
    """Counts of validation DI over equal bins from 0 to a little above the alert limit;
    values beyond the top fall in the last bin."""
    top = round(max(alert * 1.3, 10.0), 3)
    counts, _ = np.histogram(np.clip(scored, 0.0, top), bins=HISTOGRAM_BINS, range=(0.0, top))
    return {"top": top, "counts": [int(c) for c in counts]}


def validation_report(
    di: npt.NDArray[np.float64],
    cycle_s: int,
    outside_envelope: npt.NDArray[np.bool_] | None = None,
    sensor_z: Mapping[str, npt.NDArray[np.float64]] | None = None,
) -> ValidationReport:
    """The report on the hold-out. Its false-alert estimate counts the proposed limits as a
    model starts with them: the DI rule and a |z| rule on every sensor (`sensor_z`), as the
    deploy check counts them (PHI-001 §7.6)."""
    scored = di[~np.isnan(di)]
    if len(scored) == 0:
        raise ValueError("No validation cycle could be scored")
    values = np.percentile(scored, PERCENTILES)
    percentiles = {f"P{p:g}": round(float(v), 3) for p, v in zip(PERCENTILES, values, strict=True)}
    proposed = propose_limits(percentiles)
    alerts = count_alerts(di, proposed.di_warning) + sum(
        count_alerts(z, proposed.sensor_warning) for z in (sensor_z or {}).values()
    )
    weeks = len(di) * cycle_s / WEEK_S
    per_week = round(alerts / weeks, 2) if weeks > 0 else 0.0
    days = round(len(di) * cycle_s / 86_400, 2)
    uncertain = days < MIN_CERTAIN_DAYS
    warning = acceptance_text(per_week, days)
    envelope = (
        round(float(np.mean(outside_envelope)), 4)
        if outside_envelope is not None and len(outside_envelope)
        else None
    )
    return ValidationReport(
        cycles=len(scored),
        di_percentiles=percentiles,
        outside_envelope=envelope,
        proposed=proposed,
        alerts=alerts,
        alerts_per_week=per_week,
        warning=warning,
        histogram=di_histogram(scored, proposed.di_alert),
        holdout_days=days,
        uncertain=uncertain,
    )


def acceptance_text(per_week: float, days: float) -> str | None:
    """Why a version would not be accepted, or why its estimate is uncertain; None if
    neither."""
    if per_week > MAX_FALSE_PER_WEEK:
        return (
            f"About {per_week:g} false alerts per week are expected with these limits on normal "
            "operation; at most one a week is accepted. Review the training data or raise the "
            "limits."
        )
    if days < MIN_CERTAIN_DAYS:
        return (
            f"The hold-out covers {days:g} days, less than a week, so the false-alert estimate "
            "is uncertain."
        )
    return None
