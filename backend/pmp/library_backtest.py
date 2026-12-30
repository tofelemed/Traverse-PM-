"""Back-testing the failure-mode library against known faults (ISO 13379-1).

A failure mode is only useful if it is named when its fault is there. Each model is trained
as `pmp compare` trains it and scores the period after its hold-out. From the first alert
in a fault to the fault's end, every cycle is diagnosed as the screen would do it, and the
report says how often the right mode came first, and how often among the first two.

Two modes that overall values cannot tell apart, such as imbalance and misalignment, show as
right among the first two and not first: that calls for a spectrum, not for other weights.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from pmp.core import Database
from pmp.diagnostics import ModeSpec, Reading, list_modes, match_mode, rank
from pmp.evaluation import Event
from pmp.modelling import Candidate, Trial, alert_raises, run_trials
from pmp.registry import find_asset, list_tags


@dataclass(frozen=True)
class FaultResult:
    event: Event
    cycles: int  # diagnosed, from the first alert to the end; 0: no alert was raised
    first: float  # share of them with the right mode in first place
    among_two: float
    confused_with: str | None  # the wrong mode most often in first place


@dataclass(frozen=True)
class LibraryBacktest:
    results: tuple[FaultResult, ...]
    unknown: tuple[Event, ...]  # their mode is not in the library of the equipment's type

    @property
    def diagnosed(self) -> list[FaultResult]:
        return [r for r in self.results if r.cycles]


def backtest_library(
    database: Database,
    models: Sequence[tuple[str, str]],
    candidate: Candidate,
    events: Sequence[Event],
    end: datetime,
    start: datetime | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> LibraryBacktest:
    """Diagnose every event that names its failure mode, on (asset, model name). That
    includes events a model should not alert on, such as a badly tuned loop: once it does,
    the engineer should be told that it is not the equipment."""
    results: list[FaultResult] = []
    unknown: list[Event] = []
    for asset_code, name in models:
        faults = [e for e in events if e.asset == asset_code and e.failure_mode]
        if not faults:
            continue
        with database.session() as session:
            asset = find_asset(session, asset_code)
            kind = asset.asset_type_code if asset else None
            modes = [m.spec for m in list_modes(session, kind)] if kind else []
            known = {m.code for m in modes}
            unknown += [e for e in faults if e.failure_mode not in known]
            faults = [e for e in faults if e.failure_mode in known]
            if not faults:
                continue
            roles = {t.source_name: t.role_code for t in list_tags(session, asset_code)}
            (trial,) = run_trials(session, asset_code, name, [candidate], start, end)
        results += [judge_fault(trial, roles, modes, e) for e in faults]
        progress(asset_code)
    return LibraryBacktest(tuple(results), tuple(unknown))


def judge_fault(
    trial: Trial, roles: Mapping[str, str | None], modes: Sequence[ModeSpec], event: Event
) -> FaultResult:
    raised = alert_raises(trial.di, trial.deployable.di)
    for name, z in trial.sensor_z.items():
        raised += alert_raises(np.abs(z), trial.deployable.sensors[name])
    alerts = [i for i in raised if event.start <= trial.times[i] <= event.end]
    if not alerts:
        return FaultResult(event, 0, 0.0, 0.0, None)
    warning = trial.limits.sensor_warning / trial.limits.sensor_alert
    places: list[int] = []
    wrong: Counter[str] = Counter()
    for i in range(min(alerts), len(trial.times)):
        if trial.times[i] > event.end:
            break
        if np.isnan(trial.di[i]):
            continue
        readings = {
            role: Reading(
                float(z[i]), bool(np.isfinite(z[i])), warning * trial.deployable.sensors[n]
            )
            for n, z in trial.sensor_z.items()
            if (role := roles.get(n)) is not None
        }
        order = [m.spec.code for m in rank([match_mode(mode, readings) for mode in modes])]
        places.append(order.index(event.failure_mode))
        if places[-1]:
            wrong[order[0]] += 1
    found = np.array(places)
    return FaultResult(
        event,
        len(places),
        float(np.mean(found == 0)),
        float(np.mean(found <= 1)),
        wrong.most_common(1)[0][0] if wrong else None,
    )


def format_backtest(result: LibraryBacktest) -> list[str]:
    """The back-test as plain text lines."""
    lines = [
        f"Failure modes named from the first alert to the end of {len(result.results)} faults",
        "",
        f"  {'':<16} {'failure mode':<30} {'first':>6} {'first two':>10}  most often taken for",
    ]
    for r in result.results:
        head = f"  {r.event.asset:<16} {r.event.failure_mode:<30}"
        if r.cycles:
            lines.append(f"{head} {r.first:>6.0%} {r.among_two:>10.0%}  {r.confused_with or '—'}")
        else:
            lines.append(f"{head} no alert was raised")
    if result.diagnosed:
        first = statistics.fmean(r.first for r in result.diagnosed)
        two = statistics.fmean(r.among_two for r in result.diagnosed)
        lines += ["", f"  {'Mean':<47} {first:>6.0%} {two:>10.0%}"]
    for e in result.unknown:
        lines.append(f"  {e.asset}: {e.failure_mode!r} is not in the library of its type")
    return lines
