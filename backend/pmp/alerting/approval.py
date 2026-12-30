"""Approval of a model version by a second engineer before it is deployed (plan step 7).

A version in service raises alerts that people act on, so the engineer who built it does not
put it in service alone. The request holds the alert limits the version is to be deployed
with: they are checked as a deployment would check them, they are what the second engineer
approves, and deploying sets exactly those. Limits changed afterwards need a new request.

The approver may change models on the asset and is not one of the people who made the
version: whoever saved it, confirmed its training periods or asked for the approval.
PMP_MODEL_APPROVAL=false switches the step off, for a plant with a single model engineer.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.alerting.domain import AlertRuleError, AlertRuleSpec, RuleKind
from pmp.alerting.models import VersionApproval
from pmp.alerting.service import _snapshot, estimate_rules, set_alert_rules
from pmp.core import Actor, Permission, audit_change, authorize
from pmp.modelling import (
    ModelError,
    ModelView,
    VersionStatus,
    VersionView,
    asset_path,
    model_of_version,
    require_acceptance,
)

MAX_NOTE = 2000


@dataclass(frozen=True)
class ApprovalView:
    version_id: int
    rules: tuple[AlertRuleSpec, ...]
    note: str
    requested_by: int | None
    requested_at: datetime
    approved_by: int | None
    approved_at: datetime | None
    approval_note: str

    @property
    def approved(self) -> bool:
        return self.approved_at is not None


def _view(row: VersionApproval) -> ApprovalView:
    return ApprovalView(
        version_id=row.version_id,
        rules=tuple(AlertRuleSpec(**{**r, "kind": RuleKind(r["kind"])}) for r in row.rules),
        note=row.note,
        requested_by=row.requested_by,
        requested_at=row.requested_at,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        approval_note=row.approval_note,
    )


def version_approvals(session: Session, version_ids: Iterable[int]) -> dict[int, ApprovalView]:
    """The approval request of each version that has one."""
    rows = session.scalars(
        select(VersionApproval).where(VersionApproval.version_id.in_(set(version_ids)))
    ).all()
    return {r.version_id: _view(r) for r in rows}


def _validated(
    session: Session, actor: Actor, version_id: int, what: str
) -> tuple[ModelView, VersionView]:
    model = model_of_version(session, version_id)
    authorize(
        actor, Permission.MODELS, asset_path(session, model.asset_code), what=model.asset_code
    )
    version = next(v for v in model.versions if v.id == version_id)
    if version.status is not VersionStatus.VALIDATED:
        raise ModelError(
            f"Version {version.version} is {version.status.value}; only a Validated version "
            f"can be {what}"
        )
    return model, version


def _note(text: str) -> str:
    text = text.strip()
    if len(text) > MAX_NOTE:
        raise ModelError(f"The note is longer than {MAX_NOTE} characters")
    return text


def _audit(
    session: Session, actor: Actor, version_id: int, action: str, after: dict[str, Any]
) -> None:
    audit_change(
        session, actor, entity="model_version", entity_id=version_id, action=action, after=after
    )


def request_approval(
    session: Session,
    actor: Actor,
    version_id: int,
    rules: Sequence[AlertRuleSpec],
    note: str = "",
) -> ApprovalView:
    """Ask for a Validated version to be deployed with these limits. A new request replaces
    the one before it, and an approval already given with it."""
    _, version = _validated(session, actor, version_id, "submitted for approval")
    sensors = {s.tag_id for s in version.sensors}
    if any(r.kind is RuleKind.SENSOR and r.tag_id not in sensors for r in rules):
        raise AlertRuleError("Sensor rules on tags that are not sensors of the version")
    if not any(r.kind is RuleKind.DI and r.enabled for r in rules):
        raise AlertRuleError("Set a Deviation Index alert rule first")
    require_acceptance(estimate_rules(session, version_id, rules))
    row = session.scalars(
        select(VersionApproval).where(VersionApproval.version_id == version_id).with_for_update()
    ).one_or_none()
    if row is None:
        row = VersionApproval(version_id=version_id)
        session.add(row)
    row.rules = [_snapshot(r) for r in rules]
    row.note = _note(note)
    row.requested_by, row.requested_at = actor.user_id, datetime.now(UTC)
    row.approved_by, row.approved_at, row.approval_note = None, None, ""
    session.flush()
    _audit(session, actor, version_id, "request_approval", {"rules": row.rules, "note": row.note})
    return _view(row)


def cannot_approve(actor: Actor, version: VersionView, approval: ApprovalView | None) -> str | None:
    """Why the actor may not approve the version now, or None. Permission on the asset is
    checked apart."""
    if approval is None:
        return "No approval has been requested"
    if approval.approved:
        return "It is approved already"
    if actor.user_id is None:
        return "Only a signed-in engineer can approve"
    makers = {approval.requested_by, version.created_by, version.healthy_confirmed_by}
    if actor.user_id in makers:
        return "A second engineer approves: you built this version or asked for its approval"
    return None


def approve_version(
    session: Session, actor: Actor, version_id: int, requested_at: datetime, note: str = ""
) -> ApprovalView:
    """Approve the request made at `requested_at`: the one the engineer has read."""
    _, version = _validated(session, actor, version_id, "approved")
    row = session.scalars(
        select(VersionApproval).where(VersionApproval.version_id == version_id).with_for_update()
    ).one_or_none()
    reason = cannot_approve(actor, version, _view(row) if row else None)
    if reason is not None or row is None:
        raise ModelError(f"Version {version.version} cannot be approved. {reason}")
    if row.requested_at != requested_at:
        raise ModelError("The request has changed since you opened it. Read it again")
    row.approved_by, row.approved_at = actor.user_id, datetime.now(UTC)
    row.approval_note = _note(note)
    session.flush()
    _audit(session, actor, version_id, "approve", {"rules": row.rules, "note": row.approval_note})
    return _view(row)


def apply_approval(session: Session, actor: Actor, version_id: int) -> None:
    """Before deploying: refuse a version without approval, and set the approved limits."""
    model, version = _validated(session, actor, version_id, "deployed")
    approval = version_approvals(session, [version_id]).get(version_id)
    if approval is None or not approval.approved:
        raise ModelError(
            f"Version {version.version} needs the approval of a second engineer before it is "
            "deployed"
        )
    set_alert_rules(session, actor, model.id, approval.rules)
