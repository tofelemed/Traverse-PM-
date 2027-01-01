"""The starts of a model's equipment beside the band of its earlier starts."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.common import not_found, utc
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.models import _model_cache, _visible_model
from pmp.api.problems import ProblemError
from pmp.ingestion import server_now
from pmp.modelling import LoadedModel, ModelError, ModelView, find_starts, read_start
from pmp.registry import get_tags
from pmp.scoring import references_for

router = APIRouter(prefix="/api/v1/models", tags=["models"])
User = Annotated[SignedIn, Depends(signed_in)]
RECENT = timedelta(days=90)
MAX_LISTED = 50
MAX_POINTS = 240


class StartOut(BaseModel):
    at: datetime
    learnt: bool = Field(description="one of the starts the band was learnt from")
    settling: bool = Field(description="the start under way")


class StartSensorOut(BaseModel):
    tag_id: int
    source_name: str
    description: str
    unit: str


class StartsOut(BaseModel):
    settle_s: int
    learnt: int = Field(description="how many earlier starts the band was learnt from; 0: no band")
    sensors: list[StartSensorOut]
    starts: list[StartOut] = Field(description="of the last 90 days and the band's, latest first")


class StartPointOut(BaseModel):
    after_s: int = Field(description="seconds since the start")
    median: float | None
    low: float | None = Field(description="5 % of the earlier starts were below")
    high: float | None = Field(description="5 % were above")
    warn_low: float | None = Field(description="below this for 15 minutes a warning is raised")
    warn_high: float | None


class StartValueOut(BaseModel):
    after_s: int
    value: float | None


class StartCurveOut(BaseModel):
    start: datetime
    settle_s: int
    band: list[StartPointOut]
    actual: list[StartValueOut]


def _loaded(request: Request, session: Session, user: SignedIn, model_id: int) -> LoadedModel:
    """The version in service, as scoring uses it; the latest one without."""
    model: ModelView = _visible_model(session, user, model_id)
    version = model.in_service or model.latest
    try:
        return _model_cache(request).get(session, version.id)
    except ModelError:  # not trained yet, or its files are gone
        raise not_found("Trained model") from None


@router.get(
    "/{model_id}/starts",
    response_model=StartsOut,
    summary="The equipment's starts from standstill, to compare with earlier ones",
)
def get_starts(request: Request, user: User, model_id: int) -> StartsOut:
    with database_of(request).session() as session:
        model = _loaded(request, session, user, model_id)
        band = model.startup
        if band is None:
            return StartsOut(settle_s=model.settle_s, learnt=0, sensors=[], starts=[])
        now = server_now(session)
        recent = find_starts(
            session,
            model.filters,
            model.filter_tag_ids,
            model.cycle_s,
            model.settle_s,
            now - RECENT,
            now,
        )
        tags = {t.id: t for t in get_tags(session, model.tag_ids.values())}
    learnt, settle = set(band.starts), timedelta(seconds=model.settle_s)
    return StartsOut(
        settle_s=model.settle_s,
        learnt=len(band.starts),
        sensors=[
            StartSensorOut(
                tag_id=tag.id,
                source_name=tag.source_name,
                description=tag.description,
                unit=tag.unit,
            )
            for name, tag_id in model.tag_ids.items()
            if name in band.sensors and (tag := tags.get(tag_id)) is not None
        ],
        starts=[
            StartOut(at=at, learnt=at in learnt, settling=now - at < settle)
            for at in sorted({*recent, *learnt}, reverse=True)[:MAX_LISTED]
        ],
    )


@router.get(
    "/{model_id}/starts/curve",
    response_model=StartCurveOut,
    summary="One sensor over the time since a start, with the band of earlier starts",
)
def get_start_curve(
    request: Request,
    user: User,
    model_id: int,
    at: Annotated[datetime, Query(description="one of the model's starts")],
    tag_id: Annotated[int, Query(description="one of the band's sensors")],
) -> StartCurveOut:
    start = utc(at, "at") or at
    with database_of(request).session() as session:
        model = _loaded(request, session, user, model_id)
        band = model.startup
        name = next((n for n, t in model.tag_ids.items() if t == tag_id), "")
        if band is None or name not in band.sensors:
            raise not_found("Start-up band of this sensor")
        now = server_now(session)
        settle = timedelta(seconds=model.settle_s)
        if start > now:
            raise ProblemError(400, "invalid_start", "Invalid start", "It is still to come.")
        found = find_starts(
            session,
            model.filters,
            model.filter_tag_ids,
            model.cycle_s,
            model.settle_s,
            start,
            min(start + settle, now),
        )
        if start not in found:
            raise not_found("Start at this time")
        seconds = min(model.settle_s, int((now - start).total_seconds()))
        step = max(model.cycle_s, math.ceil(model.settle_s / MAX_POINTS))
        references = references_for([model])
        values = read_start(session, start, seconds, step, [tag_id], references)[0]
    curve = band.sensors[name]
    first = float(values[0]) if math.isfinite(values[0]) else None

    def plain(value: float) -> float | None:
        return value if math.isfinite(value) else None

    points = []
    for i, median in enumerate(curve.median):
        after = i * band.step_s
        warn = band.limits(name, after, first)
        points.append(
            StartPointOut(
                after_s=after,
                median=plain(median),
                low=plain(curve.low[i]),
                high=plain(curve.high[i]),
                warn_low=warn[0] if warn else None,
                warn_high=warn[1] if warn else None,
            )
        )
    return StartCurveOut(
        start=start,
        settle_s=model.settle_s,
        band=points,
        actual=[
            StartValueOut(after_s=i * step, value=plain(float(v))) for i, v in enumerate(values)
        ],
    )
