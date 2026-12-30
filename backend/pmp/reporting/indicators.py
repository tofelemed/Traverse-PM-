"""Performance indicators from the case history (PHI-001 §13.2, reports screen).

| Indicator                 | Definition                                                     |
| ------------------------- | -------------------------------------------------------------- |
| False-alert rate          | false alerts ÷ alerts, and false alerts per model-week          |
| Early-warning lead time   | first PMP alert to the DCS alarm or failure, true findings      |
| Diagnostic accuracy       | true findings whose confirmed mode was ranked first ÷ those     |
|                           | with a ranking                                                  |
| Case cycle time           | creation to closure                                             |
| Avoided events            | true findings acted on before a functional failure              |

The window counts cases closed in it and alerts raised in it. A false alert is an alert in
a case closed as a false alert. Model-weeks are the cycles each model was scored normally
(Running) in the window: a model paused, out of service or not yet deployed adds none.
Every figure is limited to the part of the plant the caller sees.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from pmp.alerting import AlertQuery, search_alerts
from pmp.cases import Outcome, closed_cases
from pmp.modelling import asset_path, list_models
from pmp.scoring import running_cycles

WEEK_S = 7 * 86_400
TARGET_FALSE_PER_MODEL_WEEK = 1.0  # PHI-001 §13.2 target direction: ≤ 1 per model-week


@dataclass(frozen=True)
class Indicators:
    start: datetime
    end: datetime
    alerts: int
    false_alerts: int
    model_weeks: float
    cases_closed: int
    true_findings: int
    lead_times_h: tuple[float, ...]  # one per true finding with a DCS alarm or failure time
    ranked: int  # true findings whose snapshot ranked a failure mode
    ranked_first: int  # of those, the confirmed mode was ranked first
    cycle_times_h: tuple[float, ...]
    avoided: int  # true findings with no functional failure recorded

    @property
    def false_share(self) -> float | None:
        return self.false_alerts / self.alerts if self.alerts else None

    @property
    def false_per_model_week(self) -> float | None:
        return self.false_alerts / self.model_weeks if self.model_weeks else None

    @property
    def median_lead_h(self) -> float | None:
        return statistics.median(self.lead_times_h) if self.lead_times_h else None

    @property
    def accuracy(self) -> float | None:
        return self.ranked_first / self.ranked if self.ranked else None

    @property
    def median_cycle_h(self) -> float | None:
        return statistics.median(self.cycle_times_h) if self.cycle_times_h else None


def _hours(delta: timedelta) -> float:
    return delta.total_seconds() / 3600


def case_indicators(
    session: Session, start: datetime, end: datetime, visible: Callable[[str], bool]
) -> Indicators:
    """The PHI-001 §13.2 indicators for [start, end), within what `visible` allows (an
    asset path test)."""
    paths: dict[int, str] = {}  # model id -> asset path
    cycle_s: dict[int, tuple[int, int]] = {}  # version id -> (model id, scoring cycle)
    for model in list_models(session):
        paths[model.id] = asset_path(session, model.asset_code) or ""
        for v in model.versions:
            cycle_s[v.id] = (model.id, int(v.params.get("cycle_s", 60)))

    raised, _ = search_alerts(
        session,
        AlertQuery(open_only=False, raised_after=start, raised_before=end),
        limit=1_000_000,
    )
    alerts = [a for a in raised if visible(paths[a.model_id])]

    cases = [c for c in closed_cases(session, start, end) if visible(c.asset_path)]
    false_alerts = sum(len(c.alert_ids) for c in cases if c.outcome is Outcome.FALSE_ALERT)
    findings = [c for c in cases if c.outcome is Outcome.TRUE_FINDING]
    leads = []
    for c in findings:
        ends = [t for t in (c.dcs_alarm_at, c.functional_failure_at) if t is not None]
        if ends and c.first_alert_at is not None:
            leads.append(round(_hours(min(ends) - c.first_alert_at), 2))
    ranked = [c for c in findings if c.ranked_first is not None]

    seconds = 0.0
    for version_id, count in running_cycles(session, start, end).items():
        model_id, cycle = cycle_s[version_id]
        if visible(paths[model_id]):
            seconds += count * cycle

    return Indicators(
        start=start,
        end=end,
        alerts=len(alerts),
        false_alerts=false_alerts,
        model_weeks=seconds / WEEK_S,
        cases_closed=len(cases),
        true_findings=len(findings),
        lead_times_h=tuple(leads),
        ranked=len(ranked),
        ranked_first=sum(1 for c in ranked if c.ranked_first == c.confirmed_mode_id),
        cycle_times_h=tuple(round(_hours(c.closed_at - c.created_at), 2) for c in cases),
        avoided=sum(1 for c in findings if c.functional_failure_at is None),
    )
