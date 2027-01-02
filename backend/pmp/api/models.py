"""Models with their versions, runtime status and alert rules; score and sensor-output
trends (ARC §7.3; FR-MOD-06, -07, FR-RUN-04, FR-VIS-02, NFR-PERF-03)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.alerting import (
    DEFAULT_SENSOR_ALERT,
    DEFAULT_SENSOR_WARNING,
    DEPLOY_CHECKS,
    AlertRuleError,
    AlertRuleSpec,
    AlertState,
    ApprovalView,
    RuleKind,
    alerts_raised_since,
    apply_approval,
    approve_version,
    cannot_approve,
    di_alert_limits,
    estimate_rules,
    list_alert_rules,
    request_approval,
    rule_states,
    rules_from_dict,
    set_alert_rules,
    suggest_rules,
    version_approvals,
    withdraw_request,
)
from pmp.api.common import asset_for, can_see, not_found, utc
from pmp.api.deps import SignedIn, database_of, settings_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import Permission, audit_change, person_names
from pmp.dataquality import Rule, read_sensors
from pmp.modelling import (
    MAX_FALSE_PER_WEEK,
    MIN_SENSORS,
    Action,
    FalseAlertEstimate,
    ModelCache,
    ModelError,
    ModelHead,
    ModelView,
    SavedComparison,
    VersionHead,
    VersionView,
    asset_path,
    change_status,
    definition_from_dict,
    get_model_by_id,
    list_comparisons,
    list_model_heads,
    model_of_version,
    open_review_counts,
    preview_training_data,
    save_draft,
    start_training,
)
from pmp.registry import TagView, find_asset, get_tags, list_subtree, list_tags
from pmp.scoring import (
    MAX_PX,
    SHADOW_DAYS,
    RescoreError,
    RescoreRequest,
    RuntimeStatusView,
    Trend,
    TrendError,
    cycle_outputs,
    get_runtime_statuses,
    latest_cycle,
    output_trends,
    queue_rescore,
    score_trend,
    score_trends,
    shadow_report,
    status_periods,
    unused_periods,
    zone_value,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/models", tags=["models"])
User = Annotated[SignedIn, Depends(signed_in)]
MAX_TRENDS = 100  # models whose trends one request may ask for


class RuntimeOut(BaseModel):
    status: str
    reason: str | None
    since: datetime
    last_cycle: datetime | None
    version_id: int | None
    band: str
    di: float | None
    health: float | None
    settling_until: datetime | None = Field(
        default=None, description="after a start: when it is scored again; else null"
    )


class VersionSummary(BaseModel):
    id: int
    version: int
    status: str
    algorithm: str
    created_at: datetime
    status_changed_at: datetime | None = Field(
        default=None, description="when it reached its status (trained, deployed ...)"
    )


class Approval(StrEnum):
    """A Validated version's approval by a second engineer."""

    NONE = "none"  # not requested yet
    REQUESTED = "requested"
    APPROVED = "approved"


class ApprovalRequestOut(BaseModel):
    """A request that waits for the approval of a second engineer."""

    at: datetime
    own: bool = Field(description="the signed-in user asked for it, so someone else approves")


class ModelOut(BaseModel):
    id: int
    asset_code: str
    name: str
    description: str
    latest: VersionSummary
    in_service: VersionSummary | None
    runtime: RuntimeOut | None
    alerts_30d: int = Field(default=0, description="alerts raised in the last 30 days")
    open_reviews: int = Field(
        default=0, description="open requests to review the limits or retrain (UC-13 2a)"
    )
    approval: Approval | None = Field(
        default=None,
        description="the latest version's approval; null when it is not Validated or this "
        "installation deploys without approval",
    )
    approval_request: ApprovalRequestOut | None = Field(
        default=None, description="of the latest version, while it waits"
    )
    limits_requested: bool = Field(
        default=False, description="new alert limits for the version in service wait for approval"
    )
    limits_request: ApprovalRequestOut | None = Field(
        default=None, description="of these limits, while they wait"
    )
    too_few_sensors: bool = Field(
        default=False,
        description=f"the version in service has fewer than {MIN_SENSORS} sensors: it was "
        "made before the minimum and keeps running; a new version needs more sensors",
    )


class SensorOut(BaseModel):
    tag_id: int
    source_name: str
    description: str
    required: bool


class PeriodOut(BaseModel):
    start: datetime
    end: datetime


class OutagePeriodOut(PeriodOut):
    reason: str


class AlertRulesIn(BaseModel):
    """{"di": {"warning": 15, "alert": 25, ...}, "sensors": [{"tag": ..., ...}]}"""

    di: dict[str, Any] | None = None
    sensors: list[dict[str, Any]] = Field(default_factory=list)


class ApprovalOut(BaseModel):
    """The request to deploy a version with these limits, and its approval."""

    rules: AlertRulesIn
    note: str
    requested_by: str | None
    requested_at: datetime
    approved_by: str | None
    approved_at: datetime | None
    approval_note: str
    cannot_approve: str | None = Field(
        description="why the signed-in user may not approve it; null: they may"
    )


class VersionOut(VersionSummary):
    sensors: list[SensorOut]
    training_periods: list[PeriodOut]
    validation_period: PeriodOut | None
    mode_filters: list[str]
    exclusion_periods: list[PeriodOut] = Field(default_factory=list)
    maintenance_periods: list[PeriodOut] = Field(
        default_factory=list, description="left out of training and validation for maintenance"
    )
    outage_periods: list[PeriodOut] = Field(
        default_factory=list, description="left out of them for a planned outage"
    )
    params: dict[str, Any]
    metrics: dict[str, Any] | None
    error: str | None
    artefact_sha256: str | None
    approval: ApprovalOut | None = None


class AlertRuleOut(BaseModel):
    id: int
    kind: str
    tag_id: int | None
    warning: float
    alert: float
    persistence_n: int
    persistence_m: int
    on_delay_s: int
    deadband: float
    clear_cycles: int
    enabled: bool
    state: str = Field(description="Normal, an open alert's state, or Out of service")


class ModelDetailOut(ModelOut):
    approval_required: bool = Field(
        description="a second engineer approves a version before it is deployed"
    )
    versions: list[VersionOut]
    alert_rules: list[AlertRuleOut]


def _summary(v: VersionHead) -> VersionSummary:
    return VersionSummary(
        id=v.id,
        version=v.version,
        status=v.status.value,
        algorithm=v.algorithm,
        created_at=v.created_at,
        status_changed_at=v.status_changed_at,
    )


def _runtime(r: RuntimeStatusView | None) -> RuntimeOut | None:
    if r is None:
        return None
    return RuntimeOut(
        status=r.status.value,
        reason=r.reason,
        since=r.since,
        last_cycle=r.last_cycle,
        version_id=r.version_id,
        band=r.band.value,
        di=r.di,
        health=r.health,
        settling_until=r.settling_until,
    )


def _approval_state(m: ModelHead, approvals: dict[int, ApprovalView]) -> Approval | None:
    if m.latest.status.value != "Validated":
        return None
    found = approvals.get(m.latest.id)
    if found is None:
        return Approval.NONE
    return Approval.APPROVED if found.approved else Approval.REQUESTED


def _model_out(
    m: ModelHead,
    runtime: RuntimeStatusView | None,
    alerts: int = 0,
    reviews: int = 0,
    approvals: dict[int, ApprovalView] | None = None,  # None: this installation needs none
    reader: int | None = None,
) -> ModelOut:
    current = m.in_service
    limits = (approvals or {}).get(current.id) if current else None
    asked = (approvals or {}).get(m.latest.id) if m.latest.status.value == "Validated" else None

    def waits(request: ApprovalView | None) -> ApprovalRequestOut | None:
        if request is None or request.approved:
            return None
        own = reader is not None and request.requested_by == reader
        return ApprovalRequestOut(at=request.requested_at, own=own)

    return ModelOut(
        approval=None if approvals is None else _approval_state(m, approvals),
        approval_request=waits(asked),
        limits_request=waits(limits),
        limits_requested=limits is not None and not limits.approved,
        alerts_30d=alerts,
        open_reviews=reviews,
        id=m.id,
        asset_code=m.asset_code,
        name=m.name,
        description=m.description,
        latest=_summary(m.latest),
        in_service=_summary(current) if current else None,
        runtime=_runtime(runtime),
        too_few_sensors=current is not None and current.sensors < MIN_SENSORS,
    )


def _visible_model(session: Session, user: SignedIn, model_id: int) -> ModelView:
    try:
        model = get_model_by_id(session, model_id)
    except ModelError:
        raise not_found("Model") from None
    if not can_see(user, asset_path(session, model.asset_code)):
        raise not_found("Model")
    return model


class ComparisonReadingOut(BaseModel):
    """What one set of limits found. Totals are over all compared models; `lead_h` follows
    the order of `faults`."""

    found: int
    median_lead_h: float | None = Field(description="median warning before the faults found")
    false_per_model_week: float
    lead_h: list[float | None] = Field(description="warning before each fault; null: missed")


class ComparedAlgorithmOut(BaseModel):
    algorithm: str
    label: str = Field(description="the algorithm with the parameters that were changed")
    nrmse: float | None = Field(description="mean error on normal operation")
    di_only: ComparisonReadingOut = Field(description="the Deviation Index rule alone")
    with_sensor_rules: ComparisonReadingOut = Field(
        description="with the alert rule on every sensor, at the suggested limits"
    )
    equal_false: ComparisonReadingOut | None = Field(
        description="with limits scaled to the false-alert target; null: not met at any scale"
    )


class ComparisonOut(BaseModel):
    id: int
    created_at: datetime
    start: datetime = Field(description="of the period the algorithms scored")
    end: datetime
    models: int = Field(description="models compared, this one included")
    fault_count: int = Field(description="detectable faults on all compared models")
    target_false_per_model_week: float
    faults: list[str] = Field(description="the faults on this model's equipment")
    candidates: list[ComparedAlgorithmOut]


@router.get(
    "/{model_id}/comparisons",
    response_model=list[ComparisonOut],
    summary="Algorithms compared on this model (`pmp compare`), newest first",
)
def get_comparisons(request: Request, user: User, model_id: int) -> list[ComparisonOut]:
    with database_of(request).session() as session:
        model = _visible_model(session, user, model_id)
        saved = list_comparisons(session, model_id)
    return [_comparison(c, model.asset_code) for c in saved]


def _comparison(saved: SavedComparison, asset_code: str) -> ComparisonOut:
    """Totals over all models, but single faults only of this equipment: the others may be
    outside what the user can see."""
    faults = saved.result["faults"]
    own = [i for i, fault in enumerate(faults) if fault["asset"] == asset_code]

    def reading(values: dict[str, Any]) -> ComparisonReadingOut:
        return ComparisonReadingOut(**{**values, "lead_h": [values["lead_h"][i] for i in own]})

    return ComparisonOut(
        id=saved.id,
        created_at=saved.created_at,
        start=saved.start,
        end=saved.end,
        models=saved.models,
        fault_count=len(faults),
        target_false_per_model_week=saved.result["target_false_per_model_week"],
        faults=[faults[i]["description"] for i in own],
        candidates=[
            ComparedAlgorithmOut(
                algorithm=c["algorithm"],
                label=c["label"],
                nrmse=c["nrmse"],
                di_only=reading(c["di_only"]),
                with_sensor_rules=reading(c["with_sensor_rules"]),
                equal_false=None if c["equal_false"] is None else reading(c["equal_false"]),
            )
            for c in saved.result["candidates"]
        ],
    )


@router.get("", response_model=list[ModelOut], summary="Models with runtime status")
def get_models(
    request: Request,
    user: User,
    asset: Annotated[str | None, Query(description="asset code")] = None,
) -> list[ModelOut]:
    with database_of(request).session() as session:
        if asset is not None:
            asset_for(session, user, asset)
        models = list_model_heads(session, asset)
        runtimes = {r.model_id: r for r in get_runtime_statuses(session)}
        paths = {a.code: a.path for a in list_subtree(session)}
        rates = alerts_raised_since(session, datetime.now(UTC) - timedelta(days=30))
        reviews = open_review_counts(session)
        approvals = (
            version_approvals(
                session,
                [v.id for m in models for v in (m.latest, m.in_service) if v is not None],
            )
            if settings_of(request).model_approval
            else None
        )
    return [
        _model_out(
            m,
            runtimes.get(m.id),
            rates.get(m.id, 0),
            reviews.get(m.id, 0),
            approvals,
            user.actor.user_id,
        )
        for m in models
        if can_see(user, paths[m.asset_code])
    ]


class TrendOut(BaseModel):
    start: datetime
    end: datetime
    raw: bool = Field(description="True: every cycle; False: min and max per bucket")
    bucket_s: float | None
    source: str = Field(description="raw, or hourly (the hourly aggregates, above 30 days)")
    ts: list[datetime]
    min: dict[str, list[float | None]]
    max: dict[str, list[float | None]]


def _period(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    end = utc(end, "to") or datetime.now(UTC)
    start = utc(start, "from") or end - timedelta(days=1)
    return start, end


def _trend_out(trend: Trend) -> dict[str, Any]:
    return {
        "start": trend.start,
        "end": trend.end,
        "raw": trend.raw,
        "bucket_s": trend.bucket_s,
        "source": trend.source,
        "ts": trend.ts,
        "min": trend.min,
        "max": trend.max,
    }


Px = Annotated[int, Query(ge=1, le=MAX_PX, description="chart width: at most this many points")]
From = Annotated[datetime | None, Query(alias="from", description="default: 1 day before `to`")]
To = Annotated[datetime | None, Query(alias="to", description="default: now")]


class ModelTrendOut(TrendOut):
    model_id: int
    alert_limit: float | None = Field(description="of the Deviation Index; null: no alert rule")


@router.get(
    "/scores",
    response_model=list[ModelTrendOut],
    summary="DI and Health trends of every model in service at or below an asset",
)
def get_scores_below(
    request: Request,
    user: User,
    under: Annotated[str, Query(description="asset code, a unit for example")],
    start: From = None,
    end: To = None,
    px: Px = 200,
) -> list[ModelTrendOut]:
    begin, finish = _period(start, end)
    with database_of(request).session() as session:
        root = find_asset(session, under)
        if root is None or not can_see(user, root.path):
            raise not_found("Asset")
        below = {a.code for a in list_subtree(session, root.code)}
        ids = [m.id for m in list_model_heads(session) if m.in_service and m.asset_code in below]
        if len(ids) > MAX_TRENDS:
            raise ProblemError(
                400, "too_many_models", "Too many models", f"At most {MAX_TRENDS}: choose a unit."
            )
        try:
            trends = score_trends(session, ids, begin, finish, px)
        except TrendError as error:
            raise ProblemError(400, "invalid_period", "Invalid trend request", str(error)) from None
        limits = di_alert_limits(session, ids)
    return [
        ModelTrendOut(model_id=m, alert_limit=limits.get(m), **_trend_out(trends[m])) for m in ids
    ]


@router.get("/{model_id}", response_model=ModelDetailOut, summary="A model in full")
def get_model(request: Request, user: User, model_id: int) -> ModelDetailOut:
    with database_of(request).session() as session:
        model = _visible_model(session, user, model_id)
        runtime = next((r for r in get_runtime_statuses(session) if r.model_id == model_id), None)
        rules = list_alert_rules(session, model_id)
        states = rule_states(session, model_id)
        required = settings_of(request).model_approval
        approvals = version_approvals(session, [v.id for v in model.versions])
        people = {u for a in approvals.values() for u in (a.requested_by, a.approved_by)}
        names = person_names(session, people)
        path = asset_path(session, model.asset_code)
        reviews = open_review_counts(session).get(model_id, 0)
    may_approve = user.session.principal.grant(Permission.MODELS, path)

    def approval_out(v: VersionView) -> ApprovalOut | None:
        found = approvals.get(v.id)
        if found is None:
            return None
        return ApprovalOut(
            rules=_rules_body(list(found.rules), {s.tag_id: s.source_name for s in v.sensors}),
            note=found.note,
            requested_by=names.get(found.requested_by or 0),
            requested_at=found.requested_at,
            approved_by=names.get(found.approved_by or 0),
            approved_at=found.approved_at,
            approval_note=found.approval_note,
            cannot_approve=cannot_approve(user.actor, v, found)
            if may_approve
            else "Your role cannot approve models",
        )

    versions = [
        VersionOut(
            **_summary(v.head).model_dump(),
            sensors=[
                SensorOut(
                    tag_id=s.tag_id,
                    source_name=s.source_name,
                    description=s.description,
                    required=s.required,
                )
                for s in v.sensors
            ],
            training_periods=[PeriodOut(start=p.start, end=p.end) for p in v.training_periods],
            validation_period=(
                PeriodOut(start=v.validation_period.start, end=v.validation_period.end)
                if v.validation_period
                else None
            ),
            mode_filters=list(v.mode_filters),
            exclusion_periods=[PeriodOut(start=p.start, end=p.end) for p in v.exclusion_periods],
            maintenance_periods=[
                PeriodOut(start=p.start, end=p.end) for p in v.maintenance_periods
            ],
            outage_periods=[PeriodOut(start=p.start, end=p.end) for p in v.outage_periods],
            params=dict(v.params),
            metrics=dict(v.metrics) if v.metrics else None,
            error=v.error,
            artefact_sha256=v.artefact_sha256,
            approval=approval_out(v),
        )
        for v in model.versions
    ]
    return ModelDetailOut(
        **_model_out(
            model.head,
            runtime,
            reviews=reviews,
            approvals=approvals if required else None,
        ).model_dump(),
        approval_required=required,
        versions=versions,
        alert_rules=[
            AlertRuleOut(
                id=r.id,
                kind=r.spec.kind.value,
                tag_id=r.spec.tag_id,
                warning=r.spec.warning,
                alert=r.spec.alert,
                persistence_n=r.spec.persistence_n,
                persistence_m=r.spec.persistence_m,
                on_delay_s=r.spec.on_delay_s,
                deadband=r.spec.deadband,
                clear_cycles=r.spec.clear_cycles,
                enabled=r.spec.enabled,
                state=states.get(r.id, AlertState.NORMAL).value,
            )
            for r in rules
        ],
    )


class UnusedOut(BaseModel):
    start: datetime = Field(description="first cycle not used")
    end: datetime = Field(description="last cycle not used")
    status: str = Field(description="NE 107 status")
    rule: str | None


class SensorTrendOut(TrendOut):
    tag_id: int
    source_name: str
    unused: list[UnusedOut] = Field(
        default_factory=list,
        description="runs of cycles in which the sensor was not used in scoring (FR-VIS-02)",
    )


VersionNo = Annotated[
    int | None, Query(ge=1, description="only this version (number); default: every version")
]


def _version_id(model: ModelView, number: int | None) -> int | None:
    if number is None:
        return None
    found = next((v.id for v in model.versions if v.version == number), None)
    if found is None:
        raise not_found("Model version")
    return found


@router.get("/{model_id}/scores", response_model=TrendOut, summary="DI and Health trend")
def get_scores(
    request: Request,
    user: User,
    model_id: int,
    start: From = None,
    end: To = None,
    px: Px = 1000,
    version: VersionNo = None,
) -> TrendOut:
    begin, finish = _period(start, end)
    with database_of(request).session() as session:
        model = _visible_model(session, user, model_id)
        version_id = _version_id(model, version)
        try:
            trend = score_trend(session, model_id, begin, finish, px, version_id=version_id)
        except TrendError as error:
            raise ProblemError(400, "invalid_period", "Invalid trend request", str(error)) from None
    return TrendOut(**_trend_out(trend))


@router.get(
    "/{model_id}/outputs",
    response_model=list[SensorTrendOut],
    summary="Actual, predicted, residual, q and z per sensor",
)
def get_outputs(
    request: Request,
    user: User,
    model_id: int,
    tags: Annotated[
        str | None, Query(description="comma-separated source names; default: all sensors")
    ] = None,
    start: From = None,
    end: To = None,
    px: Px = 1000,
    version: VersionNo = None,
) -> list[SensorTrendOut]:
    begin, finish = _period(start, end)
    with database_of(request).session() as session:
        model = _visible_model(session, user, model_id)
        only = _version_id(model, version)
        sensors = {s.source_name: s.tag_id for v in model.versions for s in v.sensors}
        wanted = [t.strip() for t in tags.split(",") if t.strip()] if tags else list(sensors)
        unknown = [t for t in wanted if t not in sensors]
        if unknown:
            raise ProblemError(400, "unknown_tag", "Not sensors of this model", ", ".join(unknown))
        try:
            trends = output_trends(
                session,
                [v.id for v in model.versions if only is None or v.id == only],
                [sensors[t] for t in wanted],
                begin,
                finish,
                px,
            )
        except TrendError as error:
            raise ProblemError(400, "invalid_period", "Invalid trend request", str(error)) from None
        unused = unused_periods(
            session,
            [v.id for v in model.versions if only is None or v.id == only],
            [sensors[t] for t in wanted],
            begin,
            finish,
        )
    return [
        SensorTrendOut(
            tag_id=sensors[t],
            source_name=t,
            unused=[UnusedOut(**vars(u)) for u in unused[sensors[t]]],
            **_trend_out(trends[sensors[t]]),
        )
        for t in wanted
    ]


class StatusPeriodOut(BaseModel):
    start: datetime
    end: datetime
    status: str
    reason: str | None


@router.get(
    "/{model_id}/status-periods",
    response_model=list[StatusPeriodOut],
    summary="When the model was not scoring normally (shaded on the DI trend)",
)
def get_status_periods(
    request: Request,
    user: User,
    model_id: int,
    start: From = None,
    end: To = None,
    version: VersionNo = None,
) -> list[StatusPeriodOut]:
    begin, finish = _period(start, end)
    with database_of(request).session() as session:
        model = _visible_model(session, user, model_id)
        try:
            periods = status_periods(
                session, model_id, begin, finish, version_id=_version_id(model, version)
            )
        except TrendError as error:
            raise ProblemError(400, "invalid_period", "Invalid period", str(error)) from None
    return [StatusPeriodOut(**vars(p)) for p in periods]


class SensorNowOut(BaseModel):
    tag_id: int
    source_name: str
    description: str
    unit: str
    required: bool
    actual: float | None
    predicted: float | None
    residual: float | None
    z: float | None
    contribution: float | None = Field(description="share of the DI, 0 to 1")
    dq_status: str = Field(description="NE 107 status at this cycle")
    dq_rule: str | None
    used: bool | None = Field(description="whether the value was used in this cycle")
    sigma: float | None = Field(description="residual sigma: z = residual / sigma")
    warning: float = Field(description="|z| warning limit (the sensor rule's, or the default)")
    alert: float
    alarm_lo: float | None = Field(default=None, description="the tag's DCS alarm low")
    alarm_hi: float | None = Field(default=None, description="the tag's DCS alarm high")
    trip_lo: float | None = Field(default=None, description="the tag's trip low")
    trip_hi: float | None = Field(default=None, description="the tag's trip high")
    zone_ab: float | None = Field(default=None, description="its vibration zone boundary A/B")
    zone_bc: float | None = Field(default=None, description="zone boundary B/C")
    zone_cd: float | None = Field(default=None, description="zone boundary C/D")
    zone: str | None = Field(default=None, description='zone of the actual value, e.g. "C"')


class ZonedOut(BaseModel):
    """A tag with zone limits that the model does not use."""

    tag_id: int
    source_name: str
    description: str
    unit: str
    actual: float | None
    zone_ab: float | None
    zone_bc: float | None
    zone_cd: float | None
    zone: str | None


class LatestOut(BaseModel):
    version_id: int
    version: int
    ts: datetime | None = Field(description="the cycle; null if the version was never scored")
    sensors: list[SensorNowOut]
    zoned: list[ZonedOut] = Field(
        default=[], description="other tags of the equipment with vibration zone limits"
    )


def _model_cache(request: Request) -> ModelCache:
    cache: ModelCache | None = getattr(request.app.state, "model_cache", None)
    if cache is None:
        cache = ModelCache()  # versions never change once trained, so nothing goes stale
        request.app.state.model_cache = cache
    return cache


@router.get(
    "/{model_id}/latest",
    response_model=LatestOut,
    summary="Every sensor's outputs at the latest cycle, or at a chosen time (contributors)",
)
def get_latest(
    request: Request,
    user: User,
    model_id: int,
    version: VersionNo = None,
    at: Annotated[
        datetime | None,
        Query(description="the cycle at or before this time (FR-DIA-01: any timestamp)"),
    ] = None,
) -> LatestOut:
    if at is not None:
        at = utc(at, "at")
    with database_of(request).session() as session:
        model = _visible_model(session, user, model_id)
        chosen = _version_id(model, version)
        if chosen is None and at is not None:
            # the version that scored the cycle nearest before `at`
            found = [(latest_cycle(session, v.id, at), v.id) for v in model.versions]
            scored = [(ts, v) for ts, v in found if ts is not None]
            chosen = max(scored)[1] if scored else None
        if chosen is None:
            current = model.in_service or model.latest
            chosen = current.id
        view = next(v for v in model.versions if v.id == chosen)
        ts = latest_cycle(session, chosen, at)
        rows = {r.tag_id: r for r in (cycle_outputs(session, chosen, ts) if ts else [])}
        tags = {t.id: t for t in get_tags(session, [s.tag_id for s in view.sensors])}
        limits = {
            r.spec.tag_id: (r.spec.warning, r.spec.alert)
            for r in list_alert_rules(session, model_id)
            if r.spec.kind is RuleKind.SENSOR
        }
        sigmas: dict[str, float] = {}
        if view.artefact_sha256:
            try:
                loaded = _model_cache(request).get(session, chosen)
                sigmas = {name: scale.sigma for name, scale in loaded.scales.items()}
            except ModelError:
                logger.warning("Cannot load version %s for its scales", chosen)
        others = [t for t in list_tags(session, model.asset_code) if t.zones and t.id not in tags]
        read = (
            read_sensors(session, ts, [t.id for t in others], store=False) if ts and others else {}
        )
    out = []
    for sensor in view.sensors:
        row = rows.get(sensor.tag_id)
        tag = tags.get(sensor.tag_id)
        warning, alert = limits.get(sensor.tag_id, (DEFAULT_SENSOR_WARNING, DEFAULT_SENSOR_ALERT))
        out.append(
            SensorNowOut(
                tag_id=sensor.tag_id,
                source_name=sensor.source_name,
                description=sensor.description,
                unit=tag.unit if tag else "",
                required=sensor.required,
                actual=row.actual if row else None,
                predicted=row.predicted if row else None,
                residual=row.residual if row else None,
                z=row.z if row else None,
                contribution=row.contribution if row else None,
                dq_status=row.dq_status if row else "Failure",
                dq_rule=row.dq_rule if row else "stale",
                used=row.used if row else None,
                sigma=sigmas.get(sensor.source_name),
                warning=warning,
                alert=alert,
                alarm_lo=tag.alarm_lo if tag else None,
                alarm_hi=tag.alarm_hi if tag else None,
                trip_lo=tag.trip_lo if tag else None,
                trip_hi=tag.trip_hi if tag else None,
                zone_ab=tag.zones.ab if tag else None,
                zone_bc=tag.zones.bc if tag else None,
                zone_cd=tag.zones.cd if tag else None,
                zone=_zone(tag, row.actual, Rule(row.dq_rule or Rule.NONE), bool(row.used))
                if tag and row
                else None,
            )
        )
    zoned = []
    for tag in others:
        r = read.get(tag.id)
        zone = _zone(tag, r.value, r.state.rule, r.state.usable) if r is not None else None
        zoned.append(
            ZonedOut(
                tag_id=tag.id,
                source_name=tag.source_name,
                description=tag.description,
                unit=tag.unit,
                actual=r.value if r is not None and zone is not None else None,
                zone_ab=tag.zones.ab,
                zone_bc=tag.zones.bc,
                zone_cd=tag.zones.cd,
                zone=zone,
            )
        )
    return LatestOut(version_id=chosen, version=view.version, ts=ts, sensors=out, zoned=zoned)


def _zone(tag: TagView, value: float | None, rule: Rule, usable: bool) -> str | None:
    """As the alerts judge it."""
    judged = zone_value(tag, value, rule, usable)
    return tag.zones.zone(judged) if judged is not None else None


# ------------------------------------------------------------------ changes (UC-05, UC-06)


class ModelIn(BaseModel):
    """A model definition, as in data/demo/models/k101.json: asset, name, sensors,
    training_periods, validation_period, mode_filters, exclusion_periods, params,
    alert_rules. Relative times
    such as "-30d" are resolved against now."""

    model_config = {"extra": "allow"}

    asset: str
    name: str


class TrainIn(BaseModel):
    confirm_healthy: bool = Field(
        default=False,
        description="the equipment was healthy in the training periods (PHI-001 §7.2); "
        "training is refused without it",
    )


class QueuedTraining(BaseModel):
    version: VersionSummary
    job_id: int | None


def _model_problem(error: Exception) -> ProblemError:
    problems = getattr(error, "problems", None) or [str(error)]
    return ProblemError(
        400, "model_refused", "Model change refused", "; ".join(problems), problems=problems
    )


def _detail(request: Request, user: SignedIn, model_id: int) -> ModelDetailOut:
    return get_model(request, user, model_id)


@router.post("", status_code=201, response_model=ModelDetailOut, summary="Save a model (Draft)")
def post_model(request: Request, user: User, body: ModelIn) -> ModelDetailOut:
    data = body.model_dump()
    try:
        with database_of(request).session() as session:
            definition = definition_from_dict(data, datetime.now(UTC))
            model = save_draft(session, user.actor, definition)
            # Rules are the model's, so the version in service uses them too: a definition
            # without alert_rules (a new version's draft) leaves them as they are.
            if data.get("alert_rules") is not None:
                sensors = {s.source_name: s.tag_id for s in model.latest.sensors}
                set_alert_rules(
                    session,
                    user.actor,
                    model.id,
                    rules_from_dict(data["alert_rules"], sensors),
                    needs_approval=settings_of(request).model_approval,
                )
            model_id = model.id
    except (ModelError, AlertRuleError) as error:
        raise _model_problem(error) from None
    return _detail(request, user, model_id)


class SensorUseOut(BaseModel):
    source_name: str
    description: str
    required: bool
    usable_share: float = Field(description="share of the in-mode training cycles")
    flagged: bool = Field(description="usable in less than 90 % of the in-mode cycles")


class TrainingDataOut(BaseModel):
    cycle_s: int
    cycles: int
    retained: int
    mode_removed: int = Field(description="cycles outside the operating mode")
    quality_removed: int = Field(
        description="in-mode cycles failing data quality or the coverage rule"
    )
    maintenance: list[PeriodOut] = Field(
        description="left out for maintenance of the equipment, before any other rule"
    )
    outages: list[OutagePeriodOut] = Field(
        description="left out for planned outages of it or of what it is part of"
    )
    excluded_removed: int = Field(description="cycles inside the periods excluded on the trend")
    outlier_removed: int = Field(description="cycles with a sensor at |robust z| > 4")
    multivariate_removed: int = Field(
        description="cycles further from every operating cluster than 99.9 % of the data"
    )
    clusters: list[int] = Field(
        description="retained cycles per operating cluster, largest first (2 to 8 clusters)"
    )
    blocked: str | None = Field(description="why training would be blocked (UC-05 6a)")
    sensors: list[SensorUseOut]
    bucket_s: int = Field(description="width of the trend's time buckets")
    buckets: list[datetime] = Field(description="start of each bucket that holds cycles")
    excluded: list[float] = Field(description="per bucket: share of cycles not retained")
    values: dict[str, list[float | None]] = Field(
        description="per sensor (source name), per bucket: mean usable value"
    )


@router.post(
    "/training-data",
    response_model=TrainingDataOut,
    summary="What the cleansing rules leave of the training periods (nothing is saved)",
)
def post_training_data(
    request: Request,
    user: User,
    body: ModelIn,
    px: Annotated[int, Query(ge=10, le=MAX_PX)] = 600,
) -> TrainingDataOut:
    try:
        with database_of(request).session() as session:
            definition = definition_from_dict(body.model_dump(), datetime.now(UTC))
            preview = preview_training_data(session, user.actor, definition, points=px)
    except ModelError as error:
        raise _model_problem(error) from None
    return TrainingDataOut(
        cycle_s=preview.cycle_s,
        cycles=preview.cycles,
        retained=preview.retained,
        mode_removed=preview.mode_removed,
        quality_removed=preview.quality_removed,
        excluded_removed=preview.excluded_removed,
        outlier_removed=preview.outlier_removed,
        multivariate_removed=preview.multivariate_removed,
        maintenance=[PeriodOut(start=p.start, end=p.end) for p in preview.maintenance],
        outages=[
            OutagePeriodOut(start=o.start_at, end=o.end_at, reason=o.reason)
            for o in preview.outages
        ],
        clusters=[c.cycles for c in preview.clusters],
        blocked=preview.blocked,
        sensors=[
            SensorUseOut(
                source_name=u.source_name,
                description=u.description,
                required=u.required,
                usable_share=u.usable_share,
                flagged=u.flagged,
            )
            for u in preview.sensors
        ],
        bucket_s=preview.bucket_s,
        buckets=list(preview.buckets),
        excluded=list(preview.excluded),
        values={name: list(v) for name, v in preview.values.items()},
    )


@router.put(
    "/{model_id}/alert-rules", response_model=ModelDetailOut, summary="Replace the alert rules"
)
def put_alert_rules(
    request: Request, user: User, model_id: int, body: AlertRulesIn
) -> ModelDetailOut:
    try:
        with database_of(request).session() as session:
            model = _visible_model(session, user, model_id)
            sensors = {s.source_name: s.tag_id for s in model.latest.sensors}
            set_alert_rules(
                session,
                user.actor,
                model_id,
                rules_from_dict(body.model_dump(), sensors),
                needs_approval=settings_of(request).model_approval,
            )
    except AlertRuleError as error:
        raise _model_problem(error) from None
    return _detail(request, user, model_id)


@router.get("/{model_id}/versions", response_model=list[VersionOut], summary="A model's versions")
def get_versions(request: Request, user: User, model_id: int) -> list[VersionOut]:
    return get_model(request, user, model_id).versions


@router.post(
    "/{model_id}/versions",
    status_code=202,
    response_model=QueuedTraining,
    summary="Train the Draft version (the worker runs the job)",
)
def post_training(
    request: Request, user: User, model_id: int, body: TrainIn | None = None
) -> QueuedTraining:
    try:
        with database_of(request).session() as session:
            model = _visible_model(session, user, model_id)
            view, job_id = start_training(
                session,
                user.actor,
                model.asset_code,
                model.name,
                confirmed_healthy=bool(body and body.confirm_healthy),
            )
    except ModelError as error:
        raise _model_problem(error) from None
    return QueuedTraining(version=_summary(view.head), job_id=job_id)


versions = APIRouter(prefix="/api/v1/versions", tags=["models"])


class RescoreIn(BaseModel):
    start: datetime
    end: datetime = Field(description="exclusive; never past the latest live cycle")


class QueuedRescore(BaseModel):
    job_id: int


@versions.post(
    "/{version_id}/rescore",
    status_code=202,
    response_model=QueuedRescore,
    summary="Re-score a past period as a background job (FR-RUN-05)",
)
def post_rescore(request: Request, user: User, version_id: int, body: RescoreIn) -> QueuedRescore:
    try:
        with database_of(request).session() as session:
            job_id = queue_rescore(
                session,
                user.actor,
                RescoreRequest(version_id, body.start, body.end),
                datetime.now(UTC),
            )
    except RescoreError as error:
        if "does not exist" in str(error):
            raise not_found("Model version") from None
        raise ProblemError(400, "rescore_refused", "Cannot re-score", str(error)) from None
    return QueuedRescore(job_id=job_id)


class RuleAlertsOut(BaseModel):
    kind: str = Field(description="di or sensor")
    tag_id: int | None
    source_name: str | None
    warning: float
    alerts: int = Field(description="raised on the hold-out")
    per_week: float


class FalseAlertsOut(BaseModel):
    per_week: float = Field(description="false alerts per model-week on the hold-out, all rules")
    allowed_per_week: float = Field(description="PHI-001 §7.6: at most this many")
    accepted: bool
    holdout_days: float
    uncertain: bool = Field(description="the hold-out is shorter than a week")
    per_rule: bool = Field(
        description="false: a version trained before the hold-out was kept; only the total "
        "with the proposed limits is known"
    )
    rules: list[RuleAlertsOut]


class SuggestedLimitsOut(BaseModel):
    rules: AlertRulesIn = Field(description="the rules with the suggested limits, to save")
    before: FalseAlertsOut
    after: FalseAlertsOut
    met: bool = Field(description="the suggestion meets PHI-001 §7.6")


def _version_rules(
    session: Session, user: SignedIn, version_id: int, body: AlertRulesIn
) -> tuple[list[AlertRuleSpec], dict[int, str]]:
    """The body's rules against the version's sensors; tag id -> source name."""
    try:
        model = model_of_version(session, version_id)
    except ModelError:
        raise not_found("Model version") from None
    if not can_see(user, asset_path(session, model.asset_code)):
        raise not_found("Model version")
    version = next(v for v in model.versions if v.id == version_id)
    sensors = {s.source_name: s.tag_id for s in version.sensors}
    specs = rules_from_dict(body.model_dump(), sensors)
    return specs, {tag: name for name, tag in sensors.items()}


def _false_alerts(estimate: FalseAlertEstimate, names: dict[int, str]) -> FalseAlertsOut:
    return FalseAlertsOut(
        per_week=estimate.per_week,
        allowed_per_week=MAX_FALSE_PER_WEEK,
        accepted=estimate.accepted,
        holdout_days=estimate.holdout_days,
        uncertain=estimate.uncertain,
        per_rule=estimate.with_deployed_limits,
        rules=[
            RuleAlertsOut(
                kind="di" if r.tag_id is None else "sensor",
                tag_id=r.tag_id,
                source_name=None if r.tag_id is None else names.get(r.tag_id),
                warning=r.warning,
                alerts=r.alerts,
                per_week=r.per_week,
            )
            for r in estimate.rules
        ],
    )


def _rules_body(specs: list[AlertRuleSpec], names: dict[int, str]) -> AlertRulesIn:
    def fields(spec: AlertRuleSpec) -> dict[str, Any]:
        return {
            "warning": spec.warning,
            "alert": spec.alert,
            "persistence_n": spec.persistence_n,
            "persistence_m": spec.persistence_m,
            "on_delay_s": spec.on_delay_s,
            "deadband": spec.deadband,
            "clear_cycles": spec.clear_cycles,
            "enabled": spec.enabled,
        }

    di = next((fields(s) for s in specs if s.kind is RuleKind.DI), None)
    sensors = [
        {"tag": names[s.tag_id], **fields(s)}
        for s in specs
        if s.kind is RuleKind.SENSOR and s.tag_id is not None
    ]
    return AlertRulesIn(di=di, sensors=sensors)


@versions.post(
    "/{version_id}/false-alerts",
    response_model=FalseAlertsOut,
    summary="False alerts these rules would raise on the version's hold-out, per rule",
)
def post_false_alerts(
    request: Request, user: User, version_id: int, body: AlertRulesIn
) -> FalseAlertsOut:
    try:
        with database_of(request).session() as session:
            specs, names = _version_rules(session, user, version_id, body)
            return _false_alerts(estimate_rules(session, version_id, specs), names)
    except (ModelError, AlertRuleError) as error:
        raise _model_problem(error) from None


@versions.post(
    "/{version_id}/suggested-limits",
    response_model=SuggestedLimitsOut,
    summary="Raise the noisiest rules' limits just enough for PHI-001 §7.6",
)
def post_suggested_limits(
    request: Request, user: User, version_id: int, body: AlertRulesIn
) -> SuggestedLimitsOut:
    try:
        with database_of(request).session() as session:
            specs, names = _version_rules(session, user, version_id, body)
            suggested, outcome = suggest_rules(session, version_id, specs)
    except (ModelError, AlertRuleError) as error:
        raise _model_problem(error) from None
    return SuggestedLimitsOut(
        rules=_rules_body(suggested, names),
        before=_false_alerts(outcome.before, names),
        after=_false_alerts(outcome.after, names),
        met=outcome.met,
    )


class ShadowOut(BaseModel):
    """What a version did in shadow: scored beside the version in service, without alerts."""

    start: datetime
    end: datetime
    cycles: int
    running: int = Field(
        description="cycles scored; the others were outside the operating mode or lacked data"
    )
    days: float = Field(description="of scored cycles")
    recommended_days: int
    enough: bool = Field(description="whether `days` reaches the recommended days")
    alerts: FalseAlertsOut = Field(
        description="what the limits submitted for approval, or else the model's, would have raised"
    )
    in_service_alerts: int = Field(
        description="alerts the model's version in service raised in the same time"
    )


@versions.get(
    "/{version_id}/shadow",
    response_model=ShadowOut | None,
    summary="How a version did in shadow; null before its first shadow score",
)
def get_shadow(request: Request, user: User, version_id: int) -> ShadowOut | None:
    with database_of(request).session() as session:
        _, names = _version_rules(session, user, version_id, AlertRulesIn())
        model = model_of_version(session, version_id)
        version = next(v for v in model.versions if v.id == version_id)
        asked = version_approvals(session, [version_id]).get(version_id)
        rules = asked.rules if asked else [r.spec for r in list_alert_rules(session, model.id)]
        report = shadow_report(
            session,
            model.id,
            version_id,
            int(version.params.get("cycle_s", 60)),
            [r for r in rules if r.tag_id is None or r.tag_id in names],
        )
    if report is None:
        return None
    return ShadowOut(
        start=report.start,
        end=report.end,
        cycles=report.cycles,
        running=report.running,
        days=report.result.holdout_days,
        recommended_days=SHADOW_DAYS,
        enough=report.long_enough,
        alerts=_false_alerts(report.result, names),
        in_service_alerts=report.in_service_alerts,
    )


class ApprovalRequestIn(BaseModel):
    rules: AlertRulesIn = Field(
        description="the limits to deploy the version with; in service: the new limits"
    )
    note: str = ""


class ApproveIn(BaseModel):
    requested_at: datetime = Field(description="of the request that was read")
    note: str = ""


@versions.post(
    "/{version_id}/approval-request",
    response_model=ModelDetailOut,
    summary="Ask a second engineer to approve a version, or new limits for the one in service",
)
def post_approval_request(
    request: Request, user: User, version_id: int, body: ApprovalRequestIn
) -> ModelDetailOut:
    try:
        with database_of(request).session() as session:
            specs, _ = _version_rules(session, user, version_id, body.rules)
            request_approval(session, user.actor, version_id, specs, body.note)
            model_id = model_of_version(session, version_id).id
    except (ModelError, AlertRuleError) as error:
        raise _model_problem(error) from None
    return _detail(request, user, model_id)


@versions.delete(
    "/{version_id}/approval-request",
    response_model=ModelDetailOut,
    summary="Withdraw or decline a request that is not approved yet",
)
def delete_approval_request(request: Request, user: User, version_id: int) -> ModelDetailOut:
    try:
        with database_of(request).session() as session:
            _version_rules(session, user, version_id, AlertRulesIn())  # exists and is visible
            withdraw_request(session, user.actor, version_id)
            model_id = model_of_version(session, version_id).id
    except ModelError as error:
        raise _model_problem(error) from None
    return _detail(request, user, model_id)


@versions.post(
    "/{version_id}/approval",
    response_model=ModelDetailOut,
    summary="Approve a version, or the new limits of the one in service, as second engineer",
)
def post_approval(request: Request, user: User, version_id: int, body: ApproveIn) -> ModelDetailOut:
    try:
        with database_of(request).session() as session:
            _version_rules(session, user, version_id, AlertRulesIn())  # exists and is visible
            approve_version(session, user.actor, version_id, body.requested_at, body.note)
            model_id = model_of_version(session, version_id).id
    except (ModelError, AlertRuleError) as error:
        raise _model_problem(error) from None
    return _detail(request, user, model_id)


@versions.post(
    "/{version_id}/{action}",
    response_model=ModelDetailOut,
    summary="Lifecycle: deploy, pause, resume, retire or reject (ARC Figure 7)",
)
def post_lifecycle(request: Request, user: User, version_id: int, action: Action) -> ModelDetailOut:
    try:
        with database_of(request).session() as session:
            try:
                model = model_of_version(session, version_id)
            except ModelError:
                raise not_found("Model version") from None
            if not can_see(user, asset_path(session, model.asset_code)):
                raise not_found("Model version")
            number = next(v.version for v in model.versions if v.id == version_id)
            if action is Action.DEPLOY and settings_of(request).model_approval:
                apply_approval(session, user.actor, version_id)
            change_status(
                session,
                user.actor,
                model.asset_code,
                model.name,
                action,
                version=number,
                deploy_checks=DEPLOY_CHECKS,
            )
            model_id = model.id
    except (ModelError, AlertRuleError) as error:
        if action is Action.DEPLOY:
            # The refusal is kept: who tried to deploy what, and why it was refused.
            with database_of(request).session() as session:
                audit_change(
                    session,
                    user.actor,
                    entity="model_version",
                    entity_id=version_id,
                    action="deploy_refused",
                    after={"reason": str(error)},
                )
        raise ProblemError(409, "invalid_transition", "Not possible", str(error)) from None
    return _detail(request, user, model_id)
