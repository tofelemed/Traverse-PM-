"""Performance indicators from the case history (PHI-001 §13.2, reports screen).

| Indicator                 | Definition                                                     |
| ------------------------- | -------------------------------------------------------------- |
| False-alert rate          | alerts judged false ÷ alerts judged, and per model-week         |
| Early-warning lead time   | the alert to the DCS alarm or failure, true findings; below 0   |
|                           | when the alert came later                                       |
| Diagnostic accuracy       | true findings whose confirmed mode was ranked first ÷ those     |
|                           | with a ranking                                                  |
| Case cycle time           | creation to closure                                             |
| Failures                  | announced before, announced late, or missed (no alert)          |
| Avoided events            | true findings the analyst marked as avoided: work was done and  |
|                           | no failure came                                                 |
| Value                     | the sum of the estimates given with true findings               |

The window counts cases closed in it and alerts raised in it. Warnings are counted apart:
nobody has to judge them. An alert is judged by the outcome of its case, or by hand when it
ended without one (pmp.alerting.judge); alerts not judged yet are in neither side of the
rate, which is why the number judged is always shown with it. Model-weeks are the cycles each
model was scored normally (Running) in the window: a model paused, out of service or not yet
deployed adds none. Every figure is limited to the part of the plant the caller sees.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from pmp.alerting import Judgement, RaisedAlerts, Severity, alerts_raised
from pmp.cases import Announcement, ClosedCase, Outcome, closed_cases
from pmp.core import plant_time_zone
from pmp.modelling import model_assets, version_cycles
from pmp.registry import AssetLevel, asset_places, list_asset_types, list_subtree
from pmp.scoring import running_cycles

WEEK_S = 7 * 86_400
NO_GROUP = ("", "Not assigned")  # equipment without a unit above it, or without a type
TARGET_FALSE_PER_MODEL_WEEK = 1.0  # PHI-001 §13.2 target direction: ≤ 1 per model-week


@dataclass(frozen=True)
class Indicators:
    start: datetime
    end: datetime
    alerts: int
    warnings: int
    judged: int  # of the alerts, those someone judged
    false_alerts: int
    model_weeks: float
    cases_closed: int
    true_findings: int
    lead_times_h: tuple[float, ...]  # one per true finding with a DCS alarm or failure time
    first_lead_times_h: tuple[float, ...]  # the same from the first deviation
    ranked: int  # true findings whose snapshot ranked a failure mode
    ranked_first: int  # of those, the confirmed mode was ranked first
    cycle_times_h: tuple[float, ...]
    avoided: int
    failures: dict[Announcement, int]
    value: float  # the sum of the estimates
    valued: int  # true findings with an estimate

    @property
    def false_share(self) -> float | None:
        return self.false_alerts / self.judged if self.judged else None

    @property
    def false_per_model_week(self) -> float | None:
        """None as well while no alert of the window has been judged: 0 would say that none
        was false."""
        if not self.model_weeks or (self.alerts and not self.judged):
            return None
        return self.false_alerts / self.model_weeks

    @property
    def median_lead_h(self) -> float | None:
        return statistics.median(self.lead_times_h) if self.lead_times_h else None

    @property
    def median_first_lead_h(self) -> float | None:
        return statistics.median(self.first_lead_times_h) if self.first_lead_times_h else None

    @property
    def detected_late(self) -> int:
        return sum(1 for h in self.lead_times_h if h < 0)

    @property
    def accuracy(self) -> float | None:
        return self.ranked_first / self.ranked if self.ranked else None

    @property
    def median_cycle_h(self) -> float | None:
        return statistics.median(self.cycle_times_h) if self.cycle_times_h else None


def _hours(delta: timedelta) -> float:
    return delta.total_seconds() / 3600


Visible = Callable[[str], bool]  # an asset path test: the part of the plant the caller sees


@dataclass(frozen=True)
class _Evidence:
    """What happened in a period, each entry with the path of its equipment."""

    alerts: list[tuple[str, RaisedAlerts]]
    cases: list[ClosedCase]
    scored: list[tuple[str, float]]  # seconds a model version was scored normally

    def within(self, inside: Visible) -> _Evidence:
        return _Evidence(
            [(p, a) for p, a in self.alerts if inside(p)],
            [c for c in self.cases if inside(c.asset_path)],
            [(p, s) for p, s in self.scored if inside(p)],
        )

    @property
    def empty(self) -> bool:
        return not (self.alerts or self.cases or self.scored)


class _Models:
    """The equipment path of every model, and the scoring cycle of every version."""

    def __init__(self, session: Session) -> None:
        self.paths: dict[int, str] = {}
        self.versions: dict[int, tuple[str, int]] = {}
        on = model_assets(session)
        places = asset_places(session, {asset_id for asset_id, _ in on.values()})
        self.paths = {m: places[asset_id].path for m, (asset_id, _) in on.items()}
        for version_id, model_id, cycle_s in version_cycles(session):
            self.versions[version_id] = (self.paths[model_id], cycle_s)


def _evidence(session: Session, models: _Models, start: datetime, end: datetime) -> _Evidence:
    scored = []
    for version_id, count in running_cycles(session, start, end).items():
        path, cycle = models.versions[version_id]
        scored.append((path, float(count * cycle)))
    return _Evidence(
        [(models.paths[a.model_id], a) for a in alerts_raised(session, start, end)],
        closed_cases(session, start, end),
        scored,
    )


def _indicators(start: datetime, end: datetime, found: _Evidence) -> Indicators:
    alerts = [a for _, a in found.alerts if a.severity is Severity.ALERT]
    findings = [c for c in found.cases if c.outcome is Outcome.TRUE_FINDING]
    values = [c.value_estimate for c in findings if c.value_estimate is not None]
    ranked = [c for c in findings if c.ranked_first is not None]
    return Indicators(
        start=start,
        end=end,
        alerts=sum(a.count for a in alerts),
        warnings=sum(a.count for _, a in found.alerts if a.severity is Severity.WARNING),
        judged=sum(a.count for a in alerts if a.judgement is not None),
        false_alerts=sum(a.count for a in alerts if a.judgement is Judgement.FALSE),
        model_weeks=sum(s for _, s in found.scored) / WEEK_S,
        cases_closed=len(found.cases),
        true_findings=len(findings),
        lead_times_h=tuple(c.lead_h for c in findings if c.lead_h is not None),
        first_lead_times_h=tuple(c.first_lead_h for c in findings if c.first_lead_h is not None),
        ranked=len(ranked),
        ranked_first=sum(1 for c in ranked if c.ranked_first == c.confirmed_mode_id),
        cycle_times_h=tuple(round(_hours(c.closed_at - c.created_at), 2) for c in found.cases),
        avoided=sum(1 for c in findings if c.avoided),
        failures={kind: sum(1 for c in findings if c.failure is kind) for kind in Announcement},
        value=sum(values),
        valued=len(values),
    )


def case_indicators(
    session: Session, start: datetime, end: datetime, visible: Visible
) -> Indicators:
    """The PHI-001 §13.2 indicators for [start, end), within what `visible` allows."""
    found = _evidence(session, _Models(session), start, end)
    return _indicators(start, end, found.within(visible))


class Breakdown(StrEnum):
    MONTH = "month"  # calendar months in the plant's time zone, cut to the window
    UNIT = "unit"
    TYPE = "type"  # equipment type


@dataclass(frozen=True)
class Group:
    key: str  # "2026-10", a unit code or a type code
    label: str
    indicators: Indicators


def breakdown(
    session: Session, start: datetime, end: datetime, visible: Visible, by: Breakdown
) -> list[Group]:
    """The indicators per month, unit or equipment type. Every month of the window is
    listed; a unit or type is when something happened or was scored there."""
    models = _Models(session)
    if by is Breakdown.MONTH:
        return [
            Group(
                key,
                key,
                _indicators(low, high, _evidence(session, models, low, high).within(visible)),
            )
            for key, low, high in _months(start, end, ZoneInfo(plant_time_zone(session)))
        ]
    groups = _groups(session, by)
    everything = _evidence(session, models, start, end).within(visible)
    out = []
    ordered = sorted(set(groups.values()), key=lambda g: (g[1], g[0]))
    for group in [*ordered, NO_GROUP]:  # nothing is left out, so the parts add up

        def inside(path: str, group: tuple[str, str] = group) -> bool:
            return groups.get(path, NO_GROUP) == group

        key, label = group
        part = everything.within(inside)
        if not part.empty:
            out.append(Group(key, label, _indicators(start, end, part)))
    return out


def _months(start: datetime, end: datetime, zone: ZoneInfo) -> list[tuple[str, datetime, datetime]]:
    out = []
    low = start
    while low < end:
        local = low.astimezone(zone)
        year, month = divmod(local.year * 12 + local.month, 12)  # the month after this one
        high = min(datetime(year, month + 1, 1, tzinfo=zone).astimezone(UTC), end)
        out.append((f"{local:%Y-%m}", low, high))
        low = high
    return out


def _groups(session: Session, by: Breakdown) -> dict[str, tuple[str, str]]:
    """(key, label) of each asset path: its unit, or the type of the equipment."""
    names = {t.code: t.name for t in list_asset_types(session)} if by is Breakdown.TYPE else {}
    out: dict[str, tuple[str, str]] = {}
    for asset in list_subtree(session):  # parents come before their children
        if by is Breakdown.UNIT and asset.level is AssetLevel.UNIT:
            out[asset.path] = (asset.code, asset.name)
        elif by is Breakdown.TYPE and asset.asset_type_code:
            out[asset.path] = (asset.asset_type_code, names[asset.asset_type_code])
        elif (parent := asset.path.rpartition(".")[0]) in out:
            out[asset.path] = out[parent]
    return out


@dataclass(frozen=True)
class RepeatedFinding:
    asset_id: int
    asset_code: str
    asset_name: str
    mode_id: int
    count: int
    failures: int  # of them, those that ended in a functional failure
    first_closed: datetime
    last_closed: datetime
    case_ids: tuple[int, ...]  # oldest first


def repeated_findings(
    session: Session, start: datetime, end: datetime, visible: Visible
) -> list[RepeatedFinding]:
    """Equipment on which the same failure mode was confirmed more than once: the repair
    may not have removed the cause. The most frequent first."""
    found: dict[tuple[str, int], list[ClosedCase]] = {}
    for case in closed_cases(session, start, end):
        if case.outcome is Outcome.TRUE_FINDING and case.confirmed_mode_id is not None:
            found.setdefault((case.asset_path, case.confirmed_mode_id), []).append(case)
    assets = {a.path: a for a in list_subtree(session)}
    out = [
        RepeatedFinding(
            asset_id=assets[path].id,
            asset_code=assets[path].code,
            asset_name=assets[path].name,
            mode_id=mode,
            count=len(cases),
            failures=sum(1 for c in cases if c.functional_failure_at is not None),
            first_closed=cases[0].closed_at,
            last_closed=cases[-1].closed_at,
            case_ids=tuple(c.id for c in cases),
        )
        for (path, mode), cases in found.items()
        if len(cases) > 1 and visible(path)
    ]
    return sorted(out, key=lambda r: (-r.count, -r.last_closed.timestamp()))
