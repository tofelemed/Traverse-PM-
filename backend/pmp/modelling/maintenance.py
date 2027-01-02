"""Maintenance done on an equipment (ISO 14224 maintenance data, ISO 17359 §8).

An event says what was done and when, since when the equipment was not normal, and whether
the work changed what is normal. It is drawn on the trends, and the models learn nothing
from the time it covers (`maintenance_periods`). Work that changed what is normal asks the
model engineers to retrain every model in service that was trained on operation before it.

A case closed as a true finding records its work here, so most events need no typing.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import Actor, Permission, audit_change, authorize, plant_zone, time_problem
from pmp.modelling.definitions import ModelError
from pmp.modelling.models import MaintenanceEvent
from pmp.modelling.reviews import (
    ReviewAction,
    ReviewSource,
    request_review,
    withdraw_for_maintenance,
)
from pmp.modelling.service import list_models
from pmp.registry import AssetLevel, AssetView, RegistryError, get_asset_by_id

MAX_DESCRIPTION = 500


class MaintenanceKind(StrEnum):
    OVERHAUL = "overhaul"
    REPAIR = "repair"
    PART_REPLACED = "part_replaced"
    REALIGNMENT = "realignment"
    SENSOR_CHANGED = "sensor_changed"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {
            MaintenanceKind.OVERHAUL: "Overhaul",
            MaintenanceKind.REPAIR: "Repair",
            MaintenanceKind.PART_REPLACED: "Part replaced",
            MaintenanceKind.REALIGNMENT: "Realignment or balancing",
            MaintenanceKind.SENSOR_CHANGED: "Sensor changed",
            MaintenanceKind.OTHER: "Other work",
        }[self]


@dataclass(frozen=True)
class MaintenanceSpec:
    kind: MaintenanceKind
    start_at: datetime
    end_at: datetime | None = None  # None: still under way
    fault_from: datetime | None = None  # since when the equipment was not normal
    new_baseline: bool = False  # what is normal changed with the work
    description: str = ""


@dataclass(frozen=True)
class MaintenanceView(MaintenanceSpec):
    id: int = 0
    asset_id: int = 0
    case_id: int | None = None
    created_at: datetime | None = None
    created_by: int | None = None


def _view(row: MaintenanceEvent) -> MaintenanceView:
    return MaintenanceView(
        kind=MaintenanceKind(row.kind),
        start_at=row.start_at,
        end_at=row.end_at,
        fault_from=row.fault_from,
        new_baseline=row.new_baseline,
        description=row.description,
        id=row.id,
        asset_id=row.asset_id,
        case_id=row.case_id,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def list_maintenance(session: Session, asset_id: int) -> list[MaintenanceView]:
    """The equipment's maintenance, the latest first."""
    rows = session.scalars(
        select(MaintenanceEvent)
        .where(MaintenanceEvent.asset_id == asset_id)
        .order_by(MaintenanceEvent.start_at.desc(), MaintenanceEvent.id.desc())
    )
    return [_view(r) for r in rows]


def get_maintenance(session: Session, event_id: int) -> MaintenanceView:
    return _view(_row(session, event_id))


def _row(session: Session, event_id: int) -> MaintenanceEvent:
    row = session.get(MaintenanceEvent, event_id)
    if row is None:
        raise ModelError(f"Maintenance {event_id} does not exist")
    return row


def _problems(spec: MaintenanceSpec, now: datetime) -> Iterable[str]:
    times = {"the start": spec.start_at, "the end": spec.end_at, "the fault": spec.fault_from}
    unusable = [time_problem(t, what) for what, t in times.items() if t is not None]
    if any(unusable):
        yield from (problem for problem in unusable if problem)
        return
    if spec.start_at > now:
        yield "The work starts in the future; record it once it has begun"
    elif spec.end_at is not None and spec.end_at > now:
        yield "The end is in the future; leave it empty while the work is under way"
    if spec.end_at is not None and spec.end_at < spec.start_at:
        yield "The work must end after it starts"
    if spec.fault_from is not None and spec.fault_from > spec.start_at:
        yield "The fault must begin before the work starts"
    if len(spec.description) > MAX_DESCRIPTION:
        yield f"The description is longer than {MAX_DESCRIPTION} characters"
    if spec.kind is MaintenanceKind.OTHER and not spec.description.strip():
        yield "Describe the work"


def _write(row: MaintenanceEvent, spec: MaintenanceSpec) -> None:
    row.kind = spec.kind.value
    row.start_at = spec.start_at
    row.end_at = spec.end_at
    row.fault_from = spec.fault_from
    row.new_baseline = spec.new_baseline
    row.description = spec.description.strip()


def _audited(row: MaintenanceEvent) -> dict[str, Any]:
    def text(moment: datetime | None) -> str | None:
        return moment.isoformat() if moment else None

    return {
        "asset_id": row.asset_id,
        "kind": row.kind,
        "fault_from": text(row.fault_from),
        "start_at": text(row.start_at),
        "end_at": text(row.end_at),
        "new_baseline": row.new_baseline,
        "description": row.description,
        "case_id": row.case_id,
    }


def _equipment(session: Session, actor: Actor, asset_id: int) -> AssetView:
    try:
        asset = get_asset_by_id(session, asset_id)
    except RegistryError:
        authorize(actor, Permission.RECORD_MAINTENANCE, None, what="maintenance")
        raise ModelError(f"Equipment {asset_id} does not exist") from None
    authorize(actor, Permission.RECORD_MAINTENANCE, asset.path, what=asset.code)
    if asset.level is not AssetLevel.EQUIPMENT:
        raise ModelError("Record maintenance on the equipment it was done on")
    return asset


def _checked(spec: MaintenanceSpec, now: datetime) -> None:
    problems = list(_problems(spec, now))
    if problems:
        raise ModelError(problems)


def record_maintenance(
    session: Session, actor: Actor, asset_id: int, spec: MaintenanceSpec, *, now: datetime
) -> MaintenanceView:
    asset = _equipment(session, actor, asset_id)
    _checked(spec, now)
    row = _add(session, actor, asset_id, spec, None, now)
    _ask_for_baseline(session, actor, asset, row, now)
    return _view(row)


def _add(
    session: Session,
    actor: Actor,
    asset_id: int,
    spec: MaintenanceSpec,
    case_id: int | None,
    now: datetime,
) -> MaintenanceEvent:
    row = MaintenanceEvent(
        asset_id=asset_id, case_id=case_id, created_at=now, created_by=actor.user_id
    )
    _write(row, spec)
    session.add(row)
    session.flush()
    audit_change(
        session, actor, entity="maintenance", entity_id=row.id, action="create", after=_audited(row)
    )
    return row


def record_case_work(
    session: Session,
    actor: Actor,
    asset_id: int,
    case_id: int,
    spec: MaintenanceSpec,
    now: datetime,
) -> MaintenanceView:
    """The work of a case closed as a true finding. The caller has authorised the closing,
    and asks for the retrain itself."""
    _checked(spec, now)
    return _view(_add(session, actor, asset_id, spec, case_id, now))


def change_maintenance(
    session: Session, actor: Actor, event_id: int, spec: MaintenanceSpec, *, now: datetime
) -> MaintenanceView:
    row = _row(session, event_id)
    asset = _equipment(session, actor, row.asset_id)
    _checked(spec, now)
    before = _audited(row)
    _write(row, spec)
    session.flush()
    after = _audited(row)
    if after != before:
        audit_change(
            session,
            actor,
            entity="maintenance",
            entity_id=row.id,
            action="update",
            before=before,
            after=after,
        )
    if row.new_baseline:
        _ask_for_baseline(session, actor, asset, row, now)
    else:
        withdraw_for_maintenance(
            session, actor, row.id, "The maintenance did not change what is normal", now
        )
    return _view(row)


def remove_maintenance(session: Session, actor: Actor, event_id: int, *, now: datetime) -> None:
    """Remove an event recorded in error."""
    row = _row(session, event_id)
    _equipment(session, actor, row.asset_id)
    before = _audited(row)
    withdraw_for_maintenance(session, actor, row.id, "The maintenance was recorded in error", now)
    session.delete(row)
    session.flush()
    audit_change(
        session, actor, entity="maintenance", entity_id=event_id, action="delete", before=before
    )


def _ask_for_baseline(
    session: Session, actor: Actor, asset: AssetView, row: MaintenanceEvent, now: datetime
) -> None:
    """Ask for a retrain of every model in service that learnt the equipment as it was
    before the work, once the work is done."""
    if not row.new_baseline or row.end_at is None:
        return
    ended = row.end_at.astimezone(plant_zone(session))
    what = MaintenanceKind(row.kind).label
    if row.description:
        what += f" ({row.description})"
    for model in list_models(session, asset.code):
        version = model.in_service
        if version is None or all(p.start >= row.end_at for p in version.trained_on):
            continue
        request_review(
            session,
            actor,
            model.id,
            f"{what} changed what is normal. Retrain on operation after {ended:%d %b %Y}.",
            now=now,
            action=ReviewAction.RETRAIN,
            source=ReviewSource.MAINTENANCE,
            maintenance_id=row.id,
            permission=None,
        )
