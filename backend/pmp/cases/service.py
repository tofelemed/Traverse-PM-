"""Case management (PHI-001 §13, UC-12, UC-13, FR-CAS-01 to -03, UCS §6.9).

A case is created from one or more alerts of one asset, acknowledging them, and starts
Open, with the highest
linked-alert priority and an immutable snapshot of what was known then: per model, the
DI and Health trend of the last 7 days with the DI limits, the sensors at the latest cycle
(contributions, z and data-quality state), the failure-mode match scores and the newest
forecast. It moves through the states of PHI-001 §13.1: assigning an Open case starts the
investigation, defining an action makes it Action required, completing the last action
puts it under Monitoring; from Monitoring it is closed with an outcome, or it is cancelled
with a reason.

Permissions follow ARC §9.2: analysts and model engineers manage and work on cases, a
maintenance engineer only on cases assigned to them. Changes are audited, logged as
activities and announced as `case.changed`.
"""

from __future__ import annotations

import hashlib
import math
import statistics
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePath
from typing import Any

from sqlalchemy import (
    Select,
    SQLColumnExpression,
    Text,
    cast,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer
from sqlalchemy.sql.elements import ColumnElement

from pmp.alerting import (
    AlertError,
    AlertView,
    Judgement,
    RuleKind,
    Severity,
    acknowledge_with_case,
    alert_reached,
    get_alerts,
    get_priority_matrix,
    held_alerts,
    judge_with_case,
    list_alert_rules,
)
from pmp.cases.domain import (
    DEFAULT_PRIORITY,
    MAX_ATTACHMENT_BYTES,
    MAX_TITLE,
    PRIORITIES,
    ActionStatus,
    ActivityType,
    Announcement,
    CaseConflictError,
    CaseError,
    CaseStatus,
    Outcome,
    announcement,
    case_number,
    check_avoided,
    check_closure,
    check_transition,
    clean_text,
    highest_priority,
)
from pmp.cases.models import ActivityRow, AttachmentRow, CaseAlertRow, CaseRow
from pmp.core import (
    Actor,
    Permission,
    Person,
    active_people,
    audit_change,
    authorize,
    notify,
    person_names,
    plant_day,
    time_problem,
)
from pmp.diagnostics import (
    MAX_LEAD_DAYS,
    NO_DETAILS,
    LibraryError,
    ModeView,
    WorkDetails,
    details_from,
    diagnose,
    mode_history,
)
from pmp.modelling import (
    MaintenanceKind,
    MaintenanceSpec,
    ModelError,
    ModelView,
    ReviewAction,
    ReviewSource,
    asset_path,
    get_model_by_id,
    model_asset_code,
    model_assets,
    record_case_work,
    request_review,
    request_sensor_review,
)
from pmp.prognostics import (
    ForecastView,
    TimeLeft,
    UrgencyBands,
    latest_for_alerts,
    latest_for_models,
    time_left,
)
from pmp.registry import (
    AssetView,
    asset_places,
    assets_named,
    find_asset,
    get_asset_by_id,
    get_tags,
)
from pmp.scoring import (
    cycle_outputs,
    latest_cycle,
    outside_envelope_share,
    quarter_hour_means,
    score_trend,
)

SNAPSHOT_DAYS = 7
SNAPSHOT_POINTS = 168  # hourly over 7 days
SNAPSHOT_MODES = 5
EFFECT_BEFORE = timedelta(days=14)  # where the last day of operation before is looked for
WATCH_H = 24  # running hours to watch after the work before a case is closed


class _Unset:
    pass


UNSET: Any = _Unset()


@dataclass(frozen=True)
class ActivityView:
    id: int
    ts: datetime
    type: ActivityType
    author_id: int | None
    body: str
    data: dict[str, Any]
    attachment_id: int | None


@dataclass(frozen=True)
class ActionView:
    id: int  # the action's activity
    description: str
    owner_id: int | None
    due: date | None
    status: ActionStatus
    created_at: datetime
    done_at: datetime | None
    details: WorkDetails = NO_DETAILS


@dataclass(frozen=True)
class AttachmentView:
    id: int
    filename: str
    content_type: str
    size: int
    sha256: str
    created_at: datetime
    created_by: int | None


@dataclass(frozen=True)
class CaseSummary:
    id: int
    number: str
    title: str
    status: CaseStatus
    priority: str
    asset_id: int
    asset_code: str
    asset_path: str
    assignee_id: int | None
    due: date | None
    work_order: str | None
    outcome: Outcome | None
    review_requested: bool
    alert_ids: tuple[int, ...]
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None
    lead_days: int | None  # for parts and crew

    def overdue(self, today: date) -> bool:
        return self.status.is_open and self.due is not None and self.due < today


@dataclass(frozen=True)
class Deadline:
    """When the work of a case must start, to be done before a limit is reached."""

    forecast: ForecastView  # the soonest limit ahead of the case's alerts
    left: TimeLeft  # until then, as of now
    limit_at: datetime  # the earliest end of its range
    act_by: date  # that, less the days for parts and crew


@dataclass(frozen=True)
class PlannedAction:
    """An action with the case it belongs to."""

    action: ActionView
    case: CaseSummary

    @property
    def due(self) -> date | None:
        """Its own date, or else the date the case is due."""
        return self.action.due or self.case.due


@dataclass(frozen=True)
class CaseDetail(CaseSummary):
    priority_set: bool = False
    confirmed_mode_id: int | None = None
    mode_other: str | None = None
    avoided: bool = False
    baseline_changed: bool = False
    value_estimate: float | None = None
    value_basis: str | None = None
    lessons: str | None = None
    dcs_alarm_at: datetime | None = None
    functional_failure_at: datetime | None = None
    cancel_reason: str | None = None
    created_by: int | None = None
    snapshot: dict[str, Any] = field(default_factory=dict)
    activities: tuple[ActivityView, ...] = ()
    actions: tuple[ActionView, ...] = ()
    attachments: tuple[AttachmentView, ...] = ()


@dataclass(frozen=True)
class CaseQuery:
    statuses: tuple[CaseStatus, ...] = ()
    open_only: bool = False
    priorities: tuple[str, ...] = ()
    assignee_id: int | None = None
    overdue_on: date | None = None  # only cases overdue on this day
    closed_since: datetime | None = None  # only cases closed from then on
    outcome: Outcome | None = None
    assets: Collection[int] | Select[int] | None = None  # None: every asset
    text: str | None = None  # in the title, the number or the code of the equipment


# ------------------------------------------------------------------ helpers


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def _load(
    session: Session,
    case_id: int,
    actor: Actor,
    permission: Permission,
    *,
    owns: Callable[[CaseRow], bool] | None = None,
) -> CaseRow:
    """The case, after checking the actor may do `permission` on it (authorised first, so
    a refused user learns nothing: decision 6.7). A user whose role works only on assigned
    cases may also act where `owns` says the work is theirs."""
    row = session.get(CaseRow, case_id, with_for_update=True)
    if row is None:
        authorize(actor, permission, None, what="cases")
        raise CaseError(f"Case {case_number(case_id)} does not exist")
    assigned = actor.user_id is not None and (
        row.assignee_id == actor.user_id or (owns is not None and owns(row))
    )
    authorize(
        actor,
        permission,
        get_asset_by_id(session, row.asset_id).path,
        what=f"case {case_number(row.id)}",
        assigned=assigned,
    )
    return row


def _require_open(row: CaseRow) -> None:
    if not CaseStatus(row.status).is_open:
        raise CaseConflictError(f"Case {case_number(row.id)} is {row.status.lower()}")


def _alert_ids(session: Session, case_ids: Iterable[int]) -> dict[int, tuple[int, ...]]:
    ids = sorted(set(case_ids))
    out: dict[int, list[int]] = {i: [] for i in ids}
    if ids:
        for case_id, alert_id in session.execute(
            select(CaseAlertRow.case_id, CaseAlertRow.alert_id)
            .where(CaseAlertRow.case_id.in_(ids))
            .order_by(CaseAlertRow.alert_id)
        ).all():
            out[case_id].append(alert_id)
    return {k: tuple(v) for k, v in out.items()}


def _activity(
    session: Session,
    row: CaseRow,
    actor: Actor,
    kind: ActivityType,
    now: datetime,
    body: str = "",
    data: dict[str, Any] | None = None,
    attachment_id: int | None = None,
) -> ActivityRow:
    activity = ActivityRow(
        case_id=row.id,
        ts=now,
        type=kind.value,
        author_id=actor.user_id,
        body=body,
        data=data or {},
        attachment_id=attachment_id,
    )
    session.add(activity)
    row.updated_at = now
    return activity


def _notify(session: Session, row: CaseRow) -> None:
    notify(
        session,
        {
            "type": "case.changed",
            "case_id": row.id,
            "number": case_number(row.id),
            "status": row.status,
            "priority": row.priority,
            "assignee_id": row.assignee_id,
            # who may see it: a case without an alert has no model that would say so
            "asset_path": asset_places(session, [row.asset_id])[row.asset_id].path,
        },
    )


def _set_status(
    session: Session,
    row: CaseRow,
    actor: Actor,
    target: CaseStatus,
    now: datetime,
    *,
    reason: str | None = None,
    automatic: bool = False,
) -> None:
    previous = row.status
    row.status = target.value
    if not target.is_open:
        row.closed_at = now
        session.execute(
            update(CaseAlertRow).where(CaseAlertRow.case_id == row.id).values(open=False)
        )
    data: dict[str, Any] = {"from": previous, "to": target.value}
    if reason:
        data["reason"] = reason
    if automatic:
        data["automatic"] = True
    _activity(session, row, actor, ActivityType.STATE_CHANGE, now, reason or "", data)
    audit_change(
        session,
        actor,
        entity="case",
        entity_id=row.id,
        action="transition",
        before={"status": previous},
        after={"status": target.value, **({"reason": reason} if reason else {})},
    )


def _actions(activities: Iterable[ActivityRow]) -> list[ActionView]:
    out = []
    for a in activities:
        if a.type != ActivityType.ACTION.value:
            continue
        d = a.data
        out.append(
            ActionView(
                id=a.id,
                description=str(d.get("description", "")),
                owner_id=d.get("owner_id"),
                due=date.fromisoformat(d["due"]) if d.get("due") else None,
                status=ActionStatus(d.get("status", ActionStatus.OPEN.value)),
                created_at=a.ts,
                done_at=datetime.fromisoformat(d["done_at"]) if d.get("done_at") else None,
                details=details_from(d),
            )
        )
    return out


def _activity_rows(session: Session, case_id: int) -> list[ActivityRow]:
    return list(
        session.scalars(
            select(ActivityRow).where(ActivityRow.case_id == case_id).order_by(ActivityRow.id)
        ).all()
    )


def _open_actions(session: Session, case_id: int) -> int:
    return sum(
        1 for a in _actions(_activity_rows(session, case_id)) if a.status is ActionStatus.OPEN
    )


def _asset_of_alerts(session: Session, alerts: list[AlertView]) -> AssetView:
    codes = {model_asset_code(session, model_id) for model_id in {a.model_id for a in alerts}}
    if len(codes) != 1:
        raise CaseError(
            "A case covers the alerts of one asset; create one case per asset "
            f"(these are on {', '.join(sorted(codes))})"
        )
    asset = find_asset(session, codes.pop())
    if asset is None:
        raise CaseError("The alerts' asset no longer exists")
    return asset


def _alert_label(alert: AlertView, tags: dict[int, str]) -> str:
    what = "DI" if alert.kind is RuleKind.DI else tags.get(alert.tag_id or 0, "sensor")
    return f"{what} {alert.severity.value.lower()}"


def _check_unlinked(session: Session, alert_ids: Iterable[int], case_id: int | None) -> None:
    rows = session.execute(
        select(CaseAlertRow.alert_id, CaseAlertRow.case_id).where(
            CaseAlertRow.alert_id.in_(list(alert_ids)), CaseAlertRow.open.is_(True)
        )
    ).all()
    taken = [(a, c) for a, c in rows if c != case_id]
    if taken:
        alert_id, other = taken[0]
        raise CaseConflictError(
            f"Alert A-{alert_id} is already in open case {case_number(other)} "
            "(an alert belongs to one open case)"
        )


def _person(session: Session, user_id: int, asset_path: str, what: str) -> Person:
    people = assignable_people(session, asset_path)
    found = next((p for p in people if p.principal.user_id == user_id), None)
    if found is None:
        raise CaseError(f"User {user_id} cannot be the {what}: they cannot work on this case")
    return found


# ------------------------------------------------------------------ snapshot


def _outside_envelope(
    session: Session, version_id: int, start: datetime, end: datetime
) -> float | None:
    """The share of the alert's cycles scored outside the model's training envelope; None
    for a detector without one. A high share points to an operating state the model never
    learnt rather than a fault (PHI-001 §15)."""
    share = outside_envelope_share(session, version_id, min(start, end), end)
    return None if share is None else round(share, 3)


def take_snapshot(session: Session, alerts: list[AlertView], now: datetime) -> dict[str, Any]:
    """What was known when the case was created (FR-CAS-01), as plain JSON: it is stored
    once and never changed, so later data cannot alter it."""
    tags = {t.id: t for t in get_tags(session, {a.tag_id for a in alerts if a.tag_id})}
    forecasts = latest_for_alerts(session, [a.id for a in alerts])
    others = latest_for_models(session, {a.model_id for a in alerts})
    models: list[dict[str, Any]] = []
    for model_id in dict.fromkeys(a.model_id for a in alerts):
        try:
            model = get_model_by_id(session, model_id)
        except ModelError:
            continue
        version_id = max(a.version_id for a in alerts if a.model_id == model_id)
        version = next((v for v in model.versions if v.id == version_id), model.latest)
        cycle = latest_cycle(session, version_id, now, with_evidence=True)
        entry: dict[str, Any] = {
            "model_id": model.id,
            "model": model.name,
            "asset_code": model.asset_code,
            "version": version.version,
            "at": cycle.isoformat() if cycle else None,
            "outside_envelope": (
                _outside_envelope(
                    session,
                    version_id,
                    min(a.raised_at for a in alerts if a.model_id == model_id),
                    cycle,
                )
                if cycle
                else None
            ),
        }
        di_rule = next(
            (r.spec for r in list_alert_rules(session, model_id) if r.spec.kind is RuleKind.DI),
            None,
        )
        entry["limits"] = {"warning": di_rule.warning, "alert": di_rule.alert} if di_rule else None
        if cycle is not None:
            trend = score_trend(
                session,
                model_id,
                cycle - timedelta(days=SNAPSHOT_DAYS),
                cycle + timedelta(seconds=1),
                SNAPSHOT_POINTS,
                version_id=version_id,
            )
            entry["trend"] = {
                "ts": [t.isoformat() for t in trend.ts],
                "di": trend.max.get("di", []),
                "health": trend.min.get("health", []),
            }
            names = {s.tag_id: s.source_name for s in version.sensors}
            outputs = sorted(
                cycle_outputs(session, version_id, cycle),
                key=lambda o: -(o.contribution or 0),
            )
            entry["sensors"] = [
                {
                    "tag_id": o.tag_id,
                    "source_name": names.get(o.tag_id),
                    "actual": o.actual,
                    "predicted": o.predicted,
                    "z": o.z,
                    "contribution": o.contribution,
                    "dq_status": o.dq_status,
                    "dq_rule": o.dq_rule,
                    "used": o.used,
                }
                for o in outputs
            ]
            found = diagnose(session, model_id, cycle)
            entry["diagnosis"] = [
                {
                    "mode_id": d.mode.id,
                    "code": d.mode.spec.code,
                    "name": d.mode.spec.name,
                    "version": d.mode.version,
                    "score": None if d.match.score is None else round(d.match.score, 1),
                    "insufficient_evidence": d.match.insufficient,
                    "supported": d.match.supported,
                }
                for d in found.modes[:SNAPSHOT_MODES]
            ]
        model_alerts = [a.id for a in alerts if a.model_id == model_id]
        forecast = next((forecasts[i] for i in model_alerts if i in forecasts), None)
        forecast = forecast or others.get(model_id)
        entry["forecast"] = (
            {
                "id": forecast.id,
                "target": forecast.target.value,
                "tag": forecast.source_name,
                "threshold": forecast.threshold,
                "urgency": time_left(forecast, now).urgency.value,
                "median_h": forecast.median_h,
                "lower_h": forecast.lower_h,
                "upper_h": forecast.upper_h,
                "valid": forecast.valid,
                "at": forecast.at.isoformat(),
            }
            if forecast
            else None
        )
        models.append(entry)
    return {
        "taken_at": now.isoformat(),
        "alerts": [
            {
                "id": a.id,
                "model_id": a.model_id,
                "kind": a.kind.value,
                "tag": tags[a.tag_id].source_name if a.tag_id in tags else None,
                "state": a.state.value,
                "severity": a.severity.value,
                "limit": a.limit_text,
                "priority": a.priority,
                "raised_at": a.raised_at.isoformat(),
            }
            for a in alerts
        ],
        "models": models,
    }


# ------------------------------------------------------------------ commands


def create_case(
    session: Session,
    actor: Actor,
    alert_ids: Iterable[int],
    title: str | None = None,
    now: datetime | None = None,
) -> CaseDetail:
    """UC-12 step 1: a case from one or more alerts of one asset, with its snapshot."""
    now = _now(now)
    ids = sorted(set(alert_ids))
    if not ids:
        authorize(actor, Permission.MANAGE_CASES, None, what="cases")
        raise CaseError("Choose at least one alert")
    try:
        alerts = get_alerts(session, ids)
    except AlertError as error:
        authorize(actor, Permission.MANAGE_CASES, None, what="cases")
        raise CaseError(str(error).replace("not found", "does not exist")) from None
    # Each asset before the message that names them: alert numbers are easy to guess.
    for code in {model_asset_code(session, m) for m in {a.model_id for a in alerts}}:
        authorize(actor, Permission.MANAGE_CASES, asset_path(session, code), what="cases")
    asset = _asset_of_alerts(session, alerts)
    _check_unlinked(session, ids, None)
    tags = {t.id: t.source_name for t in get_tags(session, {a.tag_id for a in alerts if a.tag_id})}
    worst = min(alerts, key=lambda a: (a.priority or "P9", a.raised_at))
    text = clean_text(title, "title", MAX_TITLE, required=False) or (
        f"{asset.code} {_alert_label(worst, tags)}"
    )
    row = CaseRow(
        title=text,
        status=CaseStatus.OPEN.value,
        priority=highest_priority(a.priority for a in alerts),
        priority_set=False,
        asset_id=asset.id,
        snapshot=take_snapshot(session, alerts, now),
        created_by=actor.user_id,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    for alert in alerts:
        session.add(CaseAlertRow(case_id=row.id, alert_id=alert.id, linked_by=actor.user_id))
    try:
        session.flush()
    except IntegrityError:  # another case took one of the alerts meanwhile
        raise CaseConflictError("An alert is already in another open case") from None
    acknowledge_with_case(session, actor, ids, now, case_number(row.id))
    listed = ", ".join(f"alert A-{a.id} ({a.priority or 'out of service'})" for a in alerts)
    _activity(
        session,
        row,
        actor,
        ActivityType.CREATED,
        now,
        f"Case created from {listed}. Snapshot attached.",
        {"alert_ids": ids},
    )
    audit_change(
        session,
        actor,
        entity="case",
        entity_id=row.id,
        action="create",
        after={"title": text, "priority": row.priority, "alert_ids": ids, "asset": asset.code},
    )
    _notify(session, row)
    return get_case(session, row.id)


def report_failure(
    session: Session,
    actor: Actor,
    asset_code: str,
    failed_at: datetime,
    title: str | None = None,
    now: datetime | None = None,
) -> CaseDetail:
    """A case for a failure that no alert announced. Without it the performance figures
    would know only the failures the platform saw coming."""
    now = _now(now)
    asset = find_asset(session, asset_code)
    authorize(actor, Permission.MANAGE_CASES, asset.path if asset else None, what="cases")
    if asset is None:
        raise CaseError(f"Equipment {asset_code} does not exist")
    _check_time(failed_at, "functional failure", now)
    text = clean_text(title, "title", MAX_TITLE, required=False) or f"{asset.code} failure"
    criticality = asset.criticality.value if asset.criticality else "C"
    row = CaseRow(
        title=text,
        status=CaseStatus.OPEN.value,
        priority=get_priority_matrix(session).get((criticality, Severity.ALERT), DEFAULT_PRIORITY),
        priority_set=False,
        asset_id=asset.id,
        functional_failure_at=failed_at,
        snapshot={"taken_at": now.isoformat(), "alerts": [], "models": []},
        created_by=actor.user_id,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    _activity(
        session,
        row,
        actor,
        ActivityType.CREATED,
        now,
        "Failure reported. No alert announced it.",
        {"alert_ids": [], "functional_failure_at": failed_at.isoformat()},
    )
    audit_change(
        session,
        actor,
        entity="case",
        entity_id=row.id,
        action="create",
        after={
            "title": text,
            "priority": row.priority,
            "alert_ids": [],
            "asset": asset.code,
            "functional_failure_at": failed_at.isoformat(),
        },
    )
    _notify(session, row)
    return get_case(session, row.id)


def link_alerts(
    session: Session,
    actor: Actor,
    case_id: int,
    alert_ids: Iterable[int],
    now: datetime | None = None,
) -> CaseDetail:
    """UC-12 1a: add alerts to an open case instead of creating a new one."""
    now = _now(now)
    row = _load(session, case_id, actor, Permission.MANAGE_CASES)
    _require_open(row)
    linked = set(_alert_ids(session, [row.id])[row.id])
    ids = sorted(set(alert_ids) - linked)
    if not ids:
        return get_case(session, row.id)
    try:
        alerts = get_alerts(session, ids)
    except AlertError as error:
        raise CaseError(str(error).replace("not found", "does not exist")) from None
    if _asset_of_alerts(session, alerts).id != row.asset_id:
        raise CaseError("A case covers the alerts of one asset")
    _check_unlinked(session, ids, row.id)
    for alert in alerts:
        session.add(CaseAlertRow(case_id=row.id, alert_id=alert.id, linked_by=actor.user_id))
    try:
        session.flush()
    except IntegrityError:
        raise CaseConflictError("An alert is already in another open case") from None
    acknowledge_with_case(session, actor, ids, now, case_number(row.id))
    before = row.priority
    if not row.priority_set:
        everything = get_alerts(session, sorted(linked | set(ids)))
        row.priority = highest_priority(a.priority for a in everything)
    _activity(
        session,
        row,
        actor,
        ActivityType.LINK,
        now,
        "Linked " + ", ".join(f"alert A-{i}" for i in ids),
        {"alert_ids": ids, "priority": {"from": before, "to": row.priority}},
    )
    audit_change(
        session,
        actor,
        entity="case",
        entity_id=row.id,
        action="link",
        before={"priority": before},
        after={"alert_ids": ids, "priority": row.priority},
    )
    _notify(session, row)
    return get_case(session, row.id)


FIELDS = {
    "title": "Title",
    "priority": "Priority",
    "assignee_id": "Assignee",
    "due": "Due date",
    "work_order": "Work order",
    "lead_days": "Days for parts and crew",
}


def _shown(value: object) -> str:
    if isinstance(value, date):
        return f"{value.day} {value:%b %Y}"
    return "removed" if value is None else str(value)


def _refuse_changed_since(session: Session, row: CaseRow, seen: Mapping[str, Any]) -> None:
    for name, value in seen.items():
        current = getattr(row, name)
        if current == value:
            continue
        if name == "assignee_id":
            current = person_names(session, [current]).get(current) if current is not None else None
        raise CaseConflictError(
            f"{FIELDS[name]} was changed meanwhile, to: {_shown(current)}. "
            "Save again to replace it."
        )


def update_case(
    session: Session,
    actor: Actor,
    case_id: int,
    *,
    title: str | None = UNSET,
    priority: str | None = UNSET,
    assignee_id: int | None = UNSET,
    due: date | None = UNSET,
    work_order: str | None = UNSET,
    lead_days: int | None = UNSET,
    seen: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> CaseDetail:
    """UC-12 step 2: title, priority (editable, UCS §6.9), assignee, due date, the work order
    reference and the days for parts and crew. Assigning an Open case starts its investigation
    (PHI-001 §13.1).

    `seen` has the values the person saw when they began; a field that someone else has
    changed since is not replaced without notice."""
    now = _now(now)
    row = _load(session, case_id, actor, Permission.MANAGE_CASES)
    _require_open(row)
    _refuse_changed_since(session, row, seen or {})
    path = get_asset_by_id(session, row.asset_id).path
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    if title is not UNSET:
        text = clean_text(title, "title", MAX_TITLE)
        if text != row.title:
            before["title"], after["title"] = row.title, text
            row.title = text
    if priority is not UNSET:
        if priority not in PRIORITIES:
            raise CaseError(f"Priority is one of {', '.join(PRIORITIES)}")
        if priority != row.priority:
            before["priority"], after["priority"] = row.priority, priority
            row.priority = priority
        row.priority_set = True
    if due is not UNSET and due != row.due:
        before["due"] = row.due.isoformat() if row.due else None
        after["due"] = due.isoformat() if due else None
        row.due = due
    if work_order is not UNSET:
        reference = (work_order or "").strip()[:40] or None
        if reference != row.work_order:
            before["work_order"], after["work_order"] = row.work_order, reference
            row.work_order = reference
    if lead_days is not UNSET and lead_days != row.lead_days:
        if lead_days is not None and not 0 <= lead_days <= MAX_LEAD_DAYS:
            raise CaseError(f"Parts and crew take from 0 to {MAX_LEAD_DAYS} days")
        before["lead_days"], after["lead_days"] = row.lead_days, lead_days
        row.lead_days = lead_days
    if after:
        _activity(
            session,
            row,
            actor,
            ActivityType.UPDATE,
            now,
            "; ".join(f"{FIELDS[k]} {_shown(getattr(row, k))}" for k in after),
            {"before": before, "after": after},
        )
    if assignee_id is not UNSET and assignee_id != row.assignee_id:
        if assignee_id is None:
            if row.status != CaseStatus.OPEN.value:
                raise CaseError("A case under investigation keeps an assignee; reassign it")
            name = "nobody"
        else:
            name = _person(session, assignee_id, path, "assignee").display_name
        before["assignee_id"], after["assignee_id"] = row.assignee_id, assignee_id
        _activity(
            session,
            row,
            actor,
            ActivityType.ASSIGNMENT,
            now,
            f"Assigned to {name}",
            {"from": row.assignee_id, "to": assignee_id},
        )
        row.assignee_id = assignee_id
        if assignee_id is not None and row.status == CaseStatus.OPEN.value:
            _set_status(session, row, actor, CaseStatus.INVESTIGATING, now, automatic=True)
    if after:
        audit_change(
            session, actor, entity="case", entity_id=row.id, action="update",
            before=before, after=after,
        )  # fmt: skip
        _notify(session, row)
    return get_case(session, row.id)


def change_status(
    session: Session,
    actor: Actor,
    case_id: int,
    target: CaseStatus,
    reason: str | None = None,
    now: datetime | None = None,
) -> CaseDetail:
    """A state change along PHI-001 §13.1 (closing has its own command)."""
    now = _now(now)
    row = _load(session, case_id, actor, Permission.MANAGE_CASES)
    reason_text = clean_text(reason, "reason", required=False) or None
    check_transition(
        CaseStatus(row.status),
        target,
        assigned=row.assignee_id is not None,
        open_actions=_open_actions(session, row.id),
        reason=reason_text,
    )
    if target is CaseStatus.CANCELLED:
        row.cancel_reason = reason_text
    _set_status(session, row, actor, target, now, reason=reason_text)
    _notify(session, row)
    return get_case(session, row.id)


def add_comment(
    session: Session, actor: Actor, case_id: int, body: str, now: datetime | None = None
) -> CaseDetail:
    now = _now(now)
    row = _load(session, case_id, actor, Permission.OBSERVE)
    _require_open(row)
    _activity(session, row, actor, ActivityType.COMMENT, now, clean_text(body, "comment"))
    _notify(session, row)
    return get_case(session, row.id)


def _work_details(data: Mapping[str, Any]) -> WorkDetails:
    try:
        return details_from(data)
    except LibraryError as error:
        raise CaseError(str(error)) from None


def add_action(
    session: Session,
    actor: Actor,
    case_id: int,
    description: str,
    owner_id: int | None = None,
    due: date | None = None,
    details: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> CaseDetail:
    """UC-12 step 4: an action (description, owner, due date, what the work
    takes). Defining one under investigation or monitoring makes the case Action required."""
    now = _now(now)
    row = _load(session, case_id, actor, Permission.WORK_ON_CASES)
    _require_open(row)
    text = clean_text(description, "action", 2000)
    if owner_id is not None:
        _person(session, owner_id, get_asset_by_id(session, row.asset_id).path, "action owner")
    _activity(
        session,
        row,
        actor,
        ActivityType.ACTION,
        now,
        f"Action: {text}",
        {
            "description": text,
            "owner_id": owner_id,
            "due": due.isoformat() if due else None,
            "status": ActionStatus.OPEN.value,
            **_work_details(details or {}).filled(),
        },
    )
    if row.status in (CaseStatus.INVESTIGATING.value, CaseStatus.MONITORING.value):
        _set_status(session, row, actor, CaseStatus.ACTION_REQUIRED, now, automatic=True)
    _notify(session, row)
    return get_case(session, row.id)


def add_mode_tasks(
    session: Session,
    actor: Actor,
    case_id: int,
    mode_id: int,
    now: datetime | None = None,
) -> CaseDetail:
    """FR-ADV-01, UC-09 step 6 (plan 9.4): copy a failure mode's recommended tasks into
    the case as actions with their details, leaving out any the case already has. The days
    its repair takes to prepare become the case's, the longest of several modes, unless
    somebody gave the case its own."""
    row = _load(session, case_id, actor, Permission.WORK_ON_CASES)  # authorise first
    _require_open(row)
    try:
        versions = mode_history(session, mode_id)
    except LibraryError:
        raise CaseError(f"Failure mode {mode_id} does not exist") from None
    if not versions:
        raise CaseError(f"Failure mode {mode_id} does not exist")
    _check_mode_type(session, row, versions[0])
    days = versions[0].lead_days
    if days is not None and (
        row.lead_days is None or (days > row.lead_days and not _own_lead_days(session, row))
    ):
        row.lead_days = days
    have = {a.description for a in get_case(session, case_id).actions}
    detail = get_case(session, case_id)
    for task in versions[0].spec.tasks:
        if task.description not in have:
            detail = add_action(
                session, actor, case_id, task.description, details=task.details.filled(), now=now
            )
            have.add(task.description)
    return detail


def _own_lead_days(session: Session, row: CaseRow) -> bool:
    """Whether somebody set the days of the case, and not a failure mode."""
    return any(
        a.type == ActivityType.UPDATE.value and "lead_days" in a.data.get("after", {})
        for a in _activity_rows(session, row.id)
    )


def _check_mode_type(session: Session, row: CaseRow, mode: ModeView) -> None:
    asset = get_asset_by_id(session, row.asset_id)
    if asset.asset_type_code and mode.asset_type != asset.asset_type_code:
        raise CaseError(f"{mode.spec.name} is no failure mode of the type of {asset.code}")


def _own_action(
    session: Session, actor: Actor, case_id: int, action_id: int
) -> tuple[CaseRow, ActivityRow]:
    """An action of an open case, for those who work on the case and for its owner."""

    def owns(case: CaseRow) -> bool:
        found = session.get(ActivityRow, action_id)
        return (
            found is not None
            and found.case_id == case.id
            and found.type == ActivityType.ACTION.value
            and found.data.get("owner_id") == actor.user_id
        )

    row = _load(session, case_id, actor, Permission.WORK_ON_CASES, owns=owns)
    _require_open(row)
    action = session.get(ActivityRow, action_id)
    if action is None or action.case_id != row.id or action.type != ActivityType.ACTION.value:
        raise CaseError(f"Action {action_id} does not exist")
    return row, action


def complete_action(
    session: Session,
    actor: Actor,
    case_id: int,
    action_id: int,
    now: datetime | None = None,
) -> CaseDetail:
    """Mark an action done; when the last one is done the case goes to Monitoring. The
    action's owner may mark it done even when the case is assigned to someone else."""
    now = _now(now)
    row, action = _own_action(session, actor, case_id, action_id)
    if action.data.get("status") == ActionStatus.DONE.value:
        raise CaseConflictError("The action is already done")
    action.data = {
        **action.data,
        "status": ActionStatus.DONE.value,
        "done_at": now.isoformat(),
        "done_by": actor.user_id,
    }
    _activity(
        session,
        row,
        actor,
        ActivityType.UPDATE,
        now,
        f"Action done: {action.data.get('description', '')}",
        {"action_id": action.id, "status": ActionStatus.DONE.value},
    )
    session.flush()
    if row.status == CaseStatus.ACTION_REQUIRED.value and not _open_actions(session, row.id):
        _set_status(session, row, actor, CaseStatus.MONITORING, now, automatic=True)
    _notify(session, row)
    return get_case(session, row.id)


def reopen_action(
    session: Session,
    actor: Actor,
    case_id: int,
    action_id: int,
    now: datetime | None = None,
) -> CaseDetail:
    """Take back that an action is done. A case in Monitoring needs action again."""
    now = _now(now)
    row, action = _own_action(session, actor, case_id, action_id)
    if action.data.get("status") != ActionStatus.DONE.value:
        raise CaseConflictError("The action is not done")
    kept = {k: v for k, v in action.data.items() if k not in ("done_at", "done_by")}
    action.data = {**kept, "status": ActionStatus.OPEN.value}
    _activity(
        session,
        row,
        actor,
        ActivityType.UPDATE,
        now,
        f"Action reopened: {action.data.get('description', '')}",
        {"action_id": action.id, "status": ActionStatus.OPEN.value},
    )
    if row.status == CaseStatus.MONITORING.value:
        _set_status(session, row, actor, CaseStatus.ACTION_REQUIRED, now, automatic=True)
    session.flush()
    _notify(session, row)
    return get_case(session, row.id)


def update_action(
    session: Session,
    actor: Actor,
    case_id: int,
    action_id: int,
    *,
    owner_id: int | None = UNSET,
    due: date | None = UNSET,
    details: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> CaseDetail:
    """Plan an open action: its owner, its due date and, of `details`, those given (by,
    needs, parts, hours). The case's log keeps the change."""
    now = _now(now)
    row = _load(session, case_id, actor, Permission.WORK_ON_CASES)
    _require_open(row)
    action = session.get(ActivityRow, action_id)
    if action is None or action.case_id != row.id or action.type != ActivityType.ACTION.value:
        raise CaseError(f"Action {action_id} does not exist")
    if action.data.get("status") == ActionStatus.DONE.value:
        raise CaseConflictError("The action is already done")
    changes: dict[str, Any] = {}
    said = []
    if owner_id is not UNSET and owner_id != action.data.get("owner_id"):
        name = "nobody"
        if owner_id is not None:
            path = get_asset_by_id(session, row.asset_id).path
            name = _person(session, owner_id, path, "action owner").display_name
        changes["owner_id"] = owner_id
        said.append(f"owner {name}")
    if due is not UNSET:
        day = due.isoformat() if due else None
        if day != action.data.get("due"):
            changes["due"] = day
            said.append(f"due {day or 'without a date'}")
    after = _work_details({**action.data, **(details or {})}).filled()
    for key in ("by", "needs", "parts", "hours"):
        value = after.get(key)
        if value != action.data.get(key):
            changes[key] = value
            shown = f"{value:g}" if isinstance(value, float) else value
            said.append(f"{key} {'not known' if value is None else shown}")
    if not changes:
        return get_case(session, row.id)
    action.data = {**action.data, **changes}
    _activity(
        session,
        row,
        actor,
        ActivityType.UPDATE,
        now,
        f"Action planned: {action.data.get('description', '')} ({', '.join(said)})",
        {"action_id": action.id, **changes},
    )
    _notify(session, row)
    return get_case(session, row.id)


def safe_filename(name: str) -> str:
    """The file's own name (no folders), printable, at most 200 characters."""
    base = PurePath(name.replace("\\", "/")).name
    cleaned = "".join(c for c in base if c.isprintable() and c not in '"<>|:*?').strip()
    return ((cleaned.strip(".") and cleaned) or "attachment")[:200]


def add_attachment(
    session: Session,
    actor: Actor,
    case_id: int,
    filename: str,
    content_type: str,
    content: bytes,
    root: Path,
    comment: str = "",
    now: datetime | None = None,
) -> CaseDetail:
    """An attachment (up to 20 MB, UCS §6.9), kept under the artefact directory."""
    now = _now(now)
    row = _load(session, case_id, actor, Permission.WORK_ON_CASES)
    _require_open(row)
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise CaseError("An attachment may be at most 20 MB")
    if not content:
        raise CaseError("The file is empty")
    name = safe_filename(filename)
    note = clean_text(comment, "comment", required=False)
    attachment = AttachmentRow(
        case_id=row.id,
        filename=name,
        content_type=(content_type or "application/octet-stream")[:200],
        size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        path="",
        created_by=actor.user_id,
        created_at=now,
    )
    session.add(attachment)
    session.flush()
    relative = f"cases/{row.id}/{attachment.id}"
    attachment.path = relative
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    _activity(
        session,
        row,
        actor,
        ActivityType.ATTACHMENT,
        now,
        note or f"Attached {name}",
        {"filename": name, "size": len(content)},
        attachment.id,
    )
    _notify(session, row)
    return get_case(session, row.id)


def attachment_file(
    session: Session, case_id: int, attachment_id: int, root: Path
) -> tuple[AttachmentView, Path]:
    found = session.get(AttachmentRow, attachment_id)
    if found is None or found.case_id != case_id:
        raise CaseError(f"Attachment {attachment_id} does not exist")
    return _attachment(found), root / found.path


# What each outcome means for the alerts of the case.
_JUDGED = {
    Outcome.TRUE_FINDING: Judgement.REAL,
    Outcome.FALSE_ALERT: Judgement.FALSE,
    Outcome.SENSOR_ISSUE: Judgement.SENSOR_ISSUE,
    Outcome.KNOWN_CONDITION: Judgement.KNOWN_CONDITION,
}

# PHI-001 §13.2: what each outcome asks of the model engineers.
_LESSON = {
    Outcome.FALSE_ALERT: (
        ReviewAction.LIMITS,
        "was closed as a false alert. Review the alert limits and the training coverage.",
    ),
    Outcome.KNOWN_CONDITION: (
        ReviewAction.RETRAIN,
        "was closed as a known condition. Add the condition to the training data or the "
        "operating-mode filter, and retrain.",
    ),
}


def _request_reviews(
    session: Session,
    actor: Actor,
    row: CaseRow,
    outcome: Outcome,
    sensor_ids: tuple[int, ...],
    now: datetime,
) -> str | None:
    """The review requests an outcome opens; returns the activity line, None for none."""
    label = f"Case {case_number(row.id)} ({row.title})"
    if outcome is Outcome.SENSOR_ISSUE:
        for tag_id in sensor_ids:
            request_sensor_review(
                session,
                actor,
                tag_id,
                f"{label} was closed as a sensor issue. Tune the sensor's data-quality "
                "rules; raise an instrument work order if needed.",
                now=now,
                case_id=row.id,
            )
        return "Model engineer asked to tune the data-quality rules of the sensor."
    if outcome is Outcome.TRUE_FINDING:
        asked = _finding_lessons(session, row)
    else:
        asked = [(*_LESSON[outcome], _ASKED[outcome])]
    models = _case_models(session, row)
    if not models or not asked:
        return None
    for action, text, _ in asked:
        for model_id in models:
            request_review(
                session,
                actor,
                model_id,
                f"{label} {text}",
                now=now,
                action=action,
                source=ReviewSource.CASE,
                case_id=row.id,
                permission=None,
            )
    return f"Model engineer asked to {' and to '.join(said for _, _, said in asked)}."


_ASKED = {
    Outcome.FALSE_ALERT: "review the alert limits",
    Outcome.KNOWN_CONDITION: "add the condition to training and retrain",
}


def _finding_lessons(session: Session, row: CaseRow) -> list[tuple[ReviewAction, str, str]]:
    """What a true finding teaches, if anything: request, its text and the activity line."""
    asked = []
    failure = announcement(_announced_at(session, [row]).get(row.id), row.functional_failure_at)
    if failure in (Announcement.LATE, Announcement.MISSED):
        found = (
            "a failure that no alert announced"
            if failure is Announcement.MISSED
            else ("a failure that came before the alert")
        )
        asked.append(
            (
                ReviewAction.LIMITS,
                f"found {found}. Review the sensors, the alert limits and the failure modes.",
                "review why the failure was not announced",
            )
        )
    if row.baseline_changed:
        asked.append(
            (
                ReviewAction.RETRAIN,
                "changed what is normal: a part was replaced or the machine realigned. Retrain "
                "on operation after the work.",
                "retrain on operation after the work",
            )
        )
    if row.mode_other:
        asked.append(
            (
                ReviewAction.LIBRARY,
                f"found a failure mode the library does not have: {row.mode_other}",
                "add the failure mode to the library",
            )
        )
    return asked


def _record_work(session: Session, actor: Actor, row: CaseRow, now: datetime) -> None:
    """The fault and its repair as maintenance of the equipment, so that no model learns
    the time of the fault as normal. The fault began with the first alert or the failure;
    the work ended with the last action done, or with the case. What was done before the
    equipment failed did not repair it."""
    failed = row.functional_failure_at
    done = [
        a.done_at
        for a in _actions(_activity_rows(session, row.id))
        if a.done_at and (failed is None or a.done_at >= failed)
    ]
    raised = [
        a.raised_at for a in get_alerts(session, _alert_ids(session, [row.id]).get(row.id, ()))
    ]
    ended = max(done, default=now)
    started = failed or min(done, default=ended)
    record_case_work(
        session,
        actor,
        row.asset_id,
        row.id,
        MaintenanceSpec(
            kind=MaintenanceKind.REPAIR,
            start_at=started,
            end_at=ended,
            fault_from=min([started, *raised]),
            new_baseline=row.baseline_changed,
            description=row.title,
        ),
        now,
    )


def _case_models(session: Session, row: CaseRow) -> list[int]:
    """The models of the case's alerts; of its equipment for a failure nobody announced."""
    alerts = get_alerts(session, _alert_ids(session, [row.id]).get(row.id, ()))
    if alerts:
        return sorted({a.model_id for a in alerts})
    return sorted(
        m for m, (asset_id, _) in model_assets(session).items() if asset_id == row.asset_id
    )


def _announced_at(session: Session, rows: Iterable[CaseRow]) -> dict[int, datetime]:
    """When each case's equipment was first brought to someone's attention: by its first
    alert, or by the case itself if it was opened on a warning. Cases without an alert are
    left out."""
    cases = {r.id: r.created_at for r in rows}
    alerts = _alert_ids(session, list(cases))
    reached = alert_reached(session, [i for ids in alerts.values() for i in ids])
    return {
        case_id: min([cases[case_id], *(reached[i] for i in ids if i in reached)])
        for case_id, ids in alerts.items()
        if ids
    }


def _sensor_ids(session: Session, row: CaseRow, given: Iterable[int]) -> tuple[int, ...]:
    """The sensors of a sensor issue: those given, which must belong to the models of the
    case's alerts, or else the sensors of its sensor alerts."""
    alerts = get_alerts(session, _alert_ids(session, [row.id]).get(row.id, ()))
    chosen = tuple(sorted(set(given)))
    if not chosen:
        chosen = tuple(sorted({a.tag_id for a in alerts if a.tag_id is not None}))
    if not chosen:
        raise CaseError("Choose the sensor with the issue")
    allowed = {
        s.tag_id
        for model_id in {a.model_id for a in alerts}
        for v in get_model_by_id(session, model_id).versions
        for s in v.sensors
    }
    stray = [t for t in chosen if t not in allowed]
    if stray:
        raise CaseError(f"Tag {stray[0]} is not a sensor of the case's models")
    return chosen


def _check_time(when: datetime, what: str, now: datetime) -> None:
    problem = time_problem(when, f"the {what} time")
    if problem is not None:
        raise CaseError(problem)
    if when > now:
        raise CaseError(f"The {what} time is in the future")


def _finding_times(
    row: CaseRow,
    outcome: Outcome,
    dcs_alarm_at: datetime | None,
    functional_failure_at: datetime | None,
    now: datetime,
) -> None:
    if outcome is not Outcome.TRUE_FINDING:
        if dcs_alarm_at or functional_failure_at:
            raise CaseError("DCS alarm and functional failure times belong to a true finding")
        return
    for when, what in ((dcs_alarm_at, "DCS alarm"), (functional_failure_at, "functional failure")):
        if when is not None:
            _check_time(when, what, now)
    row.dcs_alarm_at = dcs_alarm_at
    row.functional_failure_at = functional_failure_at


def close_case(
    session: Session,
    actor: Actor,
    case_id: int,
    outcome: Outcome | None,
    confirmed_mode_id: int | None = None,
    value_estimate: float | None = None,
    lessons: str | None = None,
    now: datetime | None = None,
    *,
    sensor_ids: Iterable[int] = (),
    dcs_alarm_at: datetime | None = None,
    functional_failure_at: datetime | None = None,
    mode_other: str | None = None,
    avoided: bool = False,
    baseline_changed: bool = False,
    value_basis: str | None = None,
) -> CaseDetail:
    """UC-13: close with an outcome (and the confirmed mode of a true finding); the
    alerts are free for new cases. Each outcome teaches the system (PHI-001 §13.2): a
    false alert asks for a review of each model's limits, a known condition for a retrain,
    a sensor issue for the sensors' data-quality rules to be tuned. A true finding records
    when the DCS alarm and the functional failure came, if they did, also when they came
    before the alert: a late detection is a result like any other."""
    now = _now(now)
    row = _load(session, case_id, actor, Permission.WORK_ON_CASES)
    outside = clean_text(mode_other, "failure mode", MAX_TITLE, required=False) or None
    alert_ids = _alert_ids(session, [row.id]).get(row.id, ())
    check_closure(
        CaseStatus(row.status), outcome, confirmed_mode_id, outside, alerts=len(alert_ids)
    )
    if outcome is None:  # check_closure refused it; this narrows the type
        raise CaseError("Record the outcome to close the case")
    if confirmed_mode_id is not None:
        try:
            (mode, *_) = mode_history(session, confirmed_mode_id)
        except LibraryError:
            raise CaseError(f"Failure mode {confirmed_mode_id} does not exist") from None
        _check_mode_type(session, row, mode)
    if value_estimate is not None and not 0 <= value_estimate < math.inf:
        raise CaseError("The value estimate is a number, 0 or more")
    if not alert_ids:  # the failure the case reports
        functional_failure_at = functional_failure_at or row.functional_failure_at
    _finding_times(row, outcome, dcs_alarm_at, functional_failure_at, now)
    if avoided:
        done = [a for a in _actions(_activity_rows(session, row.id)) if a.done_at]
        check_avoided(outcome, functional_failure_at, len(done))
    if baseline_changed and outcome is not Outcome.TRUE_FINDING:
        raise CaseError("A changed baseline belongs to a true finding")
    sensors = _sensor_ids(session, row, sensor_ids) if outcome is Outcome.SENSOR_ISSUE else ()
    row.outcome = outcome.value
    row.confirmed_mode_id = confirmed_mode_id
    row.mode_other = outside
    row.avoided = avoided
    row.baseline_changed = baseline_changed
    row.value_estimate = value_estimate
    row.value_basis = clean_text(value_basis, "basis of the value", required=False) or None
    row.lessons = clean_text(lessons, "lessons learned", required=False) or None
    closure = {
        "outcome": outcome.value,
        "confirmed_mode_id": confirmed_mode_id,
        "mode_other": outside,
        "avoided": avoided,
        "baseline_changed": baseline_changed,
        "value_estimate": value_estimate,
        "value_basis": row.value_basis,
        "sensor_ids": list(sensors),
        "dcs_alarm_at": dcs_alarm_at.isoformat() if dcs_alarm_at else None,
        "functional_failure_at": (
            functional_failure_at.isoformat() if functional_failure_at else None
        ),
    }
    judge_with_case(session, actor, alert_ids, now, _JUDGED[outcome], case_number(row.id))
    if outcome is Outcome.TRUE_FINDING:
        _record_work(session, actor, row, now)
    body = f"Closed: {outcome.label}"
    asked = _request_reviews(session, actor, row, outcome, sensors, now)
    row.review_requested = asked is not None
    if asked:
        body += f". {asked}"
    _activity(
        session,
        row,
        actor,
        ActivityType.CLOSURE,
        now,
        body,
        {**closure, "lessons": row.lessons},
    )
    _set_status(session, row, actor, CaseStatus.CLOSED, now)
    audit_change(
        session,
        actor,
        entity="case",
        entity_id=row.id,
        action="close",
        after={**closure, "review_requested": row.review_requested},
    )
    _notify(session, row)
    return get_case(session, row.id)


# ------------------------------------------------------------------ proof of the work


@dataclass(frozen=True)
class ModelEffect:
    """A model's Deviation Index before the work of a case and after it."""

    model_id: int
    model: str
    before: float | None  # median of the last day of operation before the first action was done
    after: float | None  # median of the last day of operation since the last one
    running_h: float  # operation since the last action


@dataclass(frozen=True)
class WorkEffect:
    """Whether the work of a case can be seen in the data (ISO 17359: review the result)."""

    first_done: datetime | None
    last_done: datetime | None
    until: datetime  # the closing of the case, or now
    models: tuple[ModelEffect, ...]
    active_alerts: tuple[int, ...]  # alerts of the case whose condition still holds
    watch_h: int = WATCH_H


def work_effect(session: Session, case_id: int, now: datetime | None = None) -> WorkEffect:
    row = session.get(CaseRow, case_id)
    if row is None:
        raise CaseError(f"Case {case_number(case_id)} does not exist")
    until = row.closed_at or _now(now)
    done = [a.done_at for a in _actions(_activity_rows(session, case_id)) if a.done_at]
    first, last = (min(done), max(done)) if done else (None, None)
    day = WATCH_H * 4  # quarter hours
    models = []
    for model_id in _case_models(session, row):
        model = get_model_by_id(session, model_id)

        def deviation(start: datetime, end: datetime, model: ModelView = model) -> list[float]:
            found = [
                pair
                for v in model.versions
                for pair in quarter_hour_means(session, v.id, "di", start, end)
            ]
            return [value for _, value in sorted(found)]

        before = deviation(first - EFFECT_BEFORE, first)[-day:] if first else []
        after = deviation(last, until) if last else []
        models.append(
            ModelEffect(
                model_id,
                model.name,
                statistics.median(before) if before else None,
                statistics.median(after[-day:]) if after else None,
                len(after) / 4,
            )
        )
    alerts = get_alerts(session, _alert_ids(session, [row.id]).get(row.id, ()))
    return WorkEffect(
        first, last, until, tuple(models), tuple(a.id for a in alerts if a.condition_active)
    )


# ------------------------------------------------------------------ queries


@dataclass(frozen=True)
class ClosedCase:
    """What the case-history indicators need of one closed case (PHI-001 §13.2)."""

    id: int
    asset_path: str
    created_at: datetime
    closed_at: datetime
    outcome: Outcome
    confirmed_mode_id: int | None
    ranked_first: int | None  # the failure mode ranked first in the snapshot, if any
    first_alert_at: datetime | None
    alert_ids: tuple[int, ...]
    dcs_alarm_at: datetime | None
    functional_failure_at: datetime | None
    announced_at: datetime | None  # when it first asked for someone's attention
    avoided: bool
    value_estimate: float | None

    @property
    def failure(self) -> Announcement | None:
        return announcement(self.announced_at, self.functional_failure_at)

    def _lead_h(self, start: datetime | None) -> float | None:
        ends = [t for t in (self.dcs_alarm_at, self.functional_failure_at) if t is not None]
        if not ends or start is None:
            return None
        return round((min(ends) - start).total_seconds() / 3600, 2)

    @property
    def lead_h(self) -> float | None:
        """From the alert to the DCS alarm or the failure; below 0 for a late detection."""
        return self._lead_h(self.announced_at)

    @property
    def first_lead_h(self) -> float | None:
        """The same from the first deviation, which may have been a warning."""
        return self._lead_h(self.first_alert_at)

    @property
    def pf_h(self) -> float | None:
        """P-F interval: from the first deviation to the functional failure (SAE JA1012)."""
        if self.first_alert_at is None or self.functional_failure_at is None:
            return None
        hours = (self.functional_failure_at - self.first_alert_at).total_seconds() / 3600
        return round(hours, 2) if hours > 0 else None


def named_causes(snapshot: Mapping[str, Any]) -> list[int]:
    """The likely cause each model of the case showed: the first mode of its list, which is
    in the order of the pages. A case from before `supported` was kept named the first mode
    with enough evidence."""
    causes = []
    for model in snapshot.get("models", []):
        for d in model.get("diagnosis", []):
            named = d.get("supported", not d.get("insufficient_evidence"))
            if d.get("score") is not None and named:
                causes.append(int(d["mode_id"]))
                break
    return causes


def closed_cases(session: Session, start: datetime, end: datetime) -> list[ClosedCase]:
    """Cases closed with an outcome in [start, end), oldest first."""
    rows = session.scalars(
        select(CaseRow)
        .where(
            CaseRow.status == CaseStatus.CLOSED.value,
            CaseRow.closed_at >= start,
            CaseRow.closed_at < end,
            CaseRow.outcome.is_not(None),
        )
        .order_by(CaseRow.closed_at)
    ).all()
    return _closed(session, rows)


def _closed(session: Session, rows: Sequence[CaseRow], *, ranking: bool = True) -> list[ClosedCase]:
    """`ranking` needs the snapshots, which are large."""
    alerts = _alert_ids(session, [r.id for r in rows])
    announced = _announced_at(session, rows)
    raised = {
        a.id: a.raised_at for a in get_alerts(session, [i for ids in alerts.values() for i in ids])
    }
    places = asset_places(session, {r.asset_id for r in rows})
    out = []
    for row in rows:
        causes = named_causes(row.snapshot or {}) if ranking else []
        ids = alerts.get(row.id, ())
        times = [raised[i] for i in ids if i in raised]
        out.append(
            ClosedCase(
                id=row.id,
                asset_path=places[row.asset_id].path,
                created_at=row.created_at,
                closed_at=row.closed_at or row.updated_at,
                outcome=Outcome(str(row.outcome)),
                confirmed_mode_id=row.confirmed_mode_id,
                ranked_first=causes[0] if causes else None,
                first_alert_at=min(times) if times else None,
                alert_ids=tuple(ids),
                dcs_alarm_at=row.dcs_alarm_at,
                functional_failure_at=row.functional_failure_at,
                announced_at=announced.get(row.id),
                avoided=row.avoided,
                value_estimate=row.value_estimate,
            )
        )
    return out


@dataclass(frozen=True)
class ModeEvidence:
    """What closed cases have shown of a failure mode (PHI-001 §13.2): how often it was
    confirmed, how many of those were alerted before a functional failure, and the median
    early-warning lead time (the alert to the DCS alarm or the failure, whichever came
    first)."""

    confirmed: int
    before_failure: int
    median_lead_h: float | None
    pf_h: tuple[float, ...] = ()  # each P-F interval seen, the shortest first


def mode_evidence(session: Session, mode_ids: Iterable[int]) -> dict[int, ModeEvidence]:
    ids = sorted(set(mode_ids))
    if not ids:
        return {}
    rows = session.scalars(
        select(CaseRow)
        .options(defer(CaseRow.snapshot))
        .where(CaseRow.confirmed_mode_id.in_(ids), CaseRow.outcome == Outcome.TRUE_FINDING.value)
    ).all()
    found: dict[int, list[ClosedCase]] = {}
    for case in _closed(session, rows, ranking=False):
        found.setdefault(case.confirmed_mode_id or 0, []).append(case)
    evidence = {}
    for mode_id, cases in found.items():
        leads = [c.lead_h for c in cases if c.lead_h is not None]
        evidence[mode_id] = ModeEvidence(
            confirmed=len(cases),
            before_failure=sum(1 for c in cases if c.failure in (None, Announcement.ANNOUNCED)),
            median_lead_h=statistics.median(leads) if leads else None,
            pf_h=tuple(sorted(c.pf_h for c in cases if c.pf_h is not None)),
        )
    return evidence


def _attachment(row: AttachmentRow) -> AttachmentView:
    return AttachmentView(
        row.id, row.filename, row.content_type, row.size, row.sha256, row.created_at,
        row.created_by,
    )  # fmt: skip


def _summaries(session: Session, rows: list[CaseRow]) -> list[CaseSummary]:
    alerts = _alert_ids(session, [r.id for r in rows])
    assets = asset_places(session, {r.asset_id for r in rows})
    return [
        CaseSummary(
            id=r.id,
            number=case_number(r.id),
            title=r.title,
            status=CaseStatus(r.status),
            priority=r.priority,
            asset_id=r.asset_id,
            asset_code=assets[r.asset_id].code,
            asset_path=assets[r.asset_id].path,
            assignee_id=r.assignee_id,
            due=r.due,
            work_order=r.work_order,
            outcome=Outcome(r.outcome) if r.outcome else None,
            review_requested=r.review_requested,
            alert_ids=alerts[r.id],
            created_at=r.created_at,
            updated_at=r.updated_at,
            closed_at=r.closed_at,
            lead_days=r.lead_days,
        )
        for r in rows
    ]


BEFORE_THE_WORK = (CaseStatus.OPEN, CaseStatus.INVESTIGATING, CaseStatus.ACTION_REQUIRED)


def latest_start(session: Session, limit_at: datetime, lead_days: int | None) -> date:
    """The day the work must start to be done before the limit. In days of the calendar: the day
    the clocks change has 23 or 25 hours."""
    return plant_day(session, limit_at) - timedelta(days=lead_days or 0)


def deadlines(
    session: Session,
    cases: Iterable[CaseSummary],
    now: datetime | None = None,
    bands: UrgencyBands | None = None,
) -> dict[int, Deadline]:
    """By case, for those whose work is not done: only alerts still active have a limit ahead,
    and only a limit within the forecast horizon gives a date. An equipment in a planned
    outage is not running towards a limit."""
    now = now or datetime.now(UTC)
    waiting = [c for c in cases if c.status in BEFORE_THE_WORK]
    ids = {i for c in waiting for i in c.alert_ids}
    active = [a for a in get_alerts(session, sorted(ids)) if a.condition_active]
    held = held_alerts(session, active, now)
    forecasts = latest_for_alerts(session, [a.id for a in active if a.id not in held])
    out = {}
    for case in waiting:
        ahead = [
            (left.limit_at, left, f)
            for f in (forecasts[i] for i in case.alert_ids if i in forecasts)
            if (left := time_left(f, now, bands)).limit_at is not None
        ]
        if ahead:
            limit_at, left, soonest = min(ahead, key=lambda found: found[0])
            start = latest_start(session, limit_at, case.lead_days)
            out[case.id] = Deadline(soonest, left, limit_at, start)
    return out


def get_case(session: Session, case_id: int) -> CaseDetail:
    row = session.get(CaseRow, case_id)
    if row is None:
        raise CaseError(f"Case {case_number(case_id)} does not exist")
    summary = _summaries(session, [row])[0]
    activities = _activity_rows(session, case_id)
    attachments = session.scalars(
        select(AttachmentRow).where(AttachmentRow.case_id == case_id).order_by(AttachmentRow.id)
    ).all()
    return CaseDetail(
        **{f: getattr(summary, f) for f in CaseSummary.__dataclass_fields__},
        priority_set=row.priority_set,
        confirmed_mode_id=row.confirmed_mode_id,
        mode_other=row.mode_other,
        avoided=row.avoided,
        baseline_changed=row.baseline_changed,
        value_estimate=row.value_estimate,
        value_basis=row.value_basis,
        lessons=row.lessons,
        dcs_alarm_at=row.dcs_alarm_at,
        functional_failure_at=row.functional_failure_at,
        cancel_reason=row.cancel_reason,
        created_by=row.created_by,
        snapshot=row.snapshot,
        activities=tuple(
            ActivityView(
                a.id, a.ts, ActivityType(a.type), a.author_id, a.body, a.data, a.attachment_id
            )
            for a in activities
        ),
        actions=tuple(_actions(activities)),
        attachments=tuple(_attachment(a) for a in attachments),
    )


_ORDER = {s.value: i for i, s in enumerate(CaseStatus)}


type CaseKey = tuple[bool, str, date, int]  # where a case stands in the list

ENDED = (CaseStatus.CLOSED.value, CaseStatus.CANCELLED.value)


def list_cases(session: Session, query: CaseQuery) -> list[CaseSummary]:
    """Every such case: open ones first, then priority, due date and newest (SCR-09)."""
    return page_of_cases(session, query)[0]


def page_of_cases(
    session: Session, query: CaseQuery, after: CaseKey | None = None, limit: int | None = None
) -> tuple[list[CaseSummary], CaseKey | None]:
    """The next `limit` cases in that order after `after`, and where the page after it begins
    (None: these are the last)."""
    key = (
        CaseRow.status.in_(ENDED),
        CaseRow.priority,
        func.coalesce(CaseRow.due, date.max),
        -CaseRow.id,
    )
    q = select(CaseRow).options(defer(CaseRow.snapshot)).where(*_matching(query)).order_by(*key)
    if after is not None:
        q = q.where(tuple_(*key) > tuple_(*(literal(v) for v in after)))
    if limit is not None:
        q = q.limit(limit + 1)
    rows = list(session.scalars(q).all())
    more = limit is not None and len(rows) > limit
    following = None
    if limit is not None and more:
        last = rows[limit - 1]
        following = last.status in ENDED, last.priority, last.due or date.max, -last.id
    return _summaries(session, rows[:limit]), following


def count_cases(session: Session, query: CaseQuery) -> int:
    return session.scalar(select(func.count()).select_from(CaseRow).where(*_matching(query))) or 0


def _matching(query: CaseQuery) -> list[ColumnElement[bool]]:
    q: list[ColumnElement[bool]] = []
    if query.statuses:
        q.append(CaseRow.status.in_([s.value for s in query.statuses]))
    if query.open_only:
        q.append(CaseRow.status.not_in(ENDED))
    if query.priorities:
        q.append(CaseRow.priority.in_(query.priorities))
    if query.assignee_id is not None:
        q.append(CaseRow.assignee_id == query.assignee_id)
    if query.overdue_on is not None:
        q += [CaseRow.due < query.overdue_on, CaseRow.status.not_in(ENDED)]
    if query.closed_since is not None:
        q += [CaseRow.status == CaseStatus.CLOSED.value, CaseRow.closed_at >= query.closed_since]
    if query.outcome is not None:
        q.append(CaseRow.outcome == query.outcome.value)
    if query.assets is not None:
        q.append(CaseRow.asset_id.in_(query.assets))
    if query.text and (words := query.text.strip()):
        digits = cast(CaseRow.id, Text)
        number = func.concat("C-", func.lpad(digits, func.greatest(4, func.length(digits)), "0"))
        q.append(
            or_(
                CaseRow.title.icontains(words, autoescape=True),
                number.icontains(words, autoescape=True),
                CaseRow.asset_id.in_(assets_named(words)),
            )
        )
    return q


def list_actions(
    session: Session, asset_ids: Iterable[int], status: ActionStatus | None = ActionStatus.OPEN
) -> list[PlannedAction]:
    """The actions of every case on these assets, the earliest due first (action plan). An
    open action counts only while its case is open: closing a case ends its plan."""
    ids = sorted(set(asset_ids))
    if not ids:
        return []
    query = (
        select(ActivityRow, CaseRow)
        .options(defer(CaseRow.snapshot))
        .join(CaseRow, CaseRow.id == ActivityRow.case_id)
        .where(ActivityRow.type == ActivityType.ACTION.value, CaseRow.asset_id.in_(ids))
        .order_by(ActivityRow.id)
    )
    if status is not None:
        query = query.where(ActivityRow.data["status"].astext == status.value)
    if status is not ActionStatus.DONE:
        ended = [CaseStatus.CLOSED.value, CaseStatus.CANCELLED.value]
        query = query.where(
            or_(
                CaseRow.status.not_in(ended),
                ActivityRow.data["status"].astext == ActionStatus.DONE.value,
            )
        )
    rows = session.execute(query).all()
    cases = {c.id: c for _, c in rows}
    summaries = {c.id: c for c in _summaries(session, list(cases.values()))}
    out = [PlannedAction(_actions([a])[0], summaries[c.id]) for a, c in rows]
    out.sort(key=lambda p: (p.due or date.max, p.case.priority, p.action.id))
    return out


def open_case_of(alert_id: SQLColumnExpression[int]) -> Select[int]:
    """`open_cases_for_alerts` for a query over alerts, given the column of their ID."""
    return (
        select(CaseAlertRow.case_id)
        .where(CaseAlertRow.alert_id == alert_id, CaseAlertRow.open)
        .correlate_except(CaseAlertRow)
    )


def open_cases_for_alerts(session: Session, alert_ids: Iterable[int]) -> dict[int, int]:
    """The open case each alert is in (the alert list's Case column)."""
    ids = sorted(set(alert_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(CaseAlertRow.alert_id, CaseAlertRow.case_id).where(
            CaseAlertRow.alert_id.in_(ids), CaseAlertRow.open.is_(True)
        )
    ).all()
    return {int(a): int(c) for a, c in rows}


def cases_judging(session: Session, alert_ids: Iterable[int]) -> dict[int, int]:
    """The case whose outcome judges each alert, or will when it is closed. A cancelled case
    has no outcome, so it judges nothing."""
    rows = session.execute(
        select(CaseAlertRow.alert_id, CaseAlertRow.case_id)
        .join(CaseRow, CaseRow.id == CaseAlertRow.case_id)
        .where(
            CaseAlertRow.alert_id.in_(sorted(set(alert_ids))),
            CaseRow.status != CaseStatus.CANCELLED.value,
        )
        .order_by(CaseAlertRow.case_id)
    ).all()
    return {int(a): int(c) for a, c in rows}


def assignable_people(session: Session, asset_path: str) -> list[Person]:
    """Who can work on a case on this asset when it is assigned to them (ARC §9.2)."""
    return [
        p
        for p in active_people(session)
        if p.principal.grant(Permission.WORK_ON_CASES, asset_path, assigned=True)
    ]


@dataclass(frozen=True)
class CaseEvent:
    """An activity of any case, for readers that follow the log (the notifier, 8.5)."""

    id: int
    case_id: int
    ts: datetime
    type: ActivityType
    author_id: int | None
    data: dict[str, Any]


def case_events_since(
    session: Session,
    after_id: int,
    types: Iterable[ActivityType],
    limit: int = 1000,
    *,
    settle: timedelta = timedelta(0),
) -> list[CaseEvent]:
    """With `settle`, only what is at least that old by the database's clock."""
    rows = session.scalars(
        select(ActivityRow)
        .where(
            ActivityRow.id > after_id,
            ActivityRow.type.in_([t.value for t in types]),
            ActivityRow.ts <= func.now() - settle,
        )
        .order_by(ActivityRow.id)
        .limit(limit)
    ).all()
    return [
        CaseEvent(r.id, r.case_id, r.ts, ActivityType(r.type), r.author_id, dict(r.data))
        for r in rows
    ]


def last_case_event_id(session: Session) -> int:
    return int(session.scalar(select(func.max(ActivityRow.id))) or 0)


def overdue_cases(session: Session, today: date) -> list[CaseSummary]:
    """Open cases whose due date has passed (the overdue notification, UCS §6.10)."""
    return list_cases(session, CaseQuery(overdue_on=today))
