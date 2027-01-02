"""Alerts, the priority matrix and fleet KPIs (ARC §7.3; UC-10, FR-ALM-02, -03, -04,
FR-VIS-01).

Alert actions go through the alerting services, which check the user's role and scope
(ARC §9.2). Alerts on models outside the user's scope are left out of lists and are "not
found" when asked for by ID.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Text, case, cast, literal
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from pmp.alerting import (
    RANKED,
    SORTS,
    AlertChanged,
    AlertColumns,
    AlertError,
    AlertQuery,
    AlertState,
    AlertView,
    Judgement,
    RuleKind,
    Severity,
    Source,
    acknowledge,
    alert_counts,
    alert_history,
    cleared_times,
    get_alert,
    get_alerts,
    get_priority_matrix,
    held_alerts,
    judge,
    observe,
    persistence,
    search_alerts,
    set_priority,
    shelve,
    unshelve,
)
from pmp.api.common import (
    MAX_LIMIT,
    Page,
    asset_for,
    can_see,
    decode_cursor,
    encode_cursor,
    not_found,
    utc,
    visible_scopes,
)
from pmp.api.deps import (
    SignedIn,
    authenticate_api_key,
    database_of,
    resolve_user,
    settings_of,
    signed_in,
)
from pmp.api.forecasts import bands_of
from pmp.api.problems import ProblemError
from pmp.cases import (
    CaseQuery,
    case_number,
    cases_judging,
    count_cases,
    open_case_of,
    open_cases_for_alerts,
)
from pmp.core import ApiKeyScope, person_names
from pmp.dataquality import count_sensor_statuses
from pmp.modelling import (
    ReviewAction,
    ReviewSource,
    list_active_versions,
    model_assets,
    request_review,
    version_numbers,
)
from pmp.prognostics import ForecastView, UrgencyBands, latest_for_alerts, time_left
from pmp.registry import (
    AssetView,
    assets_within,
    get_tags,
    list_subtree,
    tags_within,
)
from pmp.scoring import band_counts, get_runtime_statuses

router = APIRouter(prefix="/api/v1", tags=["alerts"])
User = Annotated[SignedIn, Depends(signed_in)]


class _Model:
    def __init__(self, name: str, asset_id: int, asset_code: str, asset_path: str) -> None:
        self.name, self.asset_id, self.asset_code = name, asset_id, asset_code
        self.asset_path = asset_path


def _path_label(asset: AssetView, assets: dict[int, AssetView]) -> str:
    """ "Site A / Ammonia unit / K-101": the names above the asset, below the top of the
    hierarchy, then its code (wireframe 02)."""
    ids = [int(x) for x in asset.path.split(".")]
    above = [assets[i].name for i in ids[1:-1] if i in assets]
    return " / ".join([*above, asset.code])


def visible_models(session: Session, user: SignedIn | None) -> dict[int, _Model]:
    """Models whose asset the user may see, with their asset's ID, code and path.
    `None`: a results-read key, which reads every model (UC-18)."""
    assets = {a.id: a for a in list_subtree(session)}
    out = {}
    for model_id, (asset_id, name) in model_assets(session).items():
        asset = assets.get(asset_id)
        if asset is not None and (user is None or can_see(user, asset.path)):
            out[model_id] = _Model(name, asset_id, asset.code, _path_label(asset, assets))
    return out


class ConditionOut(BaseModel):
    source: Source = Field(
        description="model; zone: a vibration zone limit; alarm: a DCS alarm limit during a "
        "start; startup: unlike the earlier starts"
    )
    severity: str
    text: str = Field(description='e.g. "Zone D, above 8 mm/s"; empty for the model')


class AlertOut(BaseModel):
    id: int
    model_id: int
    model: str
    asset_id: int
    asset_code: str
    kind: str = Field(description="di or sensor")
    tag_id: int | None
    tag: str | None
    state: str
    severity: str
    priority: str | None = Field(description="null while out of service")
    raised_at: datetime
    condition_active: bool
    conditions: list[ConditionOut] = Field(
        default=[],
        description="what holds it, or last held it, the worst first; empty: the model alone",
    )
    ack_at: datetime | None
    shelved_until: datetime | None
    shelve_reason: str | None
    closed_at: datetime | None
    cleared_at: datetime | None = Field(
        default=None, description="when the condition returned to normal (null while active)"
    )
    judgement: Judgement | None = Field(
        default=None, description="what the alert turned out to be, once someone said so"
    )
    asset_path: str = Field(default="", description="e.g. Site A / Ammonia unit / K-101")
    version: int | None = Field(default=None, description="model version that raised it")
    di: float | None = Field(default=None, description="the model's latest DI")
    health: float | None = Field(default=None, description="the model's latest Health")
    persistence_n: int | None = Field(
        default=None, description="of the rule's last m cycles, how many met the severity"
    )
    persistence_m: int | None = None
    forecast_id: int | None = Field(
        default=None,
        description="the newest forecast stored with the alert (FR-PRG-02); null while the "
        "equipment does not run",
    )
    forecast_at: datetime | None = Field(default=None, description="the newest data of it")
    forecast_urgency: str | None = Field(default=None, description="its urgency as of now")
    forecast_lower_h: float | None = Field(
        default=None,
        description="its 80 % interval, in hours from now; below 0: that time has gone by. All "
        "are 0 when the limit was passed already",
    )
    forecast_upper_h: float | None = None
    forecast_median_h: float | None = None
    limit_at: datetime | None = Field(
        default=None,
        description="the earliest the limit may be reached; null: not within 30 days, or no "
        "forecast",
    )
    case_id: int | None = Field(default=None, description="the open case the alert is in")
    case_number: str | None = Field(default=None, description="C-nnnn")
    held_until: datetime | None = Field(
        default=None,
        description="the end of the planned outage that holds the alert: it is not evaluated "
        "until then, and its forecast is left out",
    )


class HistoryOut(BaseModel):
    ts: datetime
    action: str
    from_state: str | None
    to_state: str
    severity: str
    priority: str
    user_id: int | None
    user: str | None = Field(default=None, description="name of the person; null for the system")
    comment: str | None


class AlertDetailOut(AlertOut):
    trace: dict[str, Any] = Field(description="What the alert was based on (NFR-ACC-01)")
    history: list[HistoryOut]
    judging_case: str | None = Field(
        default=None,
        description="number of the case whose outcome judges the alert; null: a person does",
    )


def _forecasts(
    session: Session, alerts: list[AlertView], held: Mapping[int, datetime]
) -> dict[int, ForecastView]:
    """What is ahead of these alerts: nothing for one that has ended or is held by an outage."""
    ahead = [a.id for a in alerts if a.state is not AlertState.NORMAL and a.id not in held]
    return latest_for_alerts(session, ahead)


def _outs(
    session: Session, views: list[AlertView], models: dict[int, _Model], bands: UrgencyBands
) -> list[AlertOut]:
    tags = {t.id: t.source_name for t in get_tags(session, {v.tag_id for v in views if v.tag_id})}
    cleared = cleared_times(session, [v.id for v in views if not v.condition_active])
    numbers = version_numbers(session, {v.version_id for v in views})
    runtimes = {r.model_id: r for r in get_runtime_statuses(session)} if views else {}
    persisted = persistence(session, [v.id for v in views])
    now = datetime.now(UTC)
    held = held_alerts(session, views, now)
    forecasts = _forecasts(session, views, held)
    left = {i: time_left(f, now, bands) for i, f in forecasts.items()}
    cases = open_cases_for_alerts(session, [v.id for v in views])
    return [
        AlertOut(
            id=v.id,
            model_id=v.model_id,
            model=models[v.model_id].name,
            asset_id=models[v.model_id].asset_id,
            asset_code=models[v.model_id].asset_code,
            kind=v.kind.value,
            tag_id=v.tag_id,
            tag=tags.get(v.tag_id) if v.tag_id else None,
            state=v.state.value,
            severity=v.severity.value,
            priority=v.priority,
            raised_at=v.raised_at,
            condition_active=v.condition_active,
            conditions=[
                ConditionOut(source=c.source, severity=c.severity, text=c.text)
                for c in v.conditions
            ],
            ack_at=v.ack_at,
            shelved_until=v.shelved_until,
            shelve_reason=v.shelve_reason,
            closed_at=v.closed_at,
            cleared_at=cleared.get(v.id) if not v.condition_active else None,
            judgement=v.judgement,
            asset_path=models[v.model_id].asset_path,
            version=numbers.get(v.version_id),
            di=runtimes[v.model_id].di if v.model_id in runtimes else None,
            health=runtimes[v.model_id].health if v.model_id in runtimes else None,
            persistence_n=persisted[v.id][0] if v.id in persisted else None,
            persistence_m=persisted[v.id][1] if v.id in persisted else None,
            forecast_id=forecasts[v.id].id if v.id in forecasts else None,
            forecast_at=forecasts[v.id].at if v.id in forecasts else None,
            forecast_urgency=left[v.id].urgency.value if v.id in left else None,
            forecast_lower_h=left[v.id].lower_h if v.id in left else None,
            forecast_upper_h=left[v.id].upper_h if v.id in left else None,
            forecast_median_h=left[v.id].median_h if v.id in left else None,
            limit_at=left[v.id].limit_at if v.id in left else None,
            case_id=cases.get(v.id),
            case_number=case_number(cases[v.id]) if v.id in cases else None,
            held_until=held.get(v.id),
        )
        for v in views
    ]


URGENCY_RANK = {"Immediate": 0, "High": 1, "Medium": 2, "Low": 3, "None": 4}
StateName = Literal[
    "active",
    "Active-Unacknowledged",
    "Active-Acknowledged",
    "RTN-Unacknowledged",
    "Normal",
    "Shelved",
    "Out of service",
]


def _reader(request: Request) -> SignedIn | None:
    """A signed-in user, or (UC-18 step 3) a results-read key, which reads every alert."""
    if request.headers.get("authorization", "").lower().startswith("apikey "):
        authenticate_api_key(request, ApiKeyScope.RESULTS_READ)
        return None
    return resolve_user(request)


def _states(names: list[StateName] | None) -> tuple[AlertState, ...]:
    out: list[AlertState] = []
    for name in names or ():
        if name == "active":  # UC-18: ?state=active
            out += [AlertState.ACTIVE_UNACK, AlertState.ACTIVE_ACK]
        else:
            out.append(AlertState(name))
    return tuple(dict.fromkeys(out))


def _ranked(
    session: Session,
    query: AlertQuery,
    has_case: bool | None,
    urgency: list[str] | None,
    bands: UrgencyBands,
) -> AlertQuery:
    """Filters and sorts that need cases and forecasts (FR-ALM-03, plan 9.4)."""
    conditions: list[ColumnElement[bool]] = []
    rank: ColumnElement[Any] | None = None
    case_of = open_case_of(AlertColumns.id)
    if has_case is not None:
        conditions.append(case_of.exists() if has_case else ~case_of.exists())
    if query.sort == "case":
        rank = case_of.scalar_subquery()
    if urgency or query.sort == "urgency":
        # Worked out here as the list shows it. Only open alerts have one, and those are few.
        now = datetime.now(UTC)
        alerts, _ = search_alerts(
            session, replace(query, sort="default", open_only=True), limit=1_000_000
        )
        ahead = {
            str(i): time_left(f, now, bands).urgency.value
            for i, f in _forecasts(session, alerts, held_alerts(session, alerts, now)).items()
        }
        shown = literal(ahead, JSONB)[cast(AlertColumns.id, Text)].astext
        if urgency:
            conditions.append(shown.in_(urgency))
        if query.sort == "urgency":
            rank = case(URGENCY_RANK, value=shown)
    return replace(query, conditions=tuple(conditions), rank=rank)


@router.get("/alerts", response_model=Page[AlertOut], summary="The alert list (FR-ALM-03)")
def list_alert_page(
    request: Request,
    user: Annotated[SignedIn | None, Depends(_reader)],
    state: Annotated[
        list[StateName] | None, Query(description="a state, or active for both active states")
    ] = None,
    priority: Annotated[list[str] | None, Query()] = None,
    severity: Annotated[list[Severity] | None, Query()] = None,
    kind: RuleKind | None = None,
    asset: Annotated[str | None, Query(description="asset code: alerts at or below it")] = None,
    model_id: int | None = None,
    include_closed: bool = False,
    raised_after: Annotated[datetime | None, Query(description="age: raised at or after")] = None,
    raised_before: Annotated[datetime | None, Query(description="age: raised before")] = None,
    sort: Annotated[
        str,
        Query(
            description="default (PDS §4.2), newest, oldest, priority, severity, urgency, "
            "persistence or case"
        ),
    ] = "default",
    scope: Annotated[str | None, Query(description="asset code (ARC §7.3 name)")] = None,
    has_case: Annotated[bool | None, Query(description="linked to an open case or not")] = None,
    to_judge: Annotated[
        bool,
        Query(description="only alerts that ended without a case and that nobody has judged"),
    ] = False,
    urgency: Annotated[
        list[Literal["Immediate", "High", "Medium", "Low", "None"]] | None,
        Query(description="the urgency of the alert's latest forecast"),
    ] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> Page[AlertOut]:
    """Unacknowledged first, then priority, then age; out of service last (PDS §4.2);
    or sorted by age, priority or severity (FR-ALM-03)."""
    asset = asset or scope
    if sort not in SORTS:
        raise ProblemError(400, "invalid_sort", "Unknown sort", f"Use one of {', '.join(SORTS)}.")
    bands = bands_of(settings_of(request))
    with database_of(request).session() as session:
        models = visible_models(session, user)
        ids = set(models)
        if asset is not None:
            subtree = {a.id for a in list_subtree(session, asset_for(session, user, asset).code)}
            ids = {m for m in ids if models[m].asset_id in subtree}
        if model_id is not None:
            ids &= {model_id}
        query = AlertQuery(
            open_only=not (include_closed or to_judge),
            to_judge=to_judge,
            model_ids=tuple(sorted(ids)),
            states=_states(state),
            priorities=tuple(priority or ()),
            severities=tuple(severity or ()),
            kind=kind,
            raised_after=utc(raised_after, "raised_after"),
            raised_before=utc(raised_before, "raised_before"),
            sort=sort,
        )
        if to_judge:
            has_case = False  # the outcome of a case judges its alerts
        if has_case is not None or urgency or sort in RANKED:
            query = _ranked(
                session, query, has_case, list(urgency or ()), bands_of(settings_of(request))
            )
        after = decode_cursor(cursor) if cursor else None
        try:
            views, last = search_alerts(session, query, after=after, limit=limit)
        except AlertError as error:
            raise ProblemError(400, "invalid_cursor", "Invalid request", str(error)) from None
        items = _outs(session, views, models, bands)
    return Page[AlertOut](items=items, next_cursor=encode_cursor(last) if last else None)


def _visible_alert(session: Session, user: SignedIn, alert_id: int) -> AlertView:
    try:
        view = get_alert(session, alert_id)
    except AlertError:
        raise not_found("Alert") from None
    if view.model_id not in visible_models(session, user):
        raise not_found("Alert")
    return view


class AlertSettingsOut(BaseModel):
    max_shelve_days: int


@router.get(
    "/alerts/settings", response_model=AlertSettingsOut, summary="Limits the alert panel needs"
)
def get_alert_settings(request: Request, user: User) -> AlertSettingsOut:
    return AlertSettingsOut(max_shelve_days=settings_of(request).alert_max_shelve_days)


@router.get("/alerts/{alert_id}", response_model=AlertDetailOut, summary="One alert in full")
def get_one_alert(request: Request, user: User, alert_id: int) -> AlertDetailOut:
    with database_of(request).session() as session:
        view = _visible_alert(session, user, alert_id)
        (base,) = _outs(
            session, [view], visible_models(session, user), bands_of(settings_of(request))
        )
        events = alert_history(session, alert_id)
        names = person_names(session, {e.user_id for e in events if e.user_id is not None})
        history = [
            HistoryOut(
                ts=e.ts,
                action=e.action,
                from_state=e.from_state,
                to_state=e.to_state,
                severity=e.severity,
                priority=e.priority,
                user_id=e.user_id,
                user=names.get(e.user_id) if e.user_id is not None else None,
                comment=e.comment,
            )
            for e in events
        ]
        case_id = cases_judging(session, [alert_id]).get(alert_id)
    return AlertDetailOut(
        **base.model_dump(),
        trace=dict(view.trace),
        history=history,
        judging_case=case_number(case_id) if case_id is not None else None,
    )


class AckIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    comment: str | None = Field(default=None, max_length=2000)
    judgement: Judgement | None = Field(
        default=None, description="what those that have already ended turned out to be"
    )


class ShelveIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    reason: str = Field(min_length=1, max_length=2000)
    minutes: int = Field(gt=0, description="how long; at most the configured maximum (7 days)")
    request_review: bool = Field(
        default=False,
        description="the deviation is an operating condition the training did not cover: "
        "ask the model engineers to retrain (UC-09 3a)",
    )


class IdsIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)


class JudgeIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    judgement: Judgement = Field(
        description="real; false; sensor_issue; known_condition; outage: the equipment was "
        "being stopped, started or worked on"
    )
    comment: str | None = Field(default=None, max_length=2000)


class CommentIn(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


class ShelveOneIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)
    minutes: int = Field(gt=0)
    request_review: bool = False


class ObservationIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def _act(request: Request, user: SignedIn, ids: list[int], action: Any) -> list[AlertOut]:
    """Run an alert action on every ID or none (UC-10 bulk actions are all or nothing)."""
    try:
        with database_of(request).session() as session:
            models = visible_models(session, user)
            try:
                targets = get_alerts(session, ids)
            except AlertError:
                raise not_found("Alert") from None
            if any(v.model_id not in models for v in targets):
                raise not_found("Alert")
            changes: list[AlertChanged] = action(session, datetime.now(UTC))
            views = get_alerts(session, [c.alert_id for c in changes])
            return _outs(session, views, models, bands_of(settings_of(request)))
    except AlertError as error:
        raise ProblemError(
            409, "invalid_state", "Not possible in the alert's state", str(error)
        ) from None


@router.post("/alerts/ack", response_model=list[AlertOut], summary="Acknowledge alerts")
def post_ack(request: Request, user: User, body: AckIn) -> list[AlertOut]:
    def act(session: Session, now: datetime) -> list[AlertChanged]:
        changes = acknowledge(session, user.actor, body.ids, now, body.comment)
        if body.judgement is not None:
            ended = {c.alert_id for c in changes if c.state is AlertState.NORMAL}
            if ids := ended - set(cases_judging(session, ended)):
                judge(session, user.actor, ids, now, body.judgement)
        return changes

    return _act(
        request,
        user,
        body.ids,
        act,
    )


@router.post(
    "/alerts/judge",
    response_model=list[AlertOut],
    summary="Say what alerts that ended without a case turned out to be",
)
def post_judge(request: Request, user: User, body: JudgeIn) -> list[AlertOut]:
    def act(session: Session, now: datetime) -> list[AlertChanged]:
        if cases := cases_judging(session, body.ids):
            alert_id, case_id = min(cases.items())
            raise AlertError(f"The outcome of {case_number(case_id)} judges alert A-{alert_id}")
        return judge(session, user.actor, body.ids, now, body.judgement, body.comment)

    return _act(request, user, body.ids, act)


@router.post("/alerts/shelve", response_model=list[AlertOut], summary="Shelve alerts")
def post_shelve(request: Request, user: User, body: ShelveIn) -> list[AlertOut]:
    return _shelve(request, user, body.ids, body.reason, body.minutes, body.request_review)


@router.post("/alerts/unshelve", response_model=list[AlertOut], summary="End shelving early")
def post_unshelve(request: Request, user: User, body: IdsIn) -> list[AlertOut]:
    return _act(request, user, body.ids, lambda s, now: unshelve(s, user.actor, body.ids, now))


@router.post("/alerts/{alert_id}/ack", response_model=list[AlertOut], summary="Acknowledge")
def post_ack_one(
    request: Request, user: User, alert_id: int, body: CommentIn | None = None
) -> list[AlertOut]:
    comment = body.comment if body else None
    return _act(
        request,
        user,
        [alert_id],
        lambda s, now: acknowledge(s, user.actor, [alert_id], now, comment),
    )


@router.post(
    "/alerts/{alert_id}/observations",
    response_model=list[AlertOut],
    summary="Add an observation; the alert's state does not change",
)
def post_observation(
    request: Request, user: User, alert_id: int, body: ObservationIn
) -> list[AlertOut]:
    return _act(
        request,
        user,
        [alert_id],
        lambda s, now: observe(s, user.actor, alert_id, now, body.text),
    )


@router.post("/alerts/{alert_id}/shelve", response_model=list[AlertOut], summary="Shelve")
def post_shelve_one(
    request: Request, user: User, alert_id: int, body: ShelveOneIn
) -> list[AlertOut]:
    return _shelve(request, user, [alert_id], body.reason, body.minutes, body.request_review)


@router.post("/alerts/{alert_id}/unshelve", response_model=list[AlertOut], summary="Unshelve")
def post_unshelve_one(request: Request, user: User, alert_id: int) -> list[AlertOut]:
    return _act(request, user, [alert_id], lambda s, now: unshelve(s, user.actor, [alert_id], now))


def _shelve(
    request: Request,
    user: SignedIn,
    ids: list[int],
    reason: str,
    minutes: int,
    review: bool = False,
) -> list[AlertOut]:
    maximum = timedelta(days=settings_of(request).alert_max_shelve_days)

    def act(session: Session, now: datetime) -> list[AlertChanged]:
        changes = shelve(
            session,
            user.actor,
            ids,
            now,
            reason=reason,
            duration=timedelta(minutes=minutes),
            max_duration=maximum,
        )
        if review:  # UC-09 3a: one review request per model behind the shelved alerts
            for alert in get_alerts(session, ids):
                request_review(
                    session,
                    user.actor,
                    alert.model_id,
                    f"Alert A-{alert.id} was shelved as an operating condition the training "
                    f"did not cover: {reason.strip()}",
                    now=now,
                    action=ReviewAction.RETRAIN,
                    source=ReviewSource.ALERT,
                    alert_id=alert.id,
                )
        return changes

    return _act(request, user, ids, act)


# ------------------------------------------------------------------ priority matrix


class PriorityCell(BaseModel):
    criticality: str = Field(pattern="^[ABC]$")
    severity: Severity
    priority: str = Field(pattern="^P[1-4]$")


@router.get("/priority-matrix", response_model=list[PriorityCell], summary="FR-ALM-04")
def get_matrix(request: Request, user: User) -> list[PriorityCell]:
    with database_of(request).session() as session:
        matrix = get_priority_matrix(session)
    return [
        PriorityCell(criticality=c, severity=s, priority=p)
        for (c, s), p in sorted(matrix.items(), key=lambda kv: (kv[0][0], kv[0][1].value))
    ]


@router.put(
    "/priority-matrix",
    response_model=list[AlertOut],
    summary="Change one cell; open alerts it covers are re-prioritised",
)
def put_matrix(request: Request, user: User, body: PriorityCell) -> list[AlertOut]:
    try:
        with database_of(request).session() as session:
            changes = set_priority(
                session,
                user.actor,
                body.criticality,
                body.severity,
                body.priority,
                datetime.now(UTC),
            )
            models = visible_models(session, user)
            views = get_alerts(session, [c.alert_id for c in changes])
            return _outs(
                session,
                [v for v in views if v.model_id in models],
                models,
                bands_of(settings_of(request)),
            )
    except AlertError as error:
        raise ProblemError(400, "invalid_priority", "Invalid priority", str(error)) from None


# ------------------------------------------------------------------ fleet KPIs


class FleetKpis(BaseModel):
    assets_by_band: dict[str, int] = Field(description="monitored assets by their own band")
    open_alerts: dict[str, int] = Field(
        description="by priority (out of service and warnings excluded)"
    )
    warnings: int = Field(description="open warnings: the watch list")
    unacknowledged_alerts: dict[str, int]
    sensors_by_status: dict[str, int] = Field(description="NE 107 status of every sensor")
    models_by_status: dict[str, int] = Field(description="runtime status of deployed models")
    stale_models: list[int] = Field(
        description="deployed models with no cycle for 3 cycles (stale-data banner, SCR-01)"
    )
    last_cycle: datetime | None = Field(
        default=None, description="the newest scoring cycle of a visible model (live indicator)"
    )
    open_cases: int = Field(default=0, description="cases not closed or cancelled (FR-VIS-01)")


@router.get("/fleet/kpis", response_model=FleetKpis, summary="Fleet overview figures (SCR-01)")
def get_kpis(
    request: Request,
    user: User,
    asset: Annotated[str | None, Query(description="asset code: it and what is below it")] = None,
) -> FleetKpis:
    now = datetime.now(UTC)
    with database_of(request).session() as session:
        scopes = visible_scopes(user)
        under = [] if asset is None else [asset_for(session, user, asset).id]
        ids = set(session.scalars(assets_within(scopes, *under)).all())
        models = {m for m, (asset_id, _) in model_assets(session).items() if asset_id in ids}
        bands = {b.value: n for b, n in band_counts(session, ids).items()}
        counts = alert_counts(session, sorted(models))
        sensors = count_sensor_statuses(session, tags_within(scopes, *under))
        runtimes = {r.model_id: r for r in get_runtime_statuses(session)}
        deployed = [
            v
            for v in list_active_versions(session)
            if v.model_id in models and v.status.value == "Deployed"
        ]
        mine = CaseQuery(open_only=True, assets=assets_within(scopes, *under))
        open_cases = count_cases(session, mine)
    statuses = Counter(
        runtimes[v.model_id].status.value if v.model_id in runtimes else "Not scored yet"
        for v in deployed
    )
    stale = [
        v.model_id
        for v in deployed
        if (r := runtimes.get(v.model_id)) is None
        or r.last_cycle is None
        or now - r.last_cycle > timedelta(seconds=3 * v.cycle_s + 60)
    ]
    cycles = [r.last_cycle for m, r in runtimes.items() if m in models and r.last_cycle]
    return FleetKpis(
        last_cycle=max(cycles, default=None),
        assets_by_band=bands,
        open_alerts=counts["open"],
        warnings=sum(counts["warnings"].values()),
        unacknowledged_alerts=counts["unacknowledged"],
        sensors_by_status=sensors,
        models_by_status=dict(statuses),
        stale_models=sorted(stale),
        open_cases=open_cases,
    )
