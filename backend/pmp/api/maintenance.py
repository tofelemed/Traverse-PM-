"""Maintenance done on an equipment (pmp.modelling.maintenance).

GET    /api/v1/assets/{asset_id}/maintenance  the latest first
POST   /api/v1/assets/{asset_id}/maintenance  record work
PUT    /api/v1/maintenance/{event_id}         correct it
DELETE /api/v1/maintenance/{event_id}         remove what was recorded in error
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.common import can_see, not_found, refuse_changed_since
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.cases import case_number
from pmp.core import Permission, authorize, person_names
from pmp.modelling import (
    MaintenanceKind,
    MaintenanceSpec,
    MaintenanceView,
    ModelError,
    change_maintenance,
    get_maintenance,
    list_maintenance,
    record_maintenance,
    remove_maintenance,
)
from pmp.registry import RegistryError, get_asset_by_id

router = APIRouter(prefix="/api/v1", tags=["assets"])
User = Annotated[SignedIn, Depends(signed_in)]


class MaintenanceIn(BaseModel):
    kind: MaintenanceKind
    start_at: AwareDatetime
    end_at: AwareDatetime | None = Field(default=None, description="null: still under way")
    fault_from: AwareDatetime | None = Field(
        default=None, description="since when the equipment was not normal, if before the work"
    )
    new_baseline: bool = Field(
        default=False,
        description="the work changed what is normal: models learn only from operation after it",
    )
    description: str = Field(default="", max_length=500)


class MaintenanceChange(MaintenanceIn):
    seen: MaintenanceIn | None = Field(
        default=None,
        description="what was recorded when the correction began: refuse it (409) if someone "
        "else has changed that since",
    )


FIELDS = {
    "kind": "Work",
    "start_at": "Start",
    "end_at": "End",
    "fault_from": "Fault since",
    "new_baseline": "Changed what is normal",
    "description": "Description",
}


class MaintenanceOut(MaintenanceIn):
    id: int
    case_id: int | None = Field(description="the case whose closing recorded it")
    case_number: str | None
    recorded_by: str | None


def _out(view: MaintenanceView, names: dict[int, str]) -> MaintenanceOut:
    return MaintenanceOut(
        id=view.id,
        kind=view.kind,
        start_at=view.start_at,
        end_at=view.end_at,
        fault_from=view.fault_from,
        new_baseline=view.new_baseline,
        description=view.description,
        case_id=view.case_id,
        case_number=case_number(view.case_id) if view.case_id else None,
        recorded_by=names.get(view.created_by) if view.created_by else None,
    )


def _outs(session: Session, views: list[MaintenanceView]) -> list[MaintenanceOut]:
    names = person_names(session, (v.created_by for v in views))
    return [_out(v, names) for v in views]


def _visible(session: Session, user: SignedIn, asset_id: int) -> None:
    try:
        asset = get_asset_by_id(session, asset_id)
    except RegistryError:
        raise not_found("Asset") from None
    if not can_see(user, asset.path):
        raise not_found("Asset")


def _visible_event(session: Session, user: SignedIn, event_id: int) -> None:
    """The right comes first: who has it nowhere learns nothing of the number, and who has it
    for a unit gets the same answer for another unit's as for one that does not exist."""
    authorize(user.actor, Permission.RECORD_MAINTENANCE, what="maintenance", anywhere=True)
    try:
        event = get_maintenance(session, event_id)
    except ModelError:
        raise not_found("Maintenance") from None
    try:
        _visible(session, user, event.asset_id)
    except ProblemError:
        raise not_found("Maintenance") from None


def _spec(body: MaintenanceIn) -> MaintenanceSpec:
    return MaintenanceSpec(
        kind=body.kind,
        start_at=body.start_at,
        end_at=body.end_at,
        fault_from=body.fault_from,
        new_baseline=body.new_baseline,
        description=body.description,
    )


def _refused(error: ModelError) -> ProblemError:
    return ProblemError(400, "maintenance_refused", "Maintenance not recorded", str(error))


@router.get(
    "/assets/{asset_id}/maintenance",
    response_model=list[MaintenanceOut],
    summary="Maintenance done on an equipment, the latest first",
)
def get_events(request: Request, user: User, asset_id: int) -> list[MaintenanceOut]:
    with database_of(request).session() as session:
        _visible(session, user, asset_id)
        return _outs(session, list_maintenance(session, asset_id))


@router.post(
    "/assets/{asset_id}/maintenance",
    status_code=201,
    response_model=MaintenanceOut,
    summary="Record maintenance; work that changed what is normal asks for a retrain",
)
def post_event(request: Request, user: User, asset_id: int, body: MaintenanceIn) -> MaintenanceOut:
    try:
        with database_of(request).session() as session:
            _visible(session, user, asset_id)
            view = record_maintenance(
                session, user.actor, asset_id, _spec(body), now=datetime.now(UTC)
            )
            return _outs(session, [view])[0]
    except ModelError as error:
        raise _refused(error) from None


@router.put("/maintenance/{event_id}", response_model=MaintenanceOut, summary="Correct maintenance")
def put_event(
    request: Request, user: User, event_id: int, body: MaintenanceChange
) -> MaintenanceOut:
    try:
        with database_of(request).session() as session:
            _visible_event(session, user, event_id)
            now = get_maintenance(session, event_id)
            path = get_asset_by_id(session, now.asset_id).path
            authorize(user.actor, Permission.RECORD_MAINTENANCE, path, what="maintenance")
            refuse_changed_since(session, body.seen, {f: getattr(now, f) for f in FIELDS}, FIELDS)
            view = change_maintenance(
                session, user.actor, event_id, _spec(body), now=datetime.now(UTC)
            )
            return _outs(session, [view])[0]
    except ModelError as error:
        raise _refused(error) from None


@router.delete(
    "/maintenance/{event_id}", status_code=204, summary="Remove maintenance recorded in error"
)
def delete_event(request: Request, user: User, event_id: int) -> Response:
    with database_of(request).session() as session:
        _visible_event(session, user, event_id)
        remove_maintenance(session, user.actor, event_id, now=datetime.now(UTC))
    return Response(status_code=204)
