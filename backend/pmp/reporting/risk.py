"""Open risk: the equipment with an active alert, by what it matters (criticality) and how soon
a limit may be reached (the urgency of its forecast), as in a risk matrix (ISO 31010).

One entry stands for each equipment: the alert whose limit is the nearest, else the highest
priority. Its case and the date to act are those of this alert; another open case of the
equipment does not look after it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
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
from pmp.cases import CaseQuery, CaseSummary, deadlines, latest_start, list_cases
from pmp.diagnostics import diagnose
from pmp.modelling import model_assets
from pmp.prognostics import Urgency, UrgencyBands, latest_for_alerts, time_left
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
    model_id: int
    priority: str | None
    raised_at: datetime
    forecast_at: datetime | None  # None: no forecast, or no trend to a limit
    urgency: Urgency | None  # as of now; None: no limit within the forecast horizon
    limit_at: datetime | None  # the earliest
    case: CaseSummary | None  # the open one that holds the alert
    other_case: CaseSummary | None  # without one: an open case of the same equipment
    lead_days: int | None  # for parts and crew: of the case, or of the likely cause
    act_by: date | None
    held_until: datetime | None  # in a planned outage: no limit is ahead while it lasts


def open_risks(
    session: Session,
    visible: Visible,
    now: datetime | None = None,
    bands: UrgencyBands | None = None,
) -> list[OpenRisk]:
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
    cases = list_cases(session, CaseQuery(open_only=True, assets=sorted(assets)))
    holding = {alert_id: case for case in cases for alert_id in case.alert_ids}
    of_asset: dict[int, CaseSummary] = {}
    for case in cases:
        of_asset.setdefault(case.asset_id, case)  # the highest priority comes first

    def entry(asset: AssetView, alert: AlertView) -> OpenRisk:
        ahead = forecasts.get(alert.id)
        left = time_left(ahead, now, bands) if ahead and ahead.valid else None
        case = holding.get(alert.id)
        return OpenRisk(
            asset_id=asset.id,
            asset_code=asset.code,
            asset_name=asset.name,
            criticality=asset.criticality.value if asset.criticality else None,
            alert_id=alert.id,
            model_id=alert.model_id,
            priority=alert.priority,
            raised_at=alert.raised_at,
            forecast_at=ahead.at if ahead and left else None,
            urgency=left.urgency if left and left.limit_at else None,
            limit_at=left.limit_at if left else None,
            case=case,
            other_case=None if case else of_asset.get(asset.id),
            lead_days=case.lead_days if case else None,
            act_by=None,
            held_until=held.get(alert.id),
        )

    worst: dict[int, OpenRisk] = {}
    for alert in alerts:
        risk = entry(assets[on[alert.model_id]], alert)
        known = worst.get(risk.asset_id)
        if known is None or _nearer(risk) < _nearer(known):
            worst[risk.asset_id] = risk
    planned = deadlines(session, [r.case for r in worst.values() if r.case], now)

    def dated(r: OpenRisk) -> OpenRisk:
        if r.limit_at is None:
            return r
        if r.case is None:
            days = _likely_days(session, r.model_id)
            return replace(r, lead_days=days, act_by=latest_start(session, r.limit_at, days))
        deadline = planned.get(r.case.id)  # none once its work is done
        return replace(r, act_by=deadline.act_by if deadline else None)

    found_risks = [dated(r) for r in worst.values()]
    return sorted(found_risks, key=lambda r: (r.criticality or "Z", *_nearer(r)))


def _likely_days(session: Session, model_id: int) -> int | None:
    """The days for parts and crew of the cause the readings name now, if they name one."""
    found = diagnose(session, model_id, trend_hours=0)
    if found.cause is None:
        return None
    code = found.cause.match.spec.code
    return next((d.mode.lead_days for d in found.modes if d.mode.spec.code == code), None)


def _nearer(r: OpenRisk) -> tuple[datetime, str, datetime]:
    return r.limit_at or NEVER, r.priority or "P9", r.raised_at
