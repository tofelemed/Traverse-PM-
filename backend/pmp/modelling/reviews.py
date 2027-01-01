"""Review requests: what a case or an alert taught, for the model engineers to act on
(PHI-001 §13.2, UC-13 2a, UC-09 3a).

A request names its action and its target:

    limits     review a model's alert limits and training coverage (a false alert)
    retrain    add a condition to a model's training data or operating mode and retrain
               (a known condition, an alert shelved for an untrained condition, a unit
               change, drift found by the daily check, or work that changed what is normal)
    dq_rules   tune a sensor's data-quality rules (a sensor issue)
    library    add a failure mode the library does not have (a finding it could not name)

A model request stays open until a new version of the model is deployed or a model engineer
closes it with a note; a new version does not answer a request for the library. A sensor
request closes when a data-quality rule set that covers the sensor is saved, or by hand.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import Actor, Permission, audit_change, authorize
from pmp.dataquality import RuleScope, on_rule_set_saved
from pmp.modelling.definitions import ModelError
from pmp.modelling.models import Model, ModelReview
from pmp.modelling.service import asset_path, get_model_by_id
from pmp.registry import asset_codes, get_tags

MAX_REASON = 2000


class ReviewSource(StrEnum):
    CASE = "case"  # a case closed with an outcome that teaches the models
    ALERT = "alert"  # an alert shelved for an operating condition outside training
    USER = "user"  # asked for by hand
    DRIFT = "drift"  # the daily check found that the model no longer fits (pmp.scoring.drift)
    MAINTENANCE = "maintenance"  # work on the equipment changed what is normal


class ReviewAction(StrEnum):
    LIMITS = "limits"
    RETRAIN = "retrain"
    DQ_RULES = "dq_rules"
    LIBRARY = "library"


@dataclass(frozen=True)
class ReviewView:
    id: int
    model_id: int | None  # a model request
    tag_id: int | None  # a sensor request (data-quality rules)
    asset_code: str
    model_name: str | None
    source_name: str | None  # the sensor's tag
    action: ReviewAction
    source: ReviewSource
    case_id: int | None
    alert_id: int | None
    reason: str
    requested_at: datetime
    requested_by: int | None
    resolved_at: datetime | None
    resolved_by: int | None
    resolution: str | None

    @property
    def open(self) -> bool:
        return self.resolved_at is None


def _views(session: Session, rows: Sequence[ModelReview]) -> list[ReviewView]:
    models = {
        m.id: m
        for m in session.scalars(
            select(Model).where(Model.id.in_({r.model_id for r in rows if r.model_id}))
        )
    }
    codes = asset_codes(session, {m.asset_id for m in models.values()})
    tags = {t.id: t for t in get_tags(session, {r.tag_id for r in rows if r.tag_id})}
    out = []
    for row in rows:
        model, tag = models.get(row.model_id or 0), tags.get(row.tag_id or 0)
        out.append(
            ReviewView(
                id=row.id,
                model_id=row.model_id,
                tag_id=row.tag_id,
                asset_code=codes[model.asset_id] if model else tag.asset_code if tag else "",
                model_name=model.name if model else None,
                source_name=None if model or tag is None else tag.source_name,
                action=ReviewAction(row.action),
                source=ReviewSource(row.source),
                case_id=row.case_id,
                alert_id=row.alert_id,
                reason=row.reason,
                requested_at=row.requested_at,
                requested_by=row.requested_by,
                resolved_at=row.resolved_at,
                resolved_by=row.resolved_by,
                resolution=row.resolution,
            )
        )
    return out


def _view(session: Session, row: ModelReview) -> ReviewView:
    return _views(session, [row])[0]


def _text(value: str, what: str) -> str:
    text = value.strip()
    if not text:
        raise ModelError(f"Give the {what}")
    if len(text) > MAX_REASON:
        raise ModelError(f"The {what} is longer than {MAX_REASON} characters")
    return text


def _add(
    session: Session,
    actor: Actor,
    *,
    model_id: int | None,
    tag_id: int | None,
    action: ReviewAction,
    reason: str,
    now: datetime,
    source: ReviewSource,
    case_id: int | None,
    alert_id: int | None,
    maintenance_id: int | None = None,
) -> ReviewView:
    """One open request per target, action and origin: a second from the same case, alert
    or maintenance returns the first."""
    text = _text(reason, "reason")
    if case_id is not None or alert_id is not None or maintenance_id is not None:
        existing = session.scalars(
            select(ModelReview).where(
                ModelReview.model_id.is_(None)
                if model_id is None
                else ModelReview.model_id == model_id,
                ModelReview.tag_id.is_(None) if tag_id is None else ModelReview.tag_id == tag_id,
                ModelReview.action == action.value,
                ModelReview.resolved_at.is_(None),
                ModelReview.source == source.value,
                ModelReview.case_id.is_(None)
                if case_id is None
                else ModelReview.case_id == case_id,
                ModelReview.alert_id.is_(None)
                if alert_id is None
                else ModelReview.alert_id == alert_id,
                ModelReview.maintenance_id.is_(None)
                if maintenance_id is None
                else ModelReview.maintenance_id == maintenance_id,
            )
        ).first()
        if existing is not None:
            return _view(session, existing)
    row = ModelReview(
        model_id=model_id,
        tag_id=tag_id,
        action=action.value,
        source=source.value,
        case_id=case_id,
        alert_id=alert_id,
        maintenance_id=maintenance_id,
        reason=text,
        requested_at=now,
        requested_by=actor.user_id,
    )
    session.add(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="model_review",
        entity_id=row.id,
        action="request",
        after={
            "model_id": model_id,
            "tag_id": tag_id,
            "action": action.value,
            "source": source.value,
            "reason": text,
        },
    )
    return _view(session, row)


def request_review(
    session: Session,
    actor: Actor,
    model_id: int,
    reason: str,
    *,
    now: datetime,
    action: ReviewAction = ReviewAction.LIMITS,
    source: ReviewSource = ReviewSource.USER,
    case_id: int | None = None,
    alert_id: int | None = None,
    maintenance_id: int | None = None,
    permission: Permission | None = Permission.ALERT_ACTIONS,
) -> ReviewView:
    """Ask for a review of a model's limits, or a retrain. `permission` is the one the
    request rides on: alert actions for a request by hand or with a shelve. None when the
    request follows from an action the caller has already authorised, such as closing a
    case."""
    if action is ReviewAction.DQ_RULES:
        raise ModelError("Data-quality rules are reviewed per sensor")
    try:
        model = get_model_by_id(session, model_id)
    except ModelError:
        if permission is not None:
            authorize(actor, permission, None, what="model reviews")
        raise
    if permission is not None:
        path = asset_path(session, model.asset_code)
        authorize(actor, permission, path, what=model.asset_code)
    return _add(
        session,
        actor,
        model_id=model_id,
        tag_id=None,
        action=action,
        reason=reason,
        now=now,
        source=source,
        case_id=case_id,
        alert_id=alert_id,
        maintenance_id=maintenance_id,
    )


def request_sensor_review(
    session: Session,
    actor: Actor,
    tag_id: int,
    reason: str,
    *,
    now: datetime,
    source: ReviewSource = ReviewSource.CASE,
    case_id: int | None = None,
) -> ReviewView:
    """Ask for a sensor's data-quality rules to be tuned (a case closed as a sensor issue).
    The caller has authorised the action it follows from."""
    if not get_tags(session, [tag_id]):
        raise ModelError(f"Tag {tag_id} does not exist")
    return _add(
        session,
        actor,
        model_id=None,
        tag_id=tag_id,
        action=ReviewAction.DQ_RULES,
        reason=reason,
        now=now,
        source=source,
        case_id=case_id,
        alert_id=None,
    )


def _close(session: Session, actor: Actor, row: ModelReview, text: str, now: datetime) -> None:
    row.resolution = text
    row.resolved_at = now
    row.resolved_by = actor.user_id
    audit_change(
        session,
        actor,
        entity="model_review",
        entity_id=row.id,
        action="resolve",
        after={"resolution": text},
    )


def resolve_review(
    session: Session, actor: Actor, review_id: int, resolution: str, *, now: datetime
) -> ReviewView:
    """A model engineer closes a request with what was done."""
    row = session.get(ModelReview, review_id)
    if row is None:
        authorize(actor, Permission.MODELS, None, what="model reviews")
        raise ModelError(f"Review request {review_id} does not exist")
    view = _view(session, row)
    authorize(actor, Permission.MODELS, asset_path(session, view.asset_code), what=view.asset_code)
    if row.resolved_at is not None:
        raise ModelError("This review request is already closed")
    _close(session, actor, row, _text(resolution, "note on what was done"), now)
    session.flush()
    return _view(session, row)


def resolve_on_deploy(
    session: Session, actor: Actor, model_id: int, version: int, now: datetime
) -> int:
    """A new version in service answers every open request on the model, except those for the
    library. Returns how many."""
    rows = session.scalars(
        select(ModelReview).where(
            ModelReview.model_id == model_id,
            ModelReview.resolved_at.is_(None),
            ModelReview.action != ReviewAction.LIBRARY.value,
        )
    ).all()
    for row in rows:
        _close(session, actor, row, f"Version {version} deployed", now)
    session.flush()
    return len(rows)


def withdraw_for_maintenance(
    session: Session, actor: Actor, maintenance_id: int, why: str, now: datetime
) -> int:
    """Close the open requests maintenance asked for, once it no longer does."""
    rows = session.scalars(
        select(ModelReview).where(
            ModelReview.maintenance_id == maintenance_id, ModelReview.resolved_at.is_(None)
        )
    ).all()
    for row in rows:
        _close(session, actor, row, why, now)
    session.flush()
    return len(rows)


def resolve_on_rule_set(
    session: Session, actor: Actor, scope: RuleScope, version: int, now: datetime
) -> int:
    """A data-quality rule set saved for a scope answers the open sensor requests it
    covers. Returns how many."""
    rows = session.scalars(
        select(ModelReview).where(
            ModelReview.tag_id.is_not(None), ModelReview.resolved_at.is_(None)
        )
    ).all()
    tags = {t.id: t for t in get_tags(session, {r.tag_id for r in rows if r.tag_id})}
    closed = 0
    for row in rows:
        tag = tags.get(row.tag_id or 0)
        if tag is not None and scope.covers(tag):
            _close(
                session, actor, row, f"Data-quality rules saved ({scope}, version {version})", now
            )
            closed += 1
    session.flush()
    return closed


def _on_rule_set(session: Session, actor: Actor, scope: RuleScope, version: int) -> None:
    resolve_on_rule_set(session, actor, scope, version, datetime.now(UTC))


def install() -> None:
    on_rule_set_saved(_on_rule_set)


def list_reviews(
    session: Session,
    *,
    model_id: int | None = None,
    tag_id: int | None = None,
    sensors_only: bool = False,
    open_only: bool = True,
    limit: int = 200,
) -> list[ReviewView]:
    """Newest first."""
    query = select(ModelReview).order_by(ModelReview.requested_at.desc()).limit(limit)
    if model_id is not None:
        query = query.where(ModelReview.model_id == model_id)
    if tag_id is not None:
        query = query.where(ModelReview.tag_id == tag_id)
    if sensors_only:
        query = query.where(ModelReview.tag_id.is_not(None))
    if open_only:
        query = query.where(ModelReview.resolved_at.is_(None))
    return _views(session, session.scalars(query).all())


def open_review_counts(session: Session) -> dict[int, int]:
    """Open requests per model, for the model list."""
    rows = session.execute(
        select(ModelReview.model_id).where(
            ModelReview.resolved_at.is_(None), ModelReview.model_id.is_not(None)
        )
    ).scalars()
    counts: dict[int, int] = {}
    for model_id in rows:
        if model_id is not None:
            counts[model_id] = counts.get(model_id, 0) + 1
    return counts


__all__ = [
    "ReviewAction",
    "ReviewSource",
    "ReviewView",
    "list_reviews",
    "open_review_counts",
    "request_review",
    "request_sensor_review",
    "resolve_on_deploy",
    "resolve_on_rule_set",
    "resolve_review",
]
