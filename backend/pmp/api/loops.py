"""Control loops and instruments of an equipment (pmp.loops).

GET /api/v1/assets/{asset_id}/loops          what the plant's applications say about them
GET /api/v1/assets/{asset_id}/loops/choices  what can be linked, the likely loops first
PUT /api/v1/assets/{asset_id}/loops          which loops and instruments belong to it
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.common import can_see, not_found
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import Permission, authorize
from pmp.loops import (
    ConditionView,
    InstrumentKey,
    InstrumentStatus,
    InstrumentView,
    Links,
    LoopError,
    LoopKey,
    LoopResultView,
    LoopView,
    known_instruments,
    known_loops,
    links_of,
    list_instruments,
    list_loops,
    set_links,
    suggested_instruments,
    suggested_loops,
)
from pmp.registry import AssetView, RegistryError, get_asset_by_id

router = APIRouter(prefix="/api/v1/assets/{asset_id}/loops", tags=["assets"])
User = Annotated[SignedIn, Depends(signed_in)]


class LoopRef(BaseModel):
    site: str
    loop_id: str


class InstrumentRef(BaseModel):
    site: str
    device_id: str


class LoopResultOut(BaseModel):
    window_start: datetime
    window_end: datetime
    recalculated: bool
    diagnosis: str
    severity: str
    confidence: float = Field(description="uncalibrated evidence, 0 to 1: not a probability")
    grade: str = Field(
        description="ACCEPTABLE, NO_FAULT_LIMITED, SYMPTOM_ONLY, FINDING or NOT_ASSESSABLE"
    )
    control_mode: str | None
    stiction_state: str | None = Field(description="null: the window was not judged")
    stiction_score: float | None
    recommendation: str
    figures: dict[str, float | None] = Field(description="over the window; null: not evaluated")
    limits: list[str]


class LoopOut(LoopRef):
    valve_id: str | None
    stale: bool = Field(description="no result for more than 3 hours")
    results: list[LoopResultOut]


class ConditionOut(BaseModel):
    status: InstrumentStatus
    source: str
    code: str
    message: str
    cause: str
    remedy: str
    measurement_impact: str
    severity: int | None
    confidence_pct: float | None
    started_at: datetime
    ended_at: datetime | None


class InstrumentLoop(BaseModel):
    loop_id: str
    signal_role: str


class InstrumentOut(InstrumentRef):
    tag_name: str | None
    status: InstrumentStatus = Field(description="NE 107; Good only when it is confirmed")
    last_known: InstrumentStatus
    why_unknown: str | None
    verified_at: datetime
    changes_only: bool = Field(
        description="its application reports only changes: `verified_at` is its last report"
    )
    loops: list[InstrumentLoop]
    conditions: list[ConditionOut]


class AssetLoopsOut(BaseModel):
    loops: list[LoopOut]
    instruments: list[InstrumentOut]


class LoopChoice(LoopRef):
    valve_id: str | None
    linked: bool
    suggested: bool


class InstrumentChoice(InstrumentRef):
    tag_name: str | None
    linked: bool
    suggested: bool


class LoopChoices(BaseModel):
    loops: list[LoopChoice]
    instruments: list[InstrumentChoice]


class LinksIn(BaseModel):
    loops: list[LoopRef] = Field(max_length=50)
    instruments: list[InstrumentRef] = Field(
        default=[], max_length=200, description="only those that belong to no linked loop"
    )


def _asset(session: Session, user: SignedIn, asset_id: int) -> AssetView:
    try:
        asset = get_asset_by_id(session, asset_id)
    except RegistryError:
        raise not_found("Asset") from None
    if not can_see(user, asset.path):
        raise not_found("Asset")
    return asset


def _result(r: LoopResultView) -> LoopResultOut:
    return LoopResultOut.model_validate(r, from_attributes=True)


def _loop(v: LoopView) -> LoopOut:
    return LoopOut(
        site=v.key.site,
        loop_id=v.key.loop_id,
        valve_id=v.valve_id,
        stale=v.stale,
        results=[_result(r) for r in v.results],
    )


def _condition(c: ConditionView) -> ConditionOut:
    return ConditionOut.model_validate(c, from_attributes=True)


def _instrument(v: InstrumentView) -> InstrumentOut:
    return InstrumentOut(
        site=v.key.site,
        device_id=v.key.device_id,
        tag_name=v.tag_name,
        status=v.status,
        last_known=v.last_known,
        why_unknown=v.why_unknown,
        verified_at=v.verified_at,
        changes_only=v.changes_only,
        loops=[InstrumentLoop(loop_id=loop, signal_role=role) for loop, role in v.loops],
        conditions=[_condition(c) for c in v.conditions],
    )


def _shown(session: Session, asset_id: int, days: int) -> AssetLoopsOut:
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    links = links_of(session, asset_id)
    return AssetLoopsOut(
        loops=[_loop(v) for v in list_loops(session, links.loops, since, now)],
        instruments=[_instrument(v) for v in list_instruments(session, links, since, now)],
    )


@router.get("", response_model=AssetLoopsOut, summary="Control loops and instruments")
def get_asset_loops(
    request: Request, user: User, asset_id: int, days: Annotated[int, Query(ge=1, le=90)] = 7
) -> AssetLoopsOut:
    with database_of(request).session() as session:
        _asset(session, user, asset_id)
        return _shown(session, asset_id, days)


@router.get("/choices", response_model=LoopChoices, summary="Loops and instruments to link")
def get_loop_choices(request: Request, user: User, asset_id: int) -> LoopChoices:
    with database_of(request).session() as session:
        asset = _asset(session, user, asset_id)
        authorize(user.actor, Permission.REGISTRY, asset.path, what="link control loops")
        links, likely = links_of(session, asset_id), suggested_loops(session, asset_id)
        near = suggested_instruments(session, links.loops | likely)
        loops = [
            LoopChoice(
                site=key.site,
                loop_id=key.loop_id,
                valve_id=valve,
                linked=key in links.loops,
                suggested=key in likely,
            )
            for key, valve in known_loops(session).items()
        ]
        instruments = [
            InstrumentChoice(
                site=key.site,
                device_id=key.device_id,
                tag_name=tag,
                linked=key in links.instruments,
                suggested=key in near,
            )
            for key, tag in known_instruments(session).items()
        ]
        return LoopChoices(
            loops=sorted(loops, key=lambda x: not x.suggested),
            instruments=sorted(instruments, key=lambda x: not x.suggested),
        )


@router.put("", response_model=AssetLoopsOut, summary="Link control loops and instruments")
def put_asset_loops(request: Request, user: User, asset_id: int, body: LinksIn) -> AssetLoopsOut:
    links = Links(
        frozenset(LoopKey(x.site, x.loop_id) for x in body.loops),
        frozenset(InstrumentKey(x.site, x.device_id) for x in body.instruments),
    )
    try:
        with database_of(request).session() as session:
            _asset(session, user, asset_id)
            set_links(session, user.actor, asset_id, links)
            return _shown(session, asset_id, 7)
    except LoopError as error:
        raise ProblemError(400, "loop_refused", "Not linked", str(error)) from None
