"""Planned outages of an area, a unit or an equipment (pmp.registry.outages).

GET    /api/v1/outages                    current and coming ones, or those over one asset
POST   /api/v1/assets/{asset_id}/outages  plan one
PATCH  /api/v1/outages/{outage_id}        extend it
POST   /api/v1/outages/{outage_id}/end    the equipment is back before the planned end
DELETE /api/v1/outages/{outage_id}        cancel it before it starts
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.common import can_see, not_found, utc, visible_scopes
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import Permission, authorize, user_names
from pmp.registry import (
    OutageSpec,
    OutageView,
    RegistryError,
    asset_places,
    cancel_outage,
    end_outage,
    extend_outage,
    get_asset_by_id,
    get_outage,
    list_outages,
    plan_outage,
)

router = APIRouter(prefix="/api/v1", tags=["assets"])
User = Annotated[SignedIn, Depends(signed_in)]


class OutageIn(BaseModel):
    start_at: AwareDatetime = Field(description="at most 24 hours ago")
    end_at: AwareDatetime = Field(description="at most 90 days after the start")
    reason: str = Field(description="one line, at most 200 characters")


class OutageEndIn(BaseModel):
    end_at: AwareDatetime = Field(description="later than the planned end")


class OutageOut(OutageIn):
    id: int
    asset_id: int
    asset_code: str
    asset_name: str
    planned_by: str | None = Field(description="username; null: the system")
    can_change: bool = Field(description="the signed-in user may extend, end or cancel it")


def _outs(session: Session, user: SignedIn, views: list[OutageView]) -> list[OutageOut]:
    names = user_names(session, {v.created_by for v in views if v.created_by is not None})
    may = user.session.principal.grant
    return [
        OutageOut(
            id=v.id,
            asset_id=v.asset_id,
            asset_code=v.asset_code,
            asset_name=v.asset_name,
            start_at=v.start_at,
            end_at=v.end_at,
            reason=v.reason,
            planned_by=names.get(v.created_by) if v.created_by else None,
            can_change=may(Permission.PLAN_OUTAGE, v.asset_path),
        )
        for v in views
    ]


def _seen(session: Session, user: SignedIn, views: list[OutageView]) -> list[OutageView]:
    """Those on what the user may see, and those of a place that holds it: their unit is out
    as well when its area is."""
    scopes = visible_scopes(user)
    if scopes is None:
        return views
    above = {part for p in asset_places(session, scopes).values() for part in p.path.split(".")}
    return [v for v in views if can_see(user, v.asset_path) or str(v.asset_id) in above]


def _visible(session: Session, user: SignedIn, asset_id: int) -> None:
    try:
        asset = get_asset_by_id(session, asset_id)
    except RegistryError:
        raise not_found("Asset") from None
    if not can_see(user, asset.path):
        raise not_found("Asset")


def _visible_outage(session: Session, user: SignedIn, outage_id: int) -> None:
    try:
        view = get_outage(session, outage_id)
    except RegistryError:
        authorize(user.actor, Permission.PLAN_OUTAGE, None, what="planned outages")
        raise not_found("Planned outage") from None
    if not _seen(session, user, [view]):
        raise not_found("Planned outage")


def _refused(error: RegistryError) -> ProblemError:
    return ProblemError(400, "outage_refused", "Outage not changed", str(error))


@router.get(
    "/outages",
    response_model=list[OutageOut],
    summary="Planned outages: current and coming, the next to start first",
)
def get_outages(
    request: Request,
    user: User,
    asset_id: Annotated[
        int | None, Query(description="only those over this asset, of what is above it too")
    ] = None,
    since: Annotated[
        datetime | None, Query(description="also those that ended after this time")
    ] = None,
) -> list[OutageOut]:
    after = utc(since, "since") or datetime.now(UTC)
    with database_of(request).session() as session:
        if asset_id is not None:
            _visible(session, user, asset_id)
        views = list_outages(session, after, covering=asset_id)
        return _outs(session, user, _seen(session, user, views))


@router.post(
    "/assets/{asset_id}/outages",
    status_code=201,
    response_model=OutageOut,
    summary="Plan an outage of an area, a unit or an equipment and all beneath it",
)
def post_outage(request: Request, user: User, asset_id: int, body: OutageIn) -> OutageOut:
    try:
        with database_of(request).session() as session:
            _visible(session, user, asset_id)
            spec = OutageSpec(body.start_at, body.end_at, body.reason)
            view = plan_outage(session, user.actor, asset_id, spec, now=datetime.now(UTC))
            return _outs(session, user, [view])[0]
    except RegistryError as error:
        raise _refused(error) from None


@router.patch("/outages/{outage_id}", response_model=OutageOut, summary="Extend a planned outage")
def patch_outage(request: Request, user: User, outage_id: int, body: OutageEndIn) -> OutageOut:
    try:
        with database_of(request).session() as session:
            _visible_outage(session, user, outage_id)
            view = extend_outage(session, user.actor, outage_id, body.end_at, now=datetime.now(UTC))
            return _outs(session, user, [view])[0]
    except RegistryError as error:
        raise _refused(error) from None


@router.post(
    "/outages/{outage_id}/end", response_model=OutageOut, summary="End a planned outage now"
)
def post_outage_end(request: Request, user: User, outage_id: int) -> OutageOut:
    try:
        with database_of(request).session() as session:
            _visible_outage(session, user, outage_id)
            view = end_outage(session, user.actor, outage_id, now=datetime.now(UTC))
            return _outs(session, user, [view])[0]
    except RegistryError as error:
        raise _refused(error) from None


@router.delete(
    "/outages/{outage_id}", status_code=204, summary="Cancel a planned outage before it starts"
)
def delete_outage(request: Request, user: User, outage_id: int) -> Response:
    try:
        with database_of(request).session() as session:
            _visible_outage(session, user, outage_id)
            cancel_outage(session, user.actor, outage_id, now=datetime.now(UTC))
    except RegistryError as error:
        raise _refused(error) from None
    return Response(status_code=204)
