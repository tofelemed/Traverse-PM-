"""Running, storing and reading forecasts (UC-11, FR-PRG-01, -02).

A forecast is fitted to 15-minute means of a model's valid values over the fit window that
ends at the newest cycle the model was scored in: its DI, or a sensor's actual or residual. The
threshold is the model's DI warning or alert limit, the tag's alarm, zone or trip limit, or a
custom value in the target's units. The result is stored with the alert it was run for, or else
with the model's open alert on the same target, so the alert list can show its urgency. One
against a custom value is a trial: it is stored without an alert and answers for no machine.

The hours of a forecast count from its own time. `time_left` says what they come to now; every
page, report and interface takes them from there. While the machine does not run, its forecast
rests (`resting_models`).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

import numpy as np
from sqlalchemy import Select, and_, func, select
from sqlalchemy.orm import Session, defer

from pmp.alerting import (
    AlertError,
    RuleKind,
    Severity,
    alert_severities,
    get_alert,
    list_alert_rules,
    list_alerts,
)
from pmp.core import Actor, Permission, authorize
from pmp.modelling import (
    ArtefactError,
    ModelError,
    ModelView,
    VersionStatus,
    asset_path,
    get_model_by_id,
    load_version,
)
from pmp.prognostics.domain import (
    Forecast,
    ForecastError,
    Urgency,
    UrgencyBands,
    forecast,
    level_now,
)
from pmp.prognostics.models import ForecastRow
from pmp.registry import TagView, get_tags
from pmp.scoring import (
    Band,
    RuntimeStatusView,
    get_runtime_statuses,
    latest_cycle,
    quarter_hour_means,
)

DEFAULT_WINDOW_DAYS = 7.0
WINDOW_DAYS = (1.0, 3.0, 7.0)  # PHI-001 §12.2: 7 days by default, or 24 h and 3 days
BIN = timedelta(minutes=15)
HORIZON_H = UrgencyBands().medium_h  # PHI-001 §12.2: 30 days
REPEAT_EVERY = timedelta(hours=6)  # an open alert is forecast again (automatic.py)


class Target(StrEnum):
    DI = "di"
    ACTUAL = "actual"
    RESIDUAL = "residual"
    # Load-corrected value x - x_hat + x_ref (PHI-001 §12.1): the sensor at the reference
    # operating point, x_ref being the median of the model's estimate over training (or its
    # P90). The daily load swing drops out.
    CORRECTED = "corrected"


class Reference(StrEnum):
    """The reference operating point x_ref of the load-corrected value."""

    MEDIAN = "median"  # median of the estimate over training
    P90 = "p90"  # P90 of the estimate over training: the sensor at higher load


class ReferenceBasis(StrEnum):
    """What the stored x_ref was computed from."""

    ESTIMATE_MEDIAN = "estimate_median"
    ESTIMATE_P90 = "estimate_p90"
    # Versions trained before the estimate was stored: the sensor's own training median.
    SENSOR_MEDIAN = "sensor_median"


class ThresholdKind(StrEnum):
    WARNING = "warning"  # the model's DI warning limit
    ALERT = "alert"  # the model's DI alert limit
    ALARM = "alarm"  # the tag's DCS alarm limit: high for an upper limit, low for a lower one
    TRIP = "trip"  # the tag's trip limit, where the plant stops the equipment
    ZONE = "zone"  # the tag's vibration zone limit C/D, where zone D begins
    CUSTOM = "custom"


# The limits of a tag an alert is forecast against, the first it has first.
PLANT_LIMITS = (ThresholdKind.ALARM, ThresholdKind.ZONE, ThresholdKind.TRIP)
# Trials of an earlier release were stored with the alert.
_NO_TRIAL = ForecastRow.threshold_kind != ThresholdKind.CUSTOM.value


@dataclass(frozen=True)
class ForecastRequest:
    model_id: int
    target: Target = Target.DI
    tag_id: int | None = None  # for the sensor targets
    threshold_kind: ThresholdKind = ThresholdKind.ALERT
    threshold: float | None = None  # for custom
    direction: int | None = None  # custom: +1 upper, -1 lower; None: from the trend's level
    window_days: float = DEFAULT_WINDOW_DAYS
    alert_id: int | None = None
    reference: Reference = Reference.MEDIAN  # for the load-corrected value
    then_trip: bool = False  # alarm, zone: once it is passed, forecast the trip limit instead


@dataclass(frozen=True)
class ForecastView:
    id: int
    model_id: int
    version_id: int
    alert_id: int | None
    target: Target
    tag_id: int | None
    source_name: str | None
    threshold_kind: ThresholdKind
    threshold: float
    direction: int
    window_days: float
    at: datetime  # the forecast time: crossing times count from here
    method: str | None
    params: dict[str, float]
    r2: float | None
    points: int
    valid: bool
    reason: str | None
    median_h: float | None
    lower_h: float | None
    upper_h: float | None
    urgency: str
    series: list[tuple[datetime, float]]
    created_at: datetime
    created_by: int | None
    reference_basis: ReferenceBasis | None = None  # load-corrected value only
    reference_value: float | None = None

    @property
    def onset_at(self) -> datetime | None:
        """When the change began, by the curve shown; None: before the window, or no trend."""
        age = self.params.get("age_days")
        if not self.valid or age is None or age > self.window_days:
            return None
        return self.at - timedelta(days=age)

    @property
    def crossing_at(self) -> datetime | None:
        return None if self.median_h is None else self.at + timedelta(hours=self.median_h)

    @property
    def passed(self) -> bool:
        """The value was at or beyond the limit already."""
        return self.valid and self.method is None


@dataclass(frozen=True)
class TimeLeft:
    """What a forecast comes to at a later moment. Hours below zero have gone by: the limit was
    expected then. They are all 0 when the value was past the limit at the forecast already."""

    urgency: Urgency
    median_h: float | None = None
    lower_h: float | None = None
    upper_h: float | None = None
    limit_at: datetime | None = None  # the earliest; None: not within the horizon, or no trend


def time_left(view: ForecastView, now: datetime, bands: UrgencyBands | None = None) -> TimeLeft:
    """The hours and the urgency counted from `now`, not from the time of the forecast."""
    if not view.valid:
        return TimeLeft(Urgency.NONE)
    gone = 0.0 if view.passed else (now - view.at).total_seconds() / 3600
    median, lower, upper = (
        None if h is None else h - gone for h in (view.median_h, view.lower_h, view.upper_h)
    )
    if lower is None:
        return TimeLeft(Urgency.LOW, median, lower, upper)
    ahead = None if lower > HORIZON_H else view.at + timedelta(hours=view.lower_h or 0.0)
    return TimeLeft((bands or UrgencyBands()).classify(lower), median, lower, upper, ahead)


def _view(row: ForecastRow, *, light: bool = False, source_name: str | None = None) -> ForecastView:
    """`light`: without the curve, which is large; lists do not show it."""
    return ForecastView(
        id=row.id,
        model_id=row.model_id,
        version_id=row.version_id,
        alert_id=row.alert_id,
        target=Target(row.target),
        tag_id=row.tag_id,
        source_name=source_name if light else row.series.get("source_name"),
        threshold_kind=ThresholdKind(row.threshold_kind),
        threshold=row.threshold,
        direction=row.direction,
        window_days=row.window_days,
        at=row.at,
        method=row.method,
        params={k: float(v) for k, v in row.params.items()},
        r2=row.r2,
        points=row.points,
        valid=row.valid,
        reason=row.reason,
        median_h=row.median_h,
        lower_h=row.lower_h,
        upper_h=row.upper_h,
        urgency=row.urgency,
        series=[
            (datetime.fromisoformat(ts), float(y))
            for ts, y in zip(row.series["ts"], row.series["y"], strict=True)
        ]
        if not light
        else [],
        created_at=row.created_at,
        created_by=row.created_by,
        reference_basis=None
        if row.reference_basis is None
        else ReferenceBasis(row.reference_basis),
        reference_value=row.reference_value,
    )


def plant_limits(tag: TagView, kind: ThresholdKind) -> dict[int, float | None]:
    """The tag's high (+1) and low (-1) limit of this kind."""
    if kind is ThresholdKind.TRIP:
        return {1: tag.trip_hi, -1: tag.trip_lo}
    if kind is ThresholdKind.ZONE:
        return {1: tag.zones.cd, -1: None}
    return {1: tag.alarm_hi, -1: tag.alarm_lo}


def _scored_version(session: Session, model: ModelView) -> tuple[int, datetime]:
    """The version that scored the model's newest cycle, preferring the one in service, and that
    cycle. Cycles without a score do not count: nothing was measured of a machine that stands."""
    in_service = [
        v for v in model.versions if v.status in (VersionStatus.DEPLOYED, VersionStatus.PAUSED)
    ]
    best: tuple[int, datetime] | None = None
    for v in in_service or list(reversed(model.versions)):
        found = latest_cycle(session, v.id, with_evidence=True)
        if found is not None and (best is None or found > best[1]):
            best = (v.id, found)
    if best is None:
        raise ForecastError("The model has not been scored yet")
    return best


def _plant_limit(
    session: Session, request: ForecastRequest, kind: ThresholdKind
) -> tuple[float, int]:
    """The tag's alarm, zone or trip limit (PHI-001 §12.2): high for an upper limit, low for
    a lower one."""
    if request.target not in (Target.ACTUAL, Target.CORRECTED):
        raise ForecastError(
            f"A tag's {kind} limit is in the sensor's units: forecast the sensor value or the "
            "load-corrected value against it"
        )
    tag = next(iter(get_tags(session, [request.tag_id or 0])), None)
    if tag is None:
        raise ForecastError("Choose a sensor of the model for a sensor target")
    limits = plant_limits(tag, kind)
    direction = request.direction
    if direction is None:
        available = [d for d, v in limits.items() if v is not None]
        if not available:
            raise ForecastError(
                f"{tag.source_name} has no {kind} limit; set one on the tag or give a custom "
                "threshold"
            )
        if len(available) > 1:
            raise ForecastError(
                f"{tag.source_name} has both {kind} limits; choose whether the limit is an "
                "upper or a lower one"
            )
        direction = available[0]
    limit = limits[direction]
    if limit is None:
        raise ForecastError(
            f"{tag.source_name} has no {kind} {'high' if direction == 1 else 'low'} limit; "
            "set it on the tag or give a custom threshold"
        )
    return float(limit), direction


def _own_limit(session: Session, request: ForecastRequest, limit: float) -> float:
    """A custom value: for a sensor, one that its instrument can show."""
    tag = next(iter(get_tags(session, [request.tag_id or 0])), None)
    if request.target is Target.DI or tag is None:
        return limit
    low, high = tag.range_lo, tag.range_hi
    if request.target is Target.RESIDUAL:  # a difference of two values
        low, high = tag.range_lo - tag.range_hi, tag.range_hi - tag.range_lo
    if not low <= limit <= high:
        raise ForecastError(
            f"The limit must be within {low:g} to {high:g} {tag.unit}, the range of "
            f"{tag.source_name}"
        )
    return limit


def _threshold(session: Session, request: ForecastRequest) -> tuple[float, int | None]:
    if request.threshold_kind is ThresholdKind.CUSTOM:
        if request.threshold is None or not np.isfinite(request.threshold):
            raise ForecastError("Give the custom threshold")
        return _own_limit(session, request, float(request.threshold)), request.direction
    if request.threshold_kind in PLANT_LIMITS:
        return _plant_limit(session, request, request.threshold_kind)
    if request.target is not Target.DI:
        raise ForecastError(
            "A sensor target takes the tag's alarm, zone or trip limit, or a custom threshold in "
            "the sensor's units"
        )
    rules = [r for r in list_alert_rules(session, request.model_id) if r.spec.kind is RuleKind.DI]
    if not rules:
        raise ForecastError("The model has no DI alert rule")
    spec = rules[0].spec
    limit = spec.warning if request.threshold_kind is ThresholdKind.WARNING else spec.alert
    return float(limit), 1  # DI limits are upper limits


def _alert_for(session: Session, request: ForecastRequest) -> int | None:
    if request.alert_id is not None:
        try:
            alert = get_alert(session, request.alert_id)
        except AlertError:
            raise ForecastError(f"Alert {request.alert_id} does not exist") from None
        # PHI-001 §12: the alert's own forecast sets its urgency: its DI or its most
        # important sensor for a DI alert, its sensor for a sensor alert. The screen names
        # the alert only for those; an exploratory forecast is sent without one.
        if alert.model_id != request.model_id:
            raise ForecastError(f"Alert {request.alert_id} belongs to another model")
        return alert.id
    kind = RuleKind.DI if request.target is Target.DI else RuleKind.SENSOR
    tag = None if request.target is Target.DI else request.tag_id
    matching = [
        a
        for a in list_alerts(session, model_id=request.model_id)
        if a.kind is kind and a.tag_id == tag
    ]
    return max(matching, key=lambda a: a.raised_at).id if matching else None


def run_forecast(
    session: Session,
    actor: Actor,
    request: ForecastRequest,
    bands: UrgencyBands | None = None,
    *,
    chosen_by: int | None = None,
) -> ForecastView:
    """UC-11: fit the target over the window, store the forecast with its alert. `chosen_by`:
    who chose what to forecast, when the system repeats a person's forecast."""
    try:
        model = get_model_by_id(session, request.model_id)
    except ModelError:  # authorised first, so a refused user learns nothing (decision 6.7)
        authorize(actor, Permission.RUN_FORECASTS, None, what="forecasts")
        raise ForecastError(f"Model {request.model_id} does not exist") from None
    authorize(
        actor,
        Permission.RUN_FORECASTS,
        asset_path(session, model.asset_code),
        what=f"forecasts on {model.asset_code}",
    )
    if request.window_days not in WINDOW_DAYS:
        raise ForecastError("The fit window is 24 hours, 3 days or 7 days")
    version_id, at = _scored_version(session, model)
    source_name = None
    if request.target is not Target.DI:
        version = next(v for v in model.versions if v.id == version_id)
        sensor = next((s for s in version.sensors if s.tag_id == request.tag_id), None)
        if sensor is None:
            raise ForecastError("Choose a sensor of the model for a sensor target")
        source_name = sensor.source_name
    threshold, direction = _threshold(session, request)
    alert_id = _alert_for(session, request)
    if request.threshold_kind is ThresholdKind.CUSTOM:
        alert_id = None  # a trial

    start = at - timedelta(days=request.window_days)
    basis: ReferenceBasis | None = None
    reference: float | None = None
    if request.target is Target.CORRECTED:
        basis, reference = _reference(session, version_id, source_name or "", request.reference)
        residuals = quarter_hour_means(session, version_id, "residual", start, at, request.tag_id)
        means = [(ts, value + reference) for ts, value in residuals]
    else:
        means = quarter_hour_means(
            session, version_id, request.target.value, start, at, request.tag_id
        )
    times = [ts + BIN / 2 for ts, _ in means]  # a mean stands for its quarter hour's middle
    t_days = np.array([(ts - at).total_seconds() / 86_400 for ts in times])
    values = np.array([v for _, v in means])
    kind = request.threshold_kind
    result: Forecast = forecast(t_days, values, threshold, direction=direction, bands=bands)
    if request.then_trip and result.passed and kind in (ThresholdKind.ALARM, ThresholdKind.ZONE):
        (tag,) = get_tags(session, [request.tag_id or 0])
        trip = plant_limits(tag, ThresholdKind.TRIP)[result.direction]
        if trip is not None:
            kind, threshold = ThresholdKind.TRIP, trip
            result = forecast(t_days, values, trip, direction=result.direction, bands=bands)
    elif kind is ThresholdKind.TRIP:
        # With the alarm still ahead, the time to the trip is a question beside it: stored
        # with the alert, it would make the alert look less urgent than it is.
        (tag,) = get_tags(session, [request.tag_id or 0])
        alarm = plant_limits(tag, ThresholdKind.ALARM)[result.direction]
        if alarm is not None and (level_now(values) - alarm) * result.direction < 0:
            alert_id = None

    # PHI-001 §12.3: a forecast is re-run every cycle it is viewed. Asked again before a new
    # cycle is scored, it is the same forecast: the stored one is returned.
    same = session.scalars(
        select(ForecastRow)
        .where(
            ForecastRow.version_id == version_id,
            ForecastRow.at == at,
            ForecastRow.target == request.target.value,
            ForecastRow.tag_id.is_(None)
            if request.target is Target.DI
            else ForecastRow.tag_id == request.tag_id,
            ForecastRow.threshold_kind == kind.value,
            ForecastRow.threshold == threshold,
            ForecastRow.direction == result.direction,
            ForecastRow.window_days == request.window_days,
            ForecastRow.alert_id.is_(None)
            if alert_id is None
            else ForecastRow.alert_id == alert_id,
            ForecastRow.reference_basis.is_(None)
            if basis is None
            else ForecastRow.reference_basis == basis.value,
        )
        .order_by(ForecastRow.id.desc())
        .limit(1)
    ).first()
    if same is not None:
        return _view(same)

    row = ForecastRow(
        model_id=model.id,
        version_id=version_id,
        alert_id=alert_id,
        target=request.target.value,
        tag_id=request.tag_id if request.target is not Target.DI else None,
        threshold_kind=kind.value,
        threshold=threshold,
        direction=result.direction,
        window_days=request.window_days,
        at=at,
        method=result.fit.method.value if result.fit else None,
        params=dict(result.fit.params) if result.fit else {},
        r2=round(result.fit.r2, 4) if result.fit else None,
        points=result.points,
        valid=result.valid,
        reason=result.reason,
        median_h=result.median_h,
        lower_h=result.lower_h,
        upper_h=result.upper_h,
        urgency=result.urgency.value,
        reference_basis=None if basis is None else basis.value,
        reference_value=reference,
        series={
            "ts": [ts.isoformat() for ts in times],
            "y": [round(float(v), 6) for v in values],
            "source_name": source_name,
        },
        created_by=actor.user_id or chosen_by,
    )
    session.add(row)
    session.flush()
    session.refresh(row)
    return _view(row)


def _reference(
    session: Session, version_id: int, source_name: str, wanted: Reference
) -> tuple[ReferenceBasis, float]:
    """x_ref of the load-corrected value, from the version's training statistics."""
    try:
        loaded = load_version(session, version_id)
        stored = loaded.estimate_reference.get(source_name)
        median = loaded.medians[source_name]
    except (ArtefactError, KeyError):
        raise ForecastError("The version has no training statistics for this sensor") from None
    if stored is None:
        if wanted is Reference.P90:
            raise ForecastError(
                "This version was trained before the P90 reference was stored; retrain the "
                "model, or use the median reference"
            )
        return ReferenceBasis.SENSOR_MEDIAN, median
    if wanted is Reference.P90:
        return ReferenceBasis.ESTIMATE_P90, stored[1]
    return ReferenceBasis.ESTIMATE_MEDIAN, stored[0]


def get_forecast(session: Session, forecast_id: int) -> ForecastView:
    row = session.get(ForecastRow, forecast_id)
    if row is None:
        raise ForecastError(f"Forecast {forecast_id} does not exist")
    return _view(row)


def list_forecasts(
    session: Session,
    *,
    model_id: int | None = None,
    alert_id: int | None = None,
    limit: int = 20,
    light: bool = False,
) -> list[ForecastView]:
    """Newest first. `light`: without the readings each one was fitted to (`series`)."""
    name = ForecastRow.series["source_name"].astext
    query = select(ForecastRow, name).order_by(ForecastRow.id.desc()).limit(limit)
    if light:
        query = query.options(defer(ForecastRow.series))
    if model_id is not None:
        query = query.where(ForecastRow.model_id == model_id)
    if alert_id is not None:
        query = query.where(ForecastRow.alert_id == alert_id)
    return [_view(r, light=light, source_name=n) for r, n in session.execute(query).all()]


def resting_models(session: Session) -> frozenset[int]:
    """The models whose machine does not run or settles after a start. Nothing it did before
    goes on meanwhile, so its forecast rests, as in a planned outage (`held_alerts`)."""
    return frozenset(s.model_id for s in get_runtime_statuses(session) if _rests(s))


def _rests(status: RuntimeStatusView) -> bool:
    return status.band is Band.NOT_RUNNING or status.settling_until is not None


def stored_for_alerts(session: Session, alert_ids: Iterable[int]) -> dict[int, ForecastView]:
    """The newest forecast stored with each alert, without `series`. Once an alert is past the
    model's own DI limit, a forecast against that limit is over: it would read "limit passed"
    where the plant's alarm is what counts."""
    severities = alert_severities(session, alert_ids)
    if not severities:
        return {}
    past = [i for i, severity in severities.items() if severity is Severity.ALERT]
    over = and_(ForecastRow.alert_id.in_(past), ForecastRow.target == Target.DI.value)
    newest = (
        select(func.max(ForecastRow.id))
        .where(ForecastRow.alert_id.in_(severities), ~over, _NO_TRIAL)
        .group_by(ForecastRow.alert_id)
    )
    return {f.alert_id: f for f in _light_views(session, newest).values() if f.alert_id is not None}


def latest_for_alerts(session: Session, alert_ids: Iterable[int]) -> dict[int, ForecastView]:
    """What counts now of `stored_for_alerts` (the alert list's urgency, FR-PRG-02)."""
    return _still_counting(session, stored_for_alerts(session, alert_ids))


def latest_for_models(session: Session, model_ids: Iterable[int]) -> dict[int, ForecastView]:
    """The newest forecast of each model that counts now, whether or not it has an alert."""
    newest = (
        select(func.max(ForecastRow.id))
        .where(ForecastRow.model_id.in_(list(model_ids)), _NO_TRIAL)
        .group_by(ForecastRow.model_id)
    )
    found = {f.model_id: f for f in _light_views(session, newest).values()}
    return _still_counting(session, found)


def _light_views(session: Session, ids: Select[int]) -> dict[int, ForecastView]:
    rows = session.execute(
        select(ForecastRow, ForecastRow.series["source_name"].astext)
        .options(defer(ForecastRow.series))
        .where(ForecastRow.id.in_(ids))
    ).all()
    return {row.id: _view(row, light=True, source_name=name) for row, name in rows}


def _still_counting(session: Session, found: dict[int, ForecastView]) -> dict[int, ForecastView]:
    """Without the forecasts that rest, and those from before a stand: a machine that runs again
    was not on its way to the limit in between."""
    statuses = {s.model_id: s for s in get_runtime_statuses(session)} if found else {}

    def counts(f: ForecastView) -> bool:
        status = statuses.get(f.model_id)
        if status is None:
            return True
        same = status.version_id == f.version_id
        return not _rests(status) and not (same and status.since - f.at > REPEAT_EVERY)

    return {key: f for key, f in found.items() if counts(f)}


def describe(
    view: ForecastView,
    unit: str = "",
    horizon_h: float = HORIZON_H,
    now: datetime | None = None,
) -> str:
    """PHI-001 §12.3 wording: "Reaches 90 °C in 52-53 h (median 52.5 h) at reference
    operating conditions". Counted from `now`, or else from the time of the forecast."""
    if not view.valid:
        return view.reason or "No trend to threshold"
    left = time_left(view, now or view.at)
    level = f"{view.threshold:g}{(' ' + unit) if unit else ''}"
    # PHI-001 §12.3: a load-corrected forecast is at reference operating conditions.
    basis = (
        "at reference operating conditions"
        if view.target is Target.CORRECTED
        else "at the current trend"
    )
    if view.passed:
        return f"Past {level} already"
    if left.lower_h is None or left.lower_h > horizon_h:
        return f"Not reached within {median_text(horizon_h)} {basis}"
    if left.median_h is None or left.median_h > horizon_h:
        return (
            f"May reach {level} from {median_text(left.lower_h)} on, but more likely not "
            f"within {median_text(horizon_h)}, {basis}"
        )
    if left.upper_h is not None and left.upper_h < 0:
        return f"Was to reach {level} by now {basis}"
    return (
        f"Reaches {level} in {interval_text(max(left.lower_h, 0), left.upper_h, horizon_h)} "
        f"(median {median_text(left.median_h)}) {basis}"
    )


def median_text(hours: float) -> str:
    """ "18 h", "6.5 d", "13 d" (the SCR-04 panel words it the same way)."""
    if hours < 1:
        return "now"
    if hours < 48:
        return f"{round(hours)} h"
    days = hours / 24
    return f"{days:.1f} d" if days < 10 else f"{round(days)} d"


def interval_text(lower: float, upper: float | None, horizon_h: float = HORIZON_H) -> str:
    """ "4-9 days", "6-30 h", "18 h to beyond 30 d" (wireframes 02 and 04)."""
    dash = "\u2013"  # the PDS uses an en dash for ranges
    if upper is None or upper > horizon_h:
        return f"{median_text(lower)} to beyond {median_text(horizon_h)}"
    if upper < 48:
        return f"{round(lower)}{dash}{max(round(upper), 1)} h"
    return f"{math.floor(lower / 24)}{dash}{math.ceil(upper / 24)} days"
