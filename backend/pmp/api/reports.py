"""Performance indicators from the case history (PHI-001 §13.2, the reports screen).

GET /api/v1/reports/indicators?scope=&start=&end=
GET /api/v1/reports/breakdown?by=month|unit|type          the same per month, unit or type
GET /api/v1/reports/repeated-findings                     failure modes that came back
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.common import can_see, not_found, utc
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.diagnostics import list_modes
from pmp.registry import find_asset
from pmp.reporting import (
    TARGET_FALSE_PER_MODEL_WEEK,
    Breakdown,
    Indicators,
    breakdown,
    case_indicators,
    repeated_findings,
)

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])
User = Annotated[SignedIn, Depends(signed_in)]
DEFAULT_DAYS = 90
MAX_DAYS = 366


class IndicatorsOut(BaseModel):
    start: datetime
    end: datetime
    scope: str | None = Field(description="the asset code the figures are limited to")
    alerts: int = Field(description="alerts raised in the window")
    false_alerts: int = Field(description="alerts in cases closed as false alerts")
    false_share: float | None = Field(description="false alerts ÷ alerts")
    model_weeks: float = Field(description="weeks each model was scored normally, summed")
    false_per_model_week: float | None
    false_target: float = Field(description="target: at most this many per model-week")
    cases_closed: int
    true_findings: int
    median_lead_h: float | None = Field(
        description="first PMP alert to the DCS alarm or failure, true findings"
    )
    lead_cases: int = Field(description="true findings with a DCS alarm or failure time")
    accuracy: float | None = Field(
        description="true findings whose confirmed mode was ranked first ÷ those ranked"
    )
    ranked: int
    median_cycle_h: float | None = Field(description="case creation to closure")
    avoided: int = Field(description="true findings acted on before a functional failure")


class GroupOut(BaseModel):
    key: str = Field(description="the month (2026-10), the unit's code or the type's code")
    label: str
    indicators: IndicatorsOut


class RepeatedFindingOut(BaseModel):
    asset_id: int
    asset_code: str
    asset_name: str
    mode_id: int
    mode: str
    count: int = Field(description="true findings of this failure mode on this equipment")
    failures: int = Field(description="of them, those that ended in a functional failure")
    first_closed: datetime
    last_closed: datetime
    case_ids: list[int]


@dataclass(frozen=True)
class _Window:
    start: datetime
    end: datetime
    scope: str | None


def _window(
    scope: Annotated[str | None, Query(description="asset code; default all you see")] = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> _Window:
    end = utc(end, "end") or datetime.now(UTC)
    start = utc(start, "start") or end - timedelta(days=DEFAULT_DAYS)
    if not start < end or end - start > timedelta(days=MAX_DAYS):
        raise ProblemError(
            400, "invalid_window", "Invalid window", f"start before end, at most {MAX_DAYS} days"
        )
    return _Window(start, end, scope)


Window = Annotated[_Window, Depends(_window)]


def _visible(session: Session, user: SignedIn, scope: str | None) -> Callable[[str], bool]:
    prefix: str | None = None
    if scope:
        asset = find_asset(session, scope)
        if asset is None or not can_see(user, asset.path):
            raise not_found("Asset")
        prefix = asset.path

    def visible(path: str) -> bool:
        inside = prefix is None or path == prefix or path.startswith(prefix + ".")
        return inside and can_see(user, path)

    return visible


def _out(found: Indicators, scope: str | None) -> IndicatorsOut:
    return IndicatorsOut(
        start=found.start,
        end=found.end,
        scope=scope,
        alerts=found.alerts,
        false_alerts=found.false_alerts,
        false_share=found.false_share,
        model_weeks=found.model_weeks,
        false_per_model_week=found.false_per_model_week,
        false_target=TARGET_FALSE_PER_MODEL_WEEK,
        cases_closed=found.cases_closed,
        true_findings=found.true_findings,
        median_lead_h=found.median_lead_h,
        lead_cases=len(found.lead_times_h),
        accuracy=found.accuracy,
        ranked=found.ranked,
        median_cycle_h=found.median_cycle_h,
        avoided=found.avoided,
    )


@router.get(
    "/indicators",
    response_model=IndicatorsOut,
    summary="Case-history performance indicators (PHI-001 §13.2)",
)
def get_indicators(request: Request, user: User, window: Window) -> IndicatorsOut:
    with database_of(request).session() as session:
        visible = _visible(session, user, window.scope)
        return _out(case_indicators(session, window.start, window.end, visible), window.scope)


@router.get(
    "/breakdown",
    response_model=list[GroupOut],
    summary="The indicators per month, unit or equipment type",
)
def get_breakdown(request: Request, user: User, window: Window, by: Breakdown) -> list[GroupOut]:
    with database_of(request).session() as session:
        visible = _visible(session, user, window.scope)
        return [
            GroupOut(key=g.key, label=g.label, indicators=_out(g.indicators, window.scope))
            for g in breakdown(session, window.start, window.end, visible, by)
        ]


@router.get(
    "/repeated-findings",
    response_model=list[RepeatedFindingOut],
    summary="Failure modes confirmed more than once on the same equipment",
)
def get_repeated_findings(request: Request, user: User, window: Window) -> list[RepeatedFindingOut]:
    with database_of(request).session() as session:
        visible = _visible(session, user, window.scope)
        found = repeated_findings(session, window.start, window.end, visible)
        names = {m.id: m.spec.name for m in list_modes(session, include_retired=True)}
    return [
        RepeatedFindingOut(
            asset_id=r.asset_id,
            asset_code=r.asset_code,
            asset_name=r.asset_name,
            mode_id=r.mode_id,
            mode=names.get(r.mode_id, f"Failure mode {r.mode_id}"),
            count=r.count,
            failures=r.failures,
            first_closed=r.first_closed,
            last_closed=r.last_closed,
            case_ids=list(r.case_ids),
        )
        for r in found
    ]
