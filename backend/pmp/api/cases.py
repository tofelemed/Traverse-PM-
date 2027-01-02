"""Cases (plan 8.4, UC-12, UC-13, FR-CAS-01 to -03, ARC §7: /cases)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import Select
from sqlalchemy.orm import Session

from pmp.alerting import get_alerts
from pmp.api.common import (
    Page,
    WorkDetailsBody,
    asset_for,
    bad_cursor,
    can_see,
    decode_cursor,
    details_body,
    encode_cursor,
    not_found,
    visible_asset,
    visible_scopes,
)
from pmp.api.deps import SignedIn, database_of, settings_of, signed_in
from pmp.api.forecasts import bands_of
from pmp.api.problems import ProblemError
from pmp.cases import (
    MAX_ATTACHMENT_BYTES,
    UNSET,
    ActionStatus,
    CaseConflictError,
    CaseDetail,
    CaseError,
    CaseKey,
    CaseQuery,
    CaseStatus,
    CaseSummary,
    Deadline,
    Outcome,
    add_action,
    add_attachment,
    add_comment,
    add_mode_tasks,
    assignable_people,
    attachment_file,
    change_status,
    close_case,
    complete_action,
    count_cases,
    create_case,
    deadlines,
    get_case,
    link_alerts,
    list_actions,
    page_of_cases,
    reopen_action,
    report_failure,
    similar_to_case,
    similar_to_equipment,
    update_action,
    update_case,
    work_effect,
)
from pmp.core import active_people, plant_day, user_names
from pmp.diagnostics import MAX_LEAD_DAYS
from pmp.registry import AssetLevel, assets_within, list_subtree

router = APIRouter(prefix="/api/v1", tags=["cases"])
User = Annotated[SignedIn, Depends(signed_in)]
INLINE_TYPES = {"image/png", "image/jpeg", "image/gif", "application/pdf", "text/plain"}
StatusName = Literal[
    "Open", "Investigating", "Action required", "Monitoring", "Closed", "Cancelled"
]
OutcomeName = Literal["true_finding", "false_alert", "sensor_issue", "known_condition"]


class CaseOut(BaseModel):
    id: int
    number: str = Field(description="C-nnnn")
    title: str
    status: StatusName
    priority: str
    asset_id: int
    asset_code: str
    asset_path: str
    assignee_id: int | None
    assignee: str | None = Field(description="display name")
    due: date | None
    work_order: str | None = Field(default=None, description="maintenance work order reference")
    overdue: bool
    outcome: OutcomeName | None
    review_requested: bool = Field(description="closing it asked the model engineers for a review")
    alert_ids: list[int]
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None
    lead_days: int | None = Field(description="days for parts and crew; null: not known")
    act_by: date | None = Field(
        description="the latest day to start: the earliest end of the soonest forecast of its "
        "active alerts, less the days for parts and crew; null: no limit within 30 days, or the "
        "work is done"
    )
    limit_at: datetime | None = Field(description="that earliest end")


class ActivityOut(BaseModel):
    id: int
    ts: datetime
    type: str = Field(
        description="created, comment, attachment, action, state_change, assignment, "
        "update, link or closure"
    )
    author_id: int | None
    author: str | None
    body: str
    data: dict[str, Any]
    attachment_id: int | None


class ActionOut(WorkDetailsBody):
    id: int
    description: str
    owner_id: int | None
    owner: str | None
    due: date | None
    status: Literal["open", "done"]
    created_at: datetime
    done_at: datetime | None


class AttachmentOut(BaseModel):
    id: int
    filename: str
    content_type: str
    size: int
    sha256: str
    created_at: datetime
    created_by: int | None


class CaseDetailOut(CaseOut):
    priority_set: bool = Field(description="the priority was edited, so new alerts keep it")
    confirmed_mode_id: int | None
    mode_other: str | None = Field(description="a failure mode the library does not have")
    avoided: bool = Field(description="marked as an avoided event")
    baseline_changed: bool = Field(description="a part was replaced or the machine realigned")
    value_estimate: float | None
    value_basis: str | None
    lessons: str | None
    dcs_alarm_at: datetime | None
    functional_failure_at: datetime | None
    cancel_reason: str | None
    created_by: int | None
    snapshot: dict[str, Any] = Field(description="immutable: what was known at creation")
    alert_states: dict[str, str] = Field(
        default_factory=dict, description="each linked alert's state now, by alert ID"
    )
    activities: list[ActivityOut]
    actions: list[ActionOut]
    attachments: list[AttachmentOut]


class PersonOut(BaseModel):
    id: int
    username: str
    display_name: str
    roles: list[str]


def _today(session: Session) -> date:
    return plant_day(session, datetime.now(UTC))


def _deadline_fields(c: CaseSummary, found: dict[int, Deadline]) -> dict[str, Any]:
    deadline = found.get(c.id)
    return {
        "lead_days": c.lead_days,
        "act_by": deadline.act_by if deadline else None,
        "limit_at": deadline.limit_at if deadline else None,
    }


def _summary_fields(
    c: CaseSummary, names: dict[int, str], today: date, found: dict[int, Deadline]
) -> dict[str, Any]:
    return {
        **_deadline_fields(c, found),
        "id": c.id,
        "number": c.number,
        "title": c.title,
        "status": c.status.value,
        "priority": c.priority,
        "asset_id": c.asset_id,
        "asset_code": c.asset_code,
        "asset_path": c.asset_path,
        "assignee_id": c.assignee_id,
        "assignee": names.get(c.assignee_id) if c.assignee_id else None,
        "due": c.due,
        "work_order": c.work_order,
        "overdue": c.overdue(today),
        "outcome": c.outcome.value if c.outcome else None,
        "review_requested": c.review_requested,
        "alert_ids": list(c.alert_ids),
        "created_at": c.created_at,
        "updated_at": c.updated_at,
        "closed_at": c.closed_at,
    }


def _display_names(session: Session, ids: set[int | None]) -> dict[int, str]:
    wanted = {i for i in ids if i is not None}
    people = {p.principal.user_id: p.display_name for p in active_people(session, wanted)}
    usernames = user_names(session, wanted)
    return {i: people.get(i) or usernames.get(i, f"user {i}") for i in wanted}


def detail_out(session: Session, c: CaseDetail) -> CaseDetailOut:
    names = _display_names(
        session,
        {c.assignee_id, c.created_by}
        | {a.author_id for a in c.activities}
        | {a.owner_id for a in c.actions},
    )
    return CaseDetailOut(
        **_summary_fields(c, names, _today(session), deadlines(session, [c])),
        priority_set=c.priority_set,
        confirmed_mode_id=c.confirmed_mode_id,
        mode_other=c.mode_other,
        avoided=c.avoided,
        baseline_changed=c.baseline_changed,
        value_estimate=c.value_estimate,
        value_basis=c.value_basis,
        lessons=c.lessons,
        dcs_alarm_at=c.dcs_alarm_at,
        functional_failure_at=c.functional_failure_at,
        cancel_reason=c.cancel_reason,
        created_by=c.created_by,
        snapshot=c.snapshot,
        alert_states={str(a.id): a.state.value for a in get_alerts(session, c.alert_ids)},
        activities=[
            ActivityOut(
                id=a.id,
                ts=a.ts,
                type=a.type.value,
                author_id=a.author_id,
                author=names.get(a.author_id) if a.author_id else None,
                body=a.body,
                data=a.data,
                attachment_id=a.attachment_id,
            )
            for a in c.activities
        ],
        actions=[
            ActionOut(
                id=a.id,
                description=a.description,
                owner_id=a.owner_id,
                owner=names.get(a.owner_id) if a.owner_id else None,
                due=a.due,
                status=a.status.value,
                created_at=a.created_at,
                done_at=a.done_at,
                **details_body(a.details),
            )
            for a in c.actions
        ],
        attachments=[
            AttachmentOut(
                id=a.id,
                filename=a.filename,
                content_type=a.content_type,
                size=a.size,
                sha256=a.sha256,
                created_at=a.created_at,
                created_by=a.created_by,
            )
            for a in c.attachments
        ],
    )


def _problem(error: CaseError) -> ProblemError:
    message = str(error)
    if isinstance(error, CaseConflictError):
        return ProblemError(409, "case_conflict", message)
    if "does not exist" in message:
        return not_found("Case, alert, action or attachment")
    return ProblemError(400, "case_refused", message)


def _visible_case(session: Session, user: SignedIn, case_id: int) -> CaseDetail:
    try:
        found = get_case(session, case_id)
    except CaseError:
        raise not_found("Case") from None
    if not can_see(user, found.asset_path):
        raise not_found("Case")
    return found


# ------------------------------------------------------------------ reads


class CasePage(Page[CaseOut]):
    total: int = Field(description="how many cases these filters leave, on all pages")


class CaseTotals(BaseModel):
    total: int
    open: int
    action_required: int
    overdue: int
    closed_30d: int = Field(description="closed in the last 30 days")


def _assets(session: Session, user: SignedIn, code: str | None) -> Select[int]:
    """The assets the user may see; with `code`, of those at or below it."""
    if code is None:
        return assets_within(visible_scopes(user))
    return assets_within(visible_scopes(user), asset_for(session, user, code).id)


def _place(cursor: str | None) -> CaseKey | None:
    if cursor is None:
        return None
    try:
        ended, priority, due, number = decode_cursor(cursor)
        return bool(ended), str(priority), date.fromisoformat(due), int(number)
    except (TypeError, ValueError):
        raise bad_cursor() from None


@router.get("/cases", response_model=CasePage, summary="The case list (SCR-09)")
def get_cases(
    request: Request,
    user: User,
    status: Annotated[list[StatusName] | None, Query()] = None,
    open_only: bool = False,
    priority: Annotated[list[str] | None, Query()] = None,
    assignee_id: int | None = None,
    mine: Annotated[bool, Query(description="only cases assigned to me")] = False,
    overdue: bool = False,
    outcome: OutcomeName | None = None,
    asset: Annotated[str | None, Query(description="asset code: cases at or below it")] = None,
    q: Annotated[
        str | None,
        Query(description="text in the title, number or equipment code", max_length=200),
    ] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> CasePage:
    """Open cases first, then priority, due date and newest."""
    after = _place(cursor)
    with database_of(request).session() as session:
        query = CaseQuery(
            statuses=tuple(CaseStatus(s) for s in status or ()),
            open_only=open_only,
            priorities=tuple(priority or ()),
            assignee_id=user.session.principal.user_id if mine else assignee_id,
            overdue_on=_today(session) if overdue else None,
            outcome=Outcome(outcome) if outcome else None,
            assets=_assets(session, user, asset),
            text=q,
        )
        cases, following = page_of_cases(session, query, after, limit)
        names = _display_names(session, {c.assignee_id for c in cases})
        today = _today(session)
        found = deadlines(session, cases)
        return CasePage(
            items=[CaseOut(**_summary_fields(c, names, today, found)) for c in cases],
            next_cursor=encode_cursor(following) if following else None,
            total=count_cases(session, query),
        )


@router.get("/cases/totals", response_model=CaseTotals, summary="How many cases there are")
def get_case_totals(
    request: Request,
    user: User,
    asset: Annotated[str | None, Query(description="asset code: cases at or below it")] = None,
) -> CaseTotals:
    with database_of(request).session() as session:
        every = CaseQuery(assets=_assets(session, user, asset))
        month = datetime.now(UTC) - timedelta(days=30)
        return CaseTotals(
            total=count_cases(session, every),
            open=count_cases(session, replace(every, open_only=True)),
            action_required=count_cases(
                session, replace(every, statuses=(CaseStatus.ACTION_REQUIRED,))
            ),
            overdue=count_cases(session, replace(every, overdue_on=_today(session))),
            closed_30d=count_cases(session, replace(every, closed_since=month)),
        )


class PlannedActionOut(ActionOut):
    overdue: bool
    due_of_case: bool = Field(description="the action has no date of its own: the case's is shown")
    case_id: int
    case_number: str
    case_title: str
    priority: str
    work_order: str | None
    assignee_id: int | None = Field(description="who the case is assigned to")
    asset_id: int
    asset_code: str
    asset_name: str
    unit_id: int | None
    unit: str | None
    forecast_urgency: str | None = Field(
        description="the soonest limit among the forecasts of the case's alerts"
    )
    forecast_lower_h: float | None = Field(
        description="its 80 % interval, in hours from now; below 0: that time has gone by"
    )
    forecast_upper_h: float | None
    forecast_at: datetime | None = Field(description="the newest data of that forecast")
    lead_days: int | None = Field(description="the case's days for parts and crew")
    act_by: date | None = Field(description="the latest day to start (see the case)")
    limit_at: datetime | None


@router.get(
    "/actions",
    response_model=list[PlannedActionOut],
    summary="The action plan: the actions of all cases, the earliest due or to start first",
)
def get_actions(
    request: Request,
    user: User,
    status: Literal["open", "done", "all"] = "open",
    mine: Annotated[
        bool,
        Query(description="I own the action, or nobody does and the case is mine"),
    ] = False,
    asset: Annotated[str | None, Query(description="asset code: at or below it")] = None,
) -> list[PlannedActionOut]:
    me = user.session.principal.user_id
    with database_of(request).session() as session:
        today = _today(session)
        assets = {a.id: a for a in list_subtree(session)}
        visible = {i for i, a in assets.items() if can_see(user, a.path)}
        if asset is not None:
            within = asset_for(session, user, asset)
            visible &= {a.id for a in list_subtree(session, within.code)}
        planned = list_actions(session, visible, None if status == "all" else ActionStatus(status))
        if mine:
            planned = [
                p
                for p in planned
                if p.action.owner_id == me
                or (p.action.owner_id is None and p.case.assignee_id == me)
            ]
        names = _display_names(session, {p.action.owner_id for p in planned})
        found = deadlines(
            session,
            {p.case.id: p.case for p in planned}.values(),
            bands=bands_of(settings_of(request)),
        )
        out = []
        for p in planned:
            machine = assets[p.case.asset_id]
            above = [assets[int(i)] for i in machine.path.split(".") if int(i) in assets]
            unit = next((a for a in above if a.level is AssetLevel.UNIT), None)
            deadline = found.get(p.case.id)
            left = deadline.left if deadline else None
            out.append(
                PlannedActionOut(
                    id=p.action.id,
                    description=p.action.description,
                    owner_id=p.action.owner_id,
                    owner=names.get(p.action.owner_id) if p.action.owner_id else None,
                    due=p.due,
                    status=p.action.status.value,
                    created_at=p.action.created_at,
                    done_at=p.action.done_at,
                    **details_body(p.action.details),
                    overdue=p.action.status is ActionStatus.OPEN
                    and p.due is not None
                    and p.due < today,
                    due_of_case=p.action.due is None and p.case.due is not None,
                    case_id=p.case.id,
                    case_number=p.case.number,
                    case_title=p.case.title,
                    priority=p.case.priority,
                    work_order=p.case.work_order,
                    assignee_id=p.case.assignee_id,
                    asset_id=machine.id,
                    asset_code=machine.code,
                    asset_name=machine.name,
                    unit_id=unit.id if unit else None,
                    unit=unit.name if unit else None,
                    forecast_urgency=left.urgency.value if left else None,
                    forecast_lower_h=left.lower_h if left else None,
                    forecast_upper_h=left.upper_h if left else None,
                    forecast_at=deadline.forecast.at if deadline else None,
                    **_deadline_fields(p.case, found),
                )
            )
        # Stable: those of one day keep the order of their priority.
        out.sort(key=lambda a: min(a.due or date.max, a.act_by or date.max))
        return out


class SimilarCaseOut(BaseModel):
    id: int
    number: str
    asset_id: int
    asset_code: str
    closed_at: datetime
    found: str = Field(description="the confirmed failure mode")
    lessons: str | None


@router.get(
    "/cases/similar",
    response_model=list[SimilarCaseOut],
    summary="Closed cases that found the failure mode of a case or of equipment with an alert",
)
def get_similar_cases(
    request: Request,
    user: User,
    case_id: Annotated[
        int | None, Query(description="by its confirmed mode, or while open its likely cause")
    ] = None,
    asset_id: Annotated[
        int | None, Query(description="by the likely cause of its active alerts")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[SimilarCaseOut]:
    """First on the same equipment, then on others of its type; the latest first."""
    with database_of(request).session() as session:
        within = assets_within(visible_scopes(user))
        if case_id is not None and asset_id is None:
            case = _visible_case(session, user, case_id)
            found = similar_to_case(session, case, within, limit)
        elif asset_id is not None and case_id is None:
            asset = visible_asset(session, user, asset_id)
            found = similar_to_equipment(session, asset, within, limit)
        else:
            raise ProblemError(400, "invalid_request", "Give either case_id or asset_id")
        return [SimilarCaseOut(**asdict(c)) for c in found]


@router.get("/cases/{case_id}", response_model=CaseDetailOut, summary="One case (SCR-05)")
def get_one_case(request: Request, user: User, case_id: int) -> CaseDetailOut:
    with database_of(request).session() as session:
        return detail_out(session, _visible_case(session, user, case_id))


class ModelEffectOut(BaseModel):
    model_id: int
    model: str
    before: float | None = Field(
        description="median Deviation Index of the last 24 h of operation before the first action"
    )
    after: float | None = Field(
        description="the same of the last 24 h of operation since the last action"
    )
    running_h: float = Field(description="hours of operation since the last action")


class WorkEffectOut(BaseModel):
    first_done: datetime | None = Field(description="when the first action was done")
    last_done: datetime | None
    until: datetime = Field(description="when the case was closed, or now")
    models: list[ModelEffectOut]
    active_alerts: list[int] = Field(description="alerts of the case that are still active")
    watch_h: int = Field(description="hours of operation to watch before closing")


@router.get(
    "/cases/{case_id}/effect",
    response_model=WorkEffectOut,
    summary="The deviation before and after the work of a case",
)
def get_effect(request: Request, user: User, case_id: int) -> WorkEffectOut:
    with database_of(request).session() as session:
        _visible_case(session, user, case_id)
        found = work_effect(session, case_id)
    return WorkEffectOut(
        first_done=found.first_done,
        last_done=found.last_done,
        until=found.until,
        models=[ModelEffectOut(**asdict(m)) for m in found.models],
        active_alerts=list(found.active_alerts),
        watch_h=found.watch_h,
    )


@router.get(
    "/cases/{case_id}/people",
    response_model=list[PersonOut],
    summary="Who the case can be assigned to, or an action given to",
)
def get_case_people(request: Request, user: User, case_id: int) -> list[PersonOut]:
    with database_of(request).session() as session:
        found = _visible_case(session, user, case_id)
        return [
            PersonOut(
                id=p.principal.user_id,
                username=p.principal.username,
                display_name=p.display_name,
                roles=sorted(r.value for r in p.principal.roles),
            )
            for p in assignable_people(session, found.asset_path)
        ]


@router.get(
    "/assets/{asset_id}/people",
    response_model=list[PersonOut],
    summary="Who a new case on this asset can be assigned to",
)
def get_asset_people(request: Request, user: User, asset_id: int) -> list[PersonOut]:
    with database_of(request).session() as session:
        asset = next((a for a in list_subtree(session) if a.id == asset_id), None)
        if asset is None or not can_see(user, asset.path):
            raise not_found("Asset")
        return [
            PersonOut(
                id=p.principal.user_id,
                username=p.principal.username,
                display_name=p.display_name,
                roles=sorted(r.value for r in p.principal.roles),
            )
            for p in assignable_people(session, asset.path)
        ]


@router.get(
    "/cases/{case_id}/attachments/{attachment_id}",
    response_class=FileResponse,
    summary="Download an attachment",
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def get_attachment(request: Request, user: User, case_id: int, attachment_id: int) -> FileResponse:
    root = settings_of(request).artefact_dir
    with database_of(request).session() as session:
        _visible_case(session, user, case_id)
        try:
            view, path = attachment_file(session, case_id, attachment_id, root)
        except CaseError:
            raise not_found("Attachment") from None
    if not path.is_file():
        raise not_found("Attachment file")
    media = view.content_type if view.content_type in INLINE_TYPES else "application/octet-stream"
    return FileResponse(
        path, media_type=media, filename=view.filename, content_disposition_type="attachment"
    )


# ------------------------------------------------------------------ commands


class CaseIn(BaseModel):
    alert_ids: list[int] = Field(min_length=1, description="alerts of one asset")
    title: str | None = Field(default=None, description="default: the asset and the alert")
    priority: Literal["P1", "P2", "P3", "P4"] | None = Field(
        default=None, description="default: the highest of the alerts"
    )
    assignee_id: int | None = None
    due: date | None = None
    mode_id: int | None = Field(
        default=None, description="add this failure mode's recommended tasks as actions"
    )


class FailureIn(BaseModel):
    asset: str = Field(description="the equipment's code")
    failed_at: datetime
    title: str | None = Field(default=None, description="default: the equipment and failure")


class CaseValues(BaseModel):
    title: str | None = None
    priority: Literal["P1", "P2", "P3", "P4"] | None = None
    assignee_id: int | None = Field(default=None, description="null: unassign (Open only)")
    due: date | None = None
    work_order: str | None = Field(default=None, max_length=40)
    lead_days: int | None = Field(
        default=None, ge=0, le=MAX_LEAD_DAYS, description="days for parts and crew"
    )


class CaseSeen(BaseModel):
    """The values on the screen when the person began to change them."""

    priority: str | None = None
    assignee_id: int | None = None
    due: date | None = None
    work_order: str | None = None
    lead_days: int | None = None


class CasePatch(CaseValues):
    seen: CaseSeen | None = Field(
        default=None,
        description="refuse the change (409) if someone else has changed one of these since",
    )


class TransitionIn(BaseModel):
    status: Literal["Investigating", "Action required", "Monitoring", "Cancelled"]
    reason: str | None = Field(default=None, description="required to cancel")


class AlertsIn(BaseModel):
    alert_ids: list[int] = Field(min_length=1)


class ActivityIn(WorkDetailsBody):
    """A comment, or an action with what its work takes."""

    type: Literal["comment", "action"]
    body: str = Field(description="the comment, or the action's description")
    owner_id: int | None = Field(default=None, description="action: who does it")
    due: date | None = Field(default=None, description="action: by when")


class CloseIn(BaseModel):
    outcome: OutcomeName
    confirmed_mode_id: int | None = Field(
        default=None, description="the failure mode found: a true finding needs this or mode_other"
    )
    mode_other: str | None = Field(
        default=None,
        max_length=200,
        description="the failure mode in words when the library does not have it; asks the "
        "model engineers to add it",
    )
    avoided: bool = Field(
        default=False,
        description="a true finding: the work avoided a failure. Needs a completed action and "
        "no functional failure",
    )
    baseline_changed: bool = Field(
        default=False,
        description="a true finding: a part was replaced or the machine realigned; asks the "
        "model engineers to retrain",
    )
    value_estimate: float | None = Field(
        default=None, ge=0, allow_inf_nan=False, description="in the plant's currency, optional"
    )
    value_basis: str | None = Field(
        default=None, max_length=2000, description="how the value was estimated"
    )
    lessons: str | None = Field(default=None, description="lessons learned, optional")
    sensor_ids: list[int] = Field(
        default_factory=list,
        description="a sensor issue: the sensors (tag IDs) whose data-quality rules to tune; "
        "default the sensors of the case's sensor alerts",
    )
    dcs_alarm_at: datetime | None = Field(
        default=None,
        description="a true finding: when the DCS alarm came, if it did, also before the alert",
    )
    functional_failure_at: datetime | None = Field(
        default=None,
        description="a true finding: when the equipment failed, if it did, also before the alert",
    )


def _run(request: Request, command: Any) -> CaseDetailOut:
    try:
        with database_of(request).session() as session:
            return detail_out(session, command(session))
    except CaseError as error:
        raise _problem(error) from None


@router.post("/cases", response_model=CaseDetailOut, status_code=201, summary="Create a case")
def post_case(request: Request, user: User, body: CaseIn) -> CaseDetailOut:
    def opened(s: Session) -> CaseDetail:  # all of it or nothing
        case = create_case(s, user.actor, body.alert_ids, body.title)
        given = {"priority": body.priority, "assignee_id": body.assignee_id, "due": body.due}
        changes: dict[str, Any] = {k: v for k, v in given.items() if v is not None}
        if changes.get("priority") == case.priority:
            del changes["priority"]
        if changes:
            case = update_case(s, user.actor, case.id, **changes)
        if body.mode_id is not None:
            case = add_mode_tasks(s, user.actor, case.id, body.mode_id)
        return case

    return _run(request, opened)


@router.post(
    "/cases/failures",
    response_model=CaseDetailOut,
    status_code=201,
    summary="Report a failure that no alert announced",
)
def post_failure(request: Request, user: User, body: FailureIn) -> CaseDetailOut:
    def reported(s: Session) -> CaseDetail:
        asset = asset_for(s, user, body.asset)
        return report_failure(s, user.actor, asset.code, body.failed_at, body.title)

    return _run(request, reported)


@router.patch(
    "/cases/{case_id}",
    response_model=CaseDetailOut,
    summary="Title, priority, assignee or due date (assigning an Open case starts it)",
)
def patch_case(request: Request, user: User, case_id: int, body: CasePatch) -> CaseDetailOut:
    given = body.model_fields_set
    return _run(
        request,
        lambda s: update_case(
            s,
            user.actor,
            case_id,
            title=body.title if "title" in given else UNSET,
            priority=body.priority if "priority" in given else UNSET,
            assignee_id=body.assignee_id if "assignee_id" in given else UNSET,
            due=body.due if "due" in given else UNSET,
            work_order=body.work_order if "work_order" in given else UNSET,
            lead_days=body.lead_days if "lead_days" in given else UNSET,
            seen=body.seen.model_dump(exclude_unset=True) if body.seen else None,
        ),
    )


@router.post(
    "/cases/{case_id}/transition",
    response_model=CaseDetailOut,
    summary="Change state along the case states (PHI-001 §13.1)",
)
def post_transition(
    request: Request, user: User, case_id: int, body: TransitionIn
) -> CaseDetailOut:
    return _run(
        request,
        lambda s: change_status(s, user.actor, case_id, CaseStatus(body.status), body.reason),
    )


@router.post(
    "/cases/{case_id}/alerts", response_model=CaseDetailOut, summary="Add alerts to the case"
)
def post_case_alerts(request: Request, user: User, case_id: int, body: AlertsIn) -> CaseDetailOut:
    return _run(request, lambda s: link_alerts(s, user.actor, case_id, body.alert_ids))


@router.post(
    "/cases/{case_id}/activities",
    response_model=CaseDetailOut,
    status_code=201,
    summary="Add a comment or an action",
)
def post_activity(request: Request, user: User, case_id: int, body: ActivityIn) -> CaseDetailOut:
    if body.type == "comment":
        return _run(request, lambda s: add_comment(s, user.actor, case_id, body.body))
    return _run(
        request,
        lambda s: add_action(
            s,
            user.actor,
            case_id,
            body.body,
            body.owner_id,
            body.due,
            body.model_dump(include=set(WorkDetailsBody.model_fields)),
        ),
    )


class TasksIn(BaseModel):
    mode_id: int


@router.post(
    "/cases/{case_id}/tasks",
    response_model=CaseDetailOut,
    summary="Copy a failure mode's recommended tasks into the case as actions (FR-ADV-01)",
)
def post_tasks(request: Request, user: User, case_id: int, body: TasksIn) -> CaseDetailOut:
    return _run(request, lambda s: add_mode_tasks(s, user.actor, case_id, body.mode_id))


class ActionPatch(WorkDetailsBody):
    """Who does an action, by when, and what its work takes."""

    owner_id: int | None = Field(default=None, description="who does it; null: nobody yet")
    due: date | None = Field(default=None, description="by when; null: no date")


@router.patch(
    "/cases/{case_id}/actions/{action_id}",
    response_model=CaseDetailOut,
    summary="Plan an action: its owner, its date and what it takes (only the fields sent change)",
)
def patch_action(
    request: Request, user: User, case_id: int, action_id: int, body: ActionPatch
) -> CaseDetailOut:
    given = body.model_fields_set
    return _run(
        request,
        lambda s: update_action(
            s,
            user.actor,
            case_id,
            action_id,
            owner_id=body.owner_id if "owner_id" in given else UNSET,
            due=body.due if "due" in given else UNSET,
            details=body.model_dump(include=given & set(WorkDetailsBody.model_fields)),
        ),
    )


@router.post(
    "/cases/{case_id}/actions/{action_id}/done",
    response_model=CaseDetailOut,
    summary="Mark an action done",
)
def post_action_done(request: Request, user: User, case_id: int, action_id: int) -> CaseDetailOut:
    return _run(request, lambda s: complete_action(s, user.actor, case_id, action_id))


@router.post(
    "/cases/{case_id}/actions/{action_id}/reopen",
    response_model=CaseDetailOut,
    summary="Take back that an action is done",
)
def post_action_reopen(request: Request, user: User, case_id: int, action_id: int) -> CaseDetailOut:
    return _run(request, lambda s: reopen_action(s, user.actor, case_id, action_id))


@router.post(
    "/cases/{case_id}/attachments",
    response_model=CaseDetailOut,
    status_code=201,
    summary="Attach a file (up to 20 MB)",
)
async def post_attachment(
    request: Request,
    user: User,
    case_id: int,
    file: Annotated[UploadFile, File(description="up to 20 MB")],
    comment: Annotated[str, Form()] = "",
) -> CaseDetailOut:
    content = await file.read(MAX_ATTACHMENT_BYTES + 1)
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise ProblemError(413, "too_large", "An attachment may be at most 20 MB")
    root = settings_of(request).artefact_dir
    return await asyncio.to_thread(
        _run,
        request,
        lambda s: add_attachment(
            s,
            user.actor,
            case_id,
            file.filename or "attachment",
            file.content_type or "application/octet-stream",
            content,
            root,
            comment,
        ),
    )


@router.post(
    "/cases/{case_id}/close",
    response_model=CaseDetailOut,
    summary="Close with an outcome (UC-13)",
)
def post_close(request: Request, user: User, case_id: int, body: CloseIn) -> CaseDetailOut:
    return _run(
        request,
        lambda s: close_case(
            s,
            user.actor,
            case_id,
            Outcome(body.outcome),
            body.confirmed_mode_id,
            body.value_estimate,
            body.lessons,
            sensor_ids=body.sensor_ids,
            dcs_alarm_at=body.dcs_alarm_at,
            functional_failure_at=body.functional_failure_at,
            mode_other=body.mode_other,
            avoided=body.avoided,
            baseline_changed=body.baseline_changed,
            value_basis=body.value_basis,
        ),
    )
