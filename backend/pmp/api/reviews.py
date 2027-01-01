"""Model review requests (UC-13 2a, UC-09 3a): ask the model engineers to review a model's
alert limits or retrain it, and close the request with what was done."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from pmp.api.common import can_see, not_found
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import user_names
from pmp.modelling import (
    ModelError,
    ReviewAction,
    ReviewView,
    asset_path,
    get_model_by_id,
    list_reviews,
    request_review,
    resolve_review,
)
from pmp.registry import list_subtree

router = APIRouter(prefix="/api/v1", tags=["models"])
User = Annotated[SignedIn, Depends(signed_in)]


class ReviewOut(BaseModel):
    id: int
    model_id: int | None = Field(description="a model request")
    tag_id: int | None = Field(description="a sensor request (data-quality rules)")
    asset_code: str
    model_name: str | None
    tag: str | None = Field(description="the sensor's tag, for a sensor request")
    action: Literal["limits", "retrain", "dq_rules", "library"] = Field(
        description="limits: review the alert limits and training coverage; retrain: add the "
        "condition to training and retrain; dq_rules: tune the sensor's data-quality rules; "
        "library: add a failure mode the library does not have"
    )
    source: Literal["case", "alert", "user", "drift", "maintenance"] = Field(
        description="case: a case closed with an outcome; alert: shelved as an operating "
        "condition outside training; user: asked for by hand; drift: found by the daily check; "
        "maintenance: work that changed what is normal"
    )
    case_id: int | None
    alert_id: int | None
    reason: str
    requested_at: datetime
    requested_by: str | None
    resolved_at: datetime | None
    resolved_by: str | None
    resolution: str | None


class ReviewIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)
    action: Literal["limits", "retrain"] = "limits"


class ResolveIn(BaseModel):
    resolution: str = Field(
        min_length=1, max_length=2000, description="what was done, for example the new limits"
    )


def _out(view: ReviewView, names: dict[int, str]) -> ReviewOut:
    return ReviewOut(
        id=view.id,
        model_id=view.model_id,
        tag_id=view.tag_id,
        asset_code=view.asset_code,
        model_name=view.model_name,
        tag=view.source_name,
        action=view.action.value,
        source=view.source.value,
        case_id=view.case_id,
        alert_id=view.alert_id,
        reason=view.reason,
        requested_at=view.requested_at,
        requested_by=names.get(view.requested_by) if view.requested_by else None,
        resolved_at=view.resolved_at,
        resolved_by=names.get(view.resolved_by) if view.resolved_by else None,
        resolution=view.resolution,
    )


def _people(views: list[ReviewView]) -> set[int]:
    return {u for v in views for u in (v.requested_by, v.resolved_by) if u is not None}


def _refused(error: ModelError) -> ProblemError:
    return ProblemError(400, "review_refused", "Review request refused", str(error))


@router.get("/model-reviews", response_model=list[ReviewOut], summary="Model review requests")
def get_reviews(
    request: Request,
    user: User,
    model_id: Annotated[int | None, Query(description="only this model")] = None,
    tag_id: Annotated[int | None, Query(description="only this sensor")] = None,
    sensors: Annotated[bool, Query(description="only sensor requests")] = False,
    open_only: Annotated[bool, Query(alias="open", description="only open requests")] = True,
) -> list[ReviewOut]:
    with database_of(request).session() as session:
        found = list_reviews(
            session, model_id=model_id, tag_id=tag_id, sensors_only=sensors, open_only=open_only
        )
        paths = {a.code: a.path for a in list_subtree(session)}
        views = [v for v in found if can_see(user, paths.get(v.asset_code))]
        names = user_names(session, _people(views))
    return [_out(v, names) for v in views]


@router.post(
    "/models/{model_id}/reviews",
    status_code=201,
    response_model=ReviewOut,
    summary="Ask the model engineers to review the limits or retrain (UC-09 3a)",
)
def post_review(request: Request, user: User, model_id: int, body: ReviewIn) -> ReviewOut:
    with database_of(request).session() as session:
        try:
            model = get_model_by_id(session, model_id)
        except ModelError:
            raise not_found("Model") from None
        if not can_see(user, asset_path(session, model.asset_code)):
            raise not_found("Model")
        try:
            view = request_review(
                session,
                user.actor,
                model_id,
                body.reason,
                now=datetime.now(UTC),
                action=ReviewAction(body.action),
            )
        except ModelError as error:
            raise _refused(error) from None
        names = user_names(session, _people([view]))
    return _out(view, names)


@router.post(
    "/model-reviews/{review_id}/resolve",
    response_model=ReviewOut,
    summary="Close a review request with what was done",
)
def post_resolve(request: Request, user: User, review_id: int, body: ResolveIn) -> ReviewOut:
    with database_of(request).session() as session:
        try:
            view = resolve_review(
                session, user.actor, review_id, body.resolution, now=datetime.now(UTC)
            )
        except ModelError as error:
            if "does not exist" in str(error):
                raise not_found("Review request") from None
            raise _refused(error) from None
        names = user_names(session, _people([view]))
    return _out(view, names)
