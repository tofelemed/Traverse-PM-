"""Open risk: the equipment with an active alert, by what it matters (criticality) and how soon
a limit may be reached (the urgency of its forecast), as in a risk matrix (ISO 31010).

One entry stands for each equipment: the alert whose limit is the nearest, else the highest
priority.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from pmp.alerting import (
    AlertQuery,
    AlertState,
    AlertView,
    Severity,
    held_alerts,
    search_alerts,
)
from pmp.cases import CaseQuery, CaseSummary, deadlines, list_cases
from pmp.modelling import model_assets
from pmp.prognostics import Urgency, latest_for_alerts
from pmp.registry import AssetView, list_subtree
from pmp.reporting.indicators import Visible

NEVER = datetime.max.replace(tzinfo=UTC)


@dataclass(frozen=True)
class OpenRisk:
    asset_id: int
    asset_code: str
    asset_name: str
    criticality: str | None
    alert_id: int
    priority: str | None
    raised_at: datetime
    urgency: Urgency | None  # None: no limit within the forecast horizon, or no forecast
    limit_at: datetime | None  # the earliest
    case: CaseSummary | None
    act_by: date | None  # of the case
    held_until: datetime | None  # in a planned outage: no limit is ahead while it lasts


def open_risks(session: Session, visible: Visible, now: datetime | None = None) -> list[OpenRisk]:
    """The most critical equipment first, then the nearest limit."""
    now = now or datetime.now(UTC)
    assets = {a.id: a for a in list_subtree(session) if visible(a.path)}
    on = {m: asset_id for m, (asset_id, _) in model_assets(session).items()}
    found, _ = search_alerts(session, AlertQuery(severities=(Severity.ALERT,)), limit=1_000_000)
    alerts = [
        a
        for a in found
        if a.condition_active
        and a.state is not AlertState.OUT_OF_SERVICE
        and on[a.model_id] in assets
    ]
    held = held_alerts(session, alerts, now)
    forecasts = latest_for_alerts(session, [a.id for a in alerts if a.id not in held])
    cases: dict[int, CaseSummary] = {}
    for case in list_cases(session, CaseQuery(open_only=True, assets=sorted(assets))):
        cases.setdefault(case.asset_id, case)  # the highest priority comes first
    planned = deadlines(session, cases.values(), now)

    def entry(asset: AssetView, alert: AlertView) -> OpenRisk:
        ahead = forecasts.get(alert.id)
        limit_at = ahead.limit_at if ahead else None
        case = cases.get(asset.id)
        deadline = planned.get(case.id) if case else None
        return OpenRisk(
            asset_id=asset.id,
            asset_code=asset.code,
            asset_name=asset.name,
            criticality=asset.criticality.value if asset.criticality else None,
            alert_id=alert.id,
            priority=alert.priority,
            raised_at=alert.raised_at,
            urgency=Urgency(ahead.urgency) if ahead and limit_at else None,
            limit_at=limit_at,
            case=case,
            act_by=deadline.act_by if deadline else None,
            held_until=held.get(alert.id),
        )

    worst: dict[int, OpenRisk] = {}
    for alert in alerts:
        risk = entry(assets[on[alert.model_id]], alert)
        known = worst.get(risk.asset_id)
        if known is None or _nearer(risk) < _nearer(known):
            worst[risk.asset_id] = risk
    return sorted(worst.values(), key=lambda r: (r.criticality or "Z", *_nearer(r)))


def _nearer(r: OpenRisk) -> tuple[datetime, str, datetime]:
    return r.limit_at or NEVER, r.priority or "P9", r.raised_at
