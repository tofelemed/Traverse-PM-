"""Time-to-threshold forecasts (plan 8.3, UC-11, FR-PRG-01, -02, ARC §7 POST /forecasts)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.common import can_see, not_found
from pmp.api.deps import SignedIn, database_of, settings_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import Settings
from pmp.modelling import ModelError, asset_path, get_model_by_id
from pmp.prognostics import (
    ForecastError,
    ForecastRequest,
    ForecastView,
    Reference,
    Target,
    ThresholdKind,
    UrgencyBands,
    describe,
    get_forecast,
    list_forecasts,
    run_forecast,
    time_left,
)

router = APIRouter(prefix="/api/v1", tags=["prognostics"])
User = Annotated[SignedIn, Depends(signed_in)]


def bands_of(settings: Settings) -> UrgencyBands:
    return UrgencyBands(
        settings.forecast_immediate_h, settings.forecast_high_h, settings.forecast_medium_h
    )


class ForecastIn(BaseModel):
    model_id: int
    target: Literal["di", "actual", "residual", "corrected"] | None = Field(
        default=None,
        description="default: the load-corrected sensor value when tag_id is given, else the DI "
        "(PHI-001 §12.2)",
    )
    tag_id: int | None = Field(default=None, description="the sensor, for the sensor targets")
    threshold_kind: Literal["warning", "alert", "alarm", "zone", "trip", "custom"] = Field(
        default="alert",
        description="the model's DI warning or alert limit, the tag's alarm limit, the limit of "
        "its vibration zone D or its trip limit "
        "(sensor value or load-corrected value) or a custom value, which is a trial",
    )
    threshold: float | None = Field(
        default=None, description="custom: in the target's units, within the range of the tag"
    )
    direction: Literal["up", "down"] | None = Field(
        default=None,
        description="alarm, trip: the high (up) or low (down) limit, default the one the tag "
        "has; "
        "custom: an upper or lower limit, default from the level",
    )
    reference: Literal["median", "p90"] = Field(
        default="median",
        description="corrected: x_ref is the median or the P90 of the model's estimate over "
        "training",
    )
    window_days: Literal[1, 3, 7] = Field(
        default=7, description="24 hours, 3 days or 7 days (default, PHI-001 §12.2)"
    )
    alert_id: int | None = Field(
        default=None,
        description="store with this alert of the same model, setting its urgency: the "
        "alert's own forecast (default: the newest alert on the target, if any). A trip limit "
        "is stored without one while the alarm limit is still ahead, a custom value always",
    )


class FitOut(BaseModel):
    method: str | None = Field(
        description="linear, power, exponential or levelling (a change that has settled); null "
        "without a trend"
    )
    params: dict[str, float] = Field(
        description="y = level + size·g(u), u = 1 + t / age_days, 0 before the change; t in "
        "days from `at`; g = u^rate (linear, power) or (e^(rate·u) - 1) / (e^rate - 1). "
        "Forecasts without age_days are older: linear y = a + b·t; exponential y = c + a·e^(b·t)"
    )
    r2: float | None


class PointOut(BaseModel):
    ts: datetime
    value: float


class ForecastOut(BaseModel):
    id: int
    model_id: int
    version_id: int
    alert_id: int | None
    target: str
    tag_id: int | None
    tag: str | None
    threshold_kind: str
    threshold: float
    direction: Literal["up", "down"]
    window_days: float
    at: datetime = Field(description="the forecast time: crossing times count from here")
    fit: FitOut
    points: int = Field(description="15-minute means fitted")
    valid: bool
    reason: str | None = Field(description='why there is "No trend to threshold"')
    median_h: float | None = Field(description="median hours to threshold")
    lower_h: float | None = Field(description="10th percentile (80 % interval)")
    upper_h: float | None = Field(description="90th percentile; null: beyond reach")
    crossing_at: datetime | None
    onset_at: datetime | None = Field(
        description="when the change began; null: before the window, or no trend"
    )
    urgency: str = Field(description="as of now: Immediate, High, Medium, Low or None")
    summary: str = Field(description="in words, the hours counted from now")
    reference_basis: str | None = Field(
        description="corrected: estimate_median, estimate_p90, or sensor_median for versions "
        "trained before the estimate was stored"
    )
    reference_value: float | None = Field(description="corrected: x_ref in the sensor's units")
    series: list[PointOut]
    created_at: datetime
    created_by: int | None


def forecast_out(v: ForecastView, bands: UrgencyBands) -> ForecastOut:
    now = datetime.now(UTC)
    return ForecastOut(
        id=v.id,
        model_id=v.model_id,
        version_id=v.version_id,
        alert_id=v.alert_id,
        target=v.target.value,
        tag_id=v.tag_id,
        tag=v.source_name,
        threshold_kind=v.threshold_kind.value,
        threshold=v.threshold,
        direction="up" if v.direction > 0 else "down",
        window_days=v.window_days,
        at=v.at,
        fit=FitOut(method=v.method, params=v.params, r2=v.r2),
        points=v.points,
        valid=v.valid,
        reason=v.reason,
        median_h=v.median_h,
        lower_h=v.lower_h,
        upper_h=v.upper_h,
        crossing_at=v.crossing_at,
        onset_at=v.onset_at,
        urgency=time_left(v, now, bands).urgency.value,
        summary=describe(v, horizon_h=bands.medium_h, now=now),
        reference_basis=None if v.reference_basis is None else v.reference_basis.value,
        reference_value=v.reference_value,
        series=[PointOut(ts=ts, value=y) for ts, y in v.series],
        created_at=v.created_at,
        created_by=v.created_by,
    )


def _problem(error: ForecastError) -> ProblemError:
    message = str(error)
    if "does not exist" in message:
        return not_found("Model or alert")
    return ProblemError(400, "forecast_refused", message)


def _visible_model(session: Session, user: SignedIn, model_id: int) -> None:
    try:
        model = get_model_by_id(session, model_id)
    except ModelError:
        raise not_found("Model") from None
    if not can_see(user, asset_path(session, model.asset_code)):
        raise not_found("Model")


@router.post(
    "/forecasts",
    response_model=ForecastOut,
    status_code=201,
    summary="Run a time-to-threshold forecast and store it with its alert (UC-11)",
)
def post_forecast(request: Request, user: User, body: ForecastIn) -> ForecastOut:
    run = ForecastRequest(
        model_id=body.model_id,
        target=Target(body.target or ("corrected" if body.tag_id is not None else "di")),
        tag_id=body.tag_id,
        threshold_kind=ThresholdKind(body.threshold_kind),
        threshold=body.threshold,
        direction=None if body.direction is None else (1 if body.direction == "up" else -1),
        window_days=float(body.window_days),
        alert_id=body.alert_id,
        reference=Reference(body.reference),
    )
    try:
        with database_of(request).session() as session:
            bands = bands_of(settings_of(request))
            view = run_forecast(session, user.actor, run, bands)
            return forecast_out(view, bands)
    except ForecastError as error:
        raise _problem(error) from None


@router.get(
    "/forecasts",
    response_model=list[ForecastOut],
    summary="A model's or an alert's forecasts, newest first",
)
def get_forecasts(
    request: Request,
    user: User,
    model_id: int,
    alert_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    series: Annotated[
        bool, Query(description="false: without the readings each forecast was fitted to")
    ] = True,
) -> list[ForecastOut]:
    with database_of(request).session() as session:
        _visible_model(session, user, model_id)
        views = list_forecasts(
            session, model_id=model_id, alert_id=alert_id, limit=limit, light=not series
        )
        bands = bands_of(settings_of(request))
        return [forecast_out(v, bands) for v in views]


@router.get("/forecasts/{forecast_id}", response_model=ForecastOut, summary="One forecast")
def get_one_forecast(request: Request, user: User, forecast_id: int) -> ForecastOut:
    with database_of(request).session() as session:
        try:
            view = get_forecast(session, forecast_id)
        except ForecastError:
            raise not_found("Forecast") from None
        _visible_model(session, user, view.model_id)
        return forecast_out(view, bands_of(settings_of(request)))
