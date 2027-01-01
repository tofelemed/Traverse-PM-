"""Past cases that found the same failure mode (FR-DIA-05, FR-CAS-04).

What was found and learned the last time is the quickest help with a deviation. A failure
mode belongs to one equipment type, so cases with the same mode are on the same kind of
equipment.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, case, select
from sqlalchemy.orm import Session

from pmp.alerting import AlertQuery, search_alerts
from pmp.cases.domain import CaseStatus, Outcome, case_number
from pmp.cases.models import CaseRow
from pmp.cases.service import CaseDetail, named_causes
from pmp.diagnostics import diagnose, list_modes
from pmp.modelling import list_models
from pmp.registry import AssetView, asset_codes, get_asset_by_id

ENDED = (CaseStatus.CLOSED, CaseStatus.CANCELLED)


@dataclass(frozen=True)
class SimilarCase:
    id: int
    number: str
    asset_id: int
    asset_code: str
    closed_at: datetime
    found: str  # the failure mode's name
    lessons: str | None


def similar_to_case(
    session: Session, of: CaseDetail, within: Select[int], limit: int
) -> list[SimilarCase]:
    """By the mode the case confirmed; while it is open, by the causes its models name."""
    if of.confirmed_mode_id is not None:
        modes = {of.confirmed_mode_id}
    else:
        modes = set() if of.status in ENDED else set(named_causes(of.snapshot))
    asset = get_asset_by_id(session, of.asset_id)
    return _found_before(session, asset, modes, within, limit, leave_out=of.id)


def similar_to_equipment(
    session: Session, asset: AssetView, within: Select[int], limit: int
) -> list[SimilarCase]:
    """By the likely causes of the equipment's models that have an active alert."""
    models = tuple(m.id for m in list_models(session, asset.code))
    alerts, _ = search_alerts(session, AlertQuery(model_ids=models)) if models else ([], None)
    modes = set()
    for model_id in {a.model_id for a in alerts if a.condition_active}:
        found = diagnose(session, model_id, trend_hours=0)
        if found.cause is not None:
            named = found.cause.match.spec.code
            modes |= {d.mode.id for d in found.modes if d.mode.spec.code == named}
    return _found_before(session, asset, modes, within, limit)


def _found_before(
    session: Session,
    asset: AssetView,
    modes: Collection[int],
    within: Select[int],
    limit: int,
    leave_out: int | None = None,
) -> list[SimilarCase]:
    """On this equipment first, then on others of its type, the latest first."""
    if not modes:
        return []
    elsewhere = case((CaseRow.asset_id == asset.id, 0), else_=1)
    query = (
        select(
            CaseRow.id, CaseRow.asset_id, CaseRow.closed_at, CaseRow.confirmed_mode_id,
            CaseRow.lessons,
        )
        .where(
            CaseRow.status == CaseStatus.CLOSED.value,
            CaseRow.outcome == Outcome.TRUE_FINDING.value,
            CaseRow.confirmed_mode_id.in_(modes),
            CaseRow.asset_id.in_(within),
        )
        .order_by(elsewhere, CaseRow.closed_at.desc(), CaseRow.id.desc())
        .limit(limit)
    )  # fmt: skip
    if leave_out is not None:
        query = query.where(CaseRow.id != leave_out)
    rows = session.execute(query).all()
    if not rows:
        return []
    codes = asset_codes(session, {r.asset_id for r in rows})
    every = list_modes(session, asset.asset_type_code, include_retired=True)
    names = {m.id: m.spec.name for m in every}
    return [
        SimilarCase(
            r.id,
            case_number(r.id),
            r.asset_id,
            codes[r.asset_id],
            r.closed_at,
            names.get(r.confirmed_mode_id, ""),
            r.lessons,
        )
        for r in rows
    ]
