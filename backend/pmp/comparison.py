"""Comparing algorithms on the same models, data and fault history (plan step 6).

Every candidate is trained on the definition of an existing model and scores the period
after its hold-out (pmp.modelling.trials). The alerts it would have raised are then
compared with the fault history by the rules of pmp.evaluation: an alert between a fault's
start and its end finds it, and any other alert is false, including one caused by a failed
instrument. Two readings are given, because either alone can mislead:

- as deployed: at the Deviation Index alert limit training proposes for the candidate, with
  the default persistence and deadband; and with the alert rule on every sensor as well, at
  the limits Suggest limits gives, without which such a version would not be accepted
- at equal false alerts: all limits of a candidate are multiplied by one factor, the
  smallest at which it stays within the target of false alerts per model-week. What it
  still finds there does not depend on how strict its proposed limits happen to be. The
  factor is chosen on the evaluated period itself, so this ranks candidates and does not
  predict performance.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from pmp.core import Database
from pmp.evaluation import TARGET_FALSE_PER_MODEL_WEEK, WEEK, Event
from pmp.modelling import Candidate, Trial, alert_raises, run_trials

FACTORS = tuple(float(f) for f in np.geomspace(0.25, 16, 73))


@dataclass(frozen=True)
class Verdict:
    """What one set of limits finds and raises in vain, over all models."""

    lead_times: Mapping[Event, timedelta | None]  # None: missed
    false_alerts: int
    model_weeks: float

    @property
    def found(self) -> int:
        return sum(lead is not None for lead in self.lead_times.values())

    @property
    def median_lead(self) -> timedelta | None:
        leads = [t.total_seconds() for t in self.lead_times.values() if t is not None]
        return timedelta(seconds=statistics.median(leads)) if leads else None

    @property
    def false_per_model_week(self) -> float:
        return self.false_alerts / self.model_weeks if self.model_weeks else 0.0


@dataclass(frozen=True)
class CandidateResult:
    candidate: Candidate
    trials: tuple[Trial, ...]
    as_deployed: Verdict  # the Deviation Index rule alone
    with_sensor_rules: Verdict
    equal_false: Verdict | None  # None: the target is not met at any factor tried
    factor: float | None


@dataclass(frozen=True)
class Comparison:
    results: tuple[CandidateResult, ...]
    faults: tuple[Event, ...]
    models: int


def compare(
    database: Database,
    models: Sequence[tuple[str, str]],
    candidates: Sequence[Candidate],
    events: Sequence[Event],
    end: datetime,
    start: datetime | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> Comparison:
    """Try every candidate on every (asset, model name)."""
    trials: dict[int, list[Trial]] = {i: [] for i in range(len(candidates))}
    for asset, name in models:
        with database.session() as session:
            for i, trial in enumerate(run_trials(session, asset, name, candidates, start, end)):
                trials[i].append(trial)
        progress(asset)
    return judge([(c, trials[i]) for i, c in enumerate(candidates)], events)


def judge(
    tried: Sequence[tuple[Candidate, Sequence[Trial]]], events: Sequence[Event]
) -> Comparison:
    results = []
    faults: tuple[Event, ...] = ()
    for candidate, trials in tried:
        as_deployed = _verdict(trials, events)
        faults = tuple(as_deployed.lead_times)
        equal = next(
            (
                (factor, verdict)
                for factor in FACTORS
                if (verdict := _verdict(trials, events, factor)).false_per_model_week
                <= TARGET_FALSE_PER_MODEL_WEEK
            ),
            None,
        )
        results.append(
            CandidateResult(
                candidate=candidate,
                trials=tuple(trials),
                as_deployed=as_deployed,
                with_sensor_rules=_verdict(trials, events, sensors=True),
                equal_false=equal[1] if equal else None,
                factor=equal[0] if equal else None,
            )
        )
    return Comparison(tuple(results), faults, len(tried[0][1]) if tried else 0)


def _verdict(
    trials: Sequence[Trial], events: Sequence[Event], factor: float = 1.0, sensors: bool = False
) -> Verdict:
    leads: dict[Event, timedelta | None] = {}
    false_alerts, weeks = 0, 0.0
    for trial in trials:
        if len(trial.times) < 2:
            continue
        start, last = trial.times[0].to_pydatetime(), trial.times[-1].to_pydatetime()
        weeks += (last - start) / WEEK
        faults = [
            e
            for e in events
            if e.detectable and e.asset == trial.asset and e.end > start and e.start <= last
        ]
        leads.update(dict.fromkeys(faults))
        if sensors:
            raised = alert_raises(trial.di, factor * trial.deployable.di)
            for name, z in trial.sensor_z.items():
                raised += alert_raises(np.abs(z), factor * trial.deployable.sensors[name])
        else:
            raised = alert_raises(trial.di, factor * trial.limits.di_alert)
        for cycle in sorted(raised):
            at = trial.times[cycle]
            fault = next((e for e in faults if e.start <= at <= e.end), None)
            if fault is None:
                false_alerts += 1
            elif leads[fault] is None:
                leads[fault] = fault.end - at
    return Verdict(leads, false_alerts, weeks)


def scored_period(result: Comparison) -> tuple[datetime, datetime] | None:
    """From the first to the last cycle scored, over all models; None: nothing was scored."""
    times = [t.times for r in result.results for t in r.trials if len(t.times)]
    if not times:
        return None
    return min(t[0] for t in times).to_pydatetime(), max(t[-1] for t in times).to_pydatetime()


def as_record(result: Comparison) -> dict[str, Any]:
    """The comparison as JSON, to store. Warning times are in hours, in the order of the
    faults; null: missed."""

    def hours(value: timedelta | None) -> float | None:
        return None if value is None else round(value / timedelta(hours=1), 2)

    def reading(verdict: Verdict) -> dict[str, Any]:
        return {
            "found": verdict.found,
            "median_lead_h": hours(verdict.median_lead),
            "false_per_model_week": round(verdict.false_per_model_week, 4),
            "lead_h": [hours(verdict.lead_times[f]) for f in result.faults],
        }

    def error(trials: Sequence[Trial]) -> float | None:
        mean = statistics.fmean(t.nrmse for t in trials) if trials else math.nan
        return round(mean, 5) if math.isfinite(mean) else None

    return {
        "target_false_per_model_week": TARGET_FALSE_PER_MODEL_WEEK,
        "faults": [{"asset": f.asset, "description": f.description} for f in result.faults],
        "candidates": [
            {
                "algorithm": r.candidate.algorithm,
                "label": r.candidate.label,
                "nrmse": error(r.trials),
                "di_only": reading(r.as_deployed),
                "with_sensor_rules": reading(r.with_sensor_rules),
                "equal_false": None if r.equal_false is None else reading(r.equal_false),
            }
            for r in result.results
        ],
    }


def _days(value: timedelta | None) -> str:
    return "missed" if value is None else f"{value / timedelta(days=1):.1f} d"


def format_comparison(result: Comparison) -> list[str]:
    """The comparison as plain text lines."""
    labels = [r.candidate.label for r in result.results]
    width = max([len(x) for x in labels] + [9])
    total = len(result.faults)
    head = f"  {'':<{width}}  {'found':>7} {'median lead':>12} {'false/model-week':>17}"

    def line(label: str, verdict: Verdict | None, factor: float | None = None) -> str:
        if verdict is None:
            return f"  {label:<{width}}  the false-alert target is not met at any limit tried"
        lead = "—" if verdict.median_lead is None else _days(verdict.median_lead)
        note = f"   limits x {factor:.2f}" if factor else ""
        return (
            f"  {label:<{width}}  {f'{verdict.found}/{total}':>7} {lead:>12} "
            f"{verdict.false_per_model_week:>17.2f}{note}"
        )

    lines = [
        f"Comparison on {result.models} models and {total} detectable faults",
        "",
        "As deployed: Deviation Index rule at the proposed limit",
        head,
        *(line(r.candidate.label, r.as_deployed) for r in result.results),
        "",
        "As deployed, with the alert rule on every sensor and the suggested limits",
        head,
        *(line(r.candidate.label, r.with_sensor_rules) for r in result.results),
        "",
        f"At equal false alerts (at most {TARGET_FALSE_PER_MODEL_WEEK:g} per model-week)",
        head,
        *(line(r.candidate.label, r.equal_false, r.factor) for r in result.results),
        "",
        "Behaviour of the algorithm (means over the models)",
        f"  {'':<{width}}  {'NRMSE':>7} {'following':>10} {'spillover':>10} "
        f"{'training':>9} {'per cycle':>10}",
    ]
    for r in result.results:
        mean = {
            key: statistics.fmean(getattr(t, key) for t in r.trials) if r.trials else float("nan")
            for key in ("nrmse", "following", "spillover", "training_s", "cycle_ms")
        }
        lines.append(
            f"  {r.candidate.label:<{width}}  {mean['nrmse']:>7.3f} {mean['following']:>10.2f} "
            f"{mean['spillover']:>10.2f} {mean['training_s']:>7.1f} s {mean['cycle_ms']:>7.1f} ms"
        )
    lines += ["", "Warning before each fault, as deployed (at equal false alerts)"]
    for fault in result.faults:
        lines.append(f"  {fault.asset}  {fault.description}")
        for r in result.results:
            equal = "—" if r.equal_false is None else _days(r.equal_false.lead_times[fault])
            lines.append(
                f"    {r.candidate.label:<{width}}  "
                f"{_days(r.as_deployed.lead_times[fault]):>8}  ({equal})"
            )
    return lines
