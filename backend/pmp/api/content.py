"""Standard content of the release, compared with the plant's (ADR-0002).

GET  /api/v1/standard-content    each item, its state and both versions of it
POST /api/v1/standard-content    take items over, or keep the plant's own version
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import pmp
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.content import ContentError, ItemKey, Kind, keep_own, list_standard, take_over
from pmp.core import Permission, authorize
from pmp.diagnostics import LibraryError
from pmp.modelling import ModelError

router = APIRouter(prefix="/api/v1", tags=["registry"])
User = Annotated[SignedIn, Depends(signed_in)]


class ContentKey(BaseModel):
    kind: Literal["failure_mode", "template"]
    asset_type: str
    code: str = Field(description="the failure mode's code or the template's name")


class ContentItem(ContentKey):
    name: str
    state: Literal["new", "update", "changed", "own", "current"] = Field(
        description="new: the plant does not have it; update: the standard changed and the "
        "plant's copy did not; changed: both differ; own: the plant keeps its own version; "
        "current: the plant has the standard"
    )
    standard: dict[str, Any] = Field(
        description="the release's version: a failure mode as in a library file, or a "
        "template's model_name, description and definition"
    )
    plant: dict[str, Any] | None = Field(
        description="the plant's version in the same form; null: not there, or retired"
    )


class StandardContentOut(BaseModel):
    release: str
    items: list[ContentItem]


class ContentDecision(BaseModel):
    decision: Literal["take_over", "keep_own"]
    items: list[ContentKey] = Field(min_length=1)


def _listed(session: Session) -> StandardContentOut:
    return StandardContentOut(
        release=pmp.__version__,
        items=[
            ContentItem(
                kind=i.key.kind.value,
                asset_type=i.key.asset_type,
                code=i.key.code,
                name=i.name,
                state=i.state.value,
                standard=i.standard,
                plant=i.plant,
            )
            for i in list_standard(session)
        ],
    )


@router.get(
    "/standard-content",
    response_model=StandardContentOut,
    summary="The release's failure modes and templates against the plant's",
)
def get_standard_content(request: Request, user: User) -> StandardContentOut:
    authorize(user.actor, Permission.FAILURE_MODES, None, what="the standard content")
    with database_of(request).session() as session:
        return _listed(session)


@router.post(
    "/standard-content",
    response_model=StandardContentOut,
    summary="Take standard items over, or keep the plant's own version",
)
def post_standard_content(
    request: Request, user: User, body: ContentDecision
) -> StandardContentOut:
    authorize(user.actor, Permission.FAILURE_MODES, None, what="the standard content")
    keys = [ItemKey(Kind(k.kind), k.asset_type, k.code) for k in body.items]
    decide = take_over if body.decision == "take_over" else keep_own
    try:
        with database_of(request).session() as session:
            decide(session, user.actor, keys)
            return _listed(session)
    except (ContentError, LibraryError, ModelError) as error:
        raise ProblemError(400, "content_refused", str(error)) from None
