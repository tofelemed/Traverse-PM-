"""Planned outages of an area, a unit or an equipment (ISA-18.2, suppression by design).

An outage covers everything beneath its place from its start until its end. While one lasts,
what it covers is not judged: it is shown as not running, no alert is raised on it and
nobody is told of its sensors. What each module makes of that is its own; here is who plans
an outage, and which equipment one covers when (`outage_plan`).

Scoring judges by the time of the cycle: the first cycle at or after the start is covered, and
the first at or after the end is not. Outages of a unit and of one of its machines may
overlap: the machine is covered until the later end.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased

from pmp.core import Actor, Permission, audit_change, authorize, plant_zone, time_problem
from pmp.registry.domain import AssetLevel, RegistryError
from pmp.registry.models import Asset, PlannedOutage, Tag

MAX_OUTAGE = timedelta(days=90)
# An outage may have begun this long before it is entered: a shift enters what started it.
MAX_LATE = timedelta(hours=24)
MAX_REASON = 200


@dataclass(frozen=True)
class OutageSpec:
    start_at: datetime
    end_at: datetime
    reason: str


@dataclass(frozen=True)
class OutageView(OutageSpec):
    id: int = 0
    asset_id: int = 0
    asset_code: str = ""
    asset_name: str = ""
    asset_path: str = ""
    created_at: datetime | None = None
    created_by: int | None = None


@dataclass(frozen=True)
class OutagePlan:
    """The outages over each asset they cover, those of the places above it among them."""

    by_asset: Mapping[int, tuple[OutageView, ...]] = field(default_factory=dict)

    def until(self, asset_id: int, at: datetime) -> datetime | None:
        """When the outage over the asset at `at` ends, with those that follow on without a
        gap. None: it is not covered then."""
        end: datetime | None = None
        for outage in self.by_asset.get(asset_id, ()):  # in the order they start
            if outage.start_at <= (end or at) and outage.end_at > (end or at):
                end = outage.end_at
        return end

    def last_end(self, asset_id: int, at: datetime) -> datetime | None:
        """When the last outage that is over at `at` ended."""
        ends = [o.end_at for o in self.by_asset.get(asset_id, ()) if o.end_at <= at]
        return max(ends, default=None)

    def covered(self, at: datetime) -> set[int]:
        """The assets covered at `at`."""
        return {asset_id for asset_id in self.by_asset if self.until(asset_id, at) is not None}


def _places() -> Select[PlannedOutage, str, str, str]:
    return select(PlannedOutage, Asset.code, Asset.name, Asset.path).join(
        Asset, Asset.id == PlannedOutage.asset_id
    )


def _view(row: PlannedOutage, code: str, name: str, path: str) -> OutageView:
    return OutageView(
        start_at=row.start_at,
        end_at=row.end_at,
        reason=row.reason,
        id=row.id,
        asset_id=row.asset_id,
        asset_code=code,
        asset_name=name,
        asset_path=path,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def outage_plan(
    session: Session, since: datetime, asset_ids: Collection[int] | None = None
) -> OutagePlan:
    """The outages that end after `since`, coming ones too, over each asset they cover (or
    over these only). One query, for a whole scoring cycle."""
    covered = aliased(Asset)
    query = (
        _places()
        .add_columns(covered.id)
        .join(covered, covered.path.op("<@")(Asset.path))
        .where(PlannedOutage.end_at > since)
        .order_by(PlannedOutage.start_at, PlannedOutage.id)
    )
    if asset_ids is not None:
        query = query.where(covered.id.in_(sorted(set(asset_ids))))
    by_asset: dict[int, list[OutageView]] = defaultdict(list)
    for row, code, name, path, asset_id in session.execute(query):
        by_asset[asset_id].append(_view(row, code, name, path))
    return OutagePlan({asset_id: tuple(found) for asset_id, found in by_asset.items()})


def list_outages(
    session: Session, now: datetime, *, covering: int | None = None
) -> list[OutageView]:
    """The current and the coming outages, the next to start first; with `covering`, those
    over this asset: its own and those of the places above it."""
    query = _places().where(PlannedOutage.end_at > now)
    if covering is not None:
        covered = aliased(Asset)
        query = query.where(
            select(covered.id)
            .where(covered.id == covering, covered.path.op("<@")(Asset.path))
            .exists()
        )
    rows = session.execute(query.order_by(PlannedOutage.start_at, PlannedOutage.id))
    return [_view(row, code, name, path) for row, code, name, path in rows]


def get_outage(session: Session, outage_id: int) -> OutageView:
    found = session.execute(_places().where(PlannedOutage.id == outage_id)).one_or_none()
    if found is None:
        raise RegistryError(f"Planned outage {outage_id} does not exist")
    return _view(*found)


def sources_in_outage(session: Session, at: datetime) -> set[str]:
    """The data sources that only bring sensors of covered equipment: their silence is part
    of the outage."""
    covered = outage_plan(session, at).covered(at)
    if not covered:
        return set()
    inside = Tag.asset_id.in_(sorted(covered))
    rows = session.execute(
        select(Tag.source).group_by(Tag.source).having(func.bool_and(inside))
    ).scalars()
    return set(rows)


# ------------------------------------------------------------------ changes by a person


def _problems(spec: OutageSpec, now: datetime) -> Iterable[str]:
    unusable = [time_problem(spec.start_at, "the start"), time_problem(spec.end_at, "the end")]
    if any(unusable):
        yield from (problem for problem in unusable if problem)
        return
    if spec.end_at <= spec.start_at:
        yield "The outage must end after it starts"
    elif spec.end_at - spec.start_at > MAX_OUTAGE:
        yield f"An outage lasts at most {MAX_OUTAGE.days} days"
    elif spec.end_at <= now:
        yield "The outage must end in the future"
    if now - spec.start_at > MAX_LATE:
        yield f"The start is more than {MAX_LATE // timedelta(hours=1)} hours ago"
    if not spec.reason:
        yield "Give the reason"
    if len(spec.reason) > MAX_REASON:
        yield f"The reason is longer than {MAX_REASON} characters"


def _checked(spec: OutageSpec, now: datetime) -> OutageSpec:
    spec = OutageSpec(spec.start_at, spec.end_at, " ".join(spec.reason.split()))
    problems = list(_problems(spec, now))
    if problems:
        raise RegistryError("; ".join(problems))
    return spec


def _place(session: Session, actor: Actor, asset_id: int) -> Asset:
    """The place, which this actor may plan an outage of. Locked, so that two people cannot
    plan the same outage at once."""
    asset = session.get(Asset, asset_id, with_for_update={"key_share": True})
    if asset is None:
        authorize(actor, Permission.PLAN_OUTAGE, None, what="planned outages")
        raise RegistryError(f"Asset {asset_id} does not exist")
    authorize(actor, Permission.PLAN_OUTAGE, asset.path, what=asset.code)
    return asset


def _no_other(session: Session, asset: Asset, spec: OutageSpec, own: int | None = None) -> None:
    other = session.scalar(
        select(PlannedOutage)
        .where(
            PlannedOutage.asset_id == asset.id,
            PlannedOutage.id != (own or 0),
            PlannedOutage.start_at < spec.end_at,
            PlannedOutage.end_at > spec.start_at,
        )
        .order_by(PlannedOutage.start_at)
        .limit(1)
    )
    if other is not None:
        zone = plant_zone(session)
        place = asset.code if asset.level >= AssetLevel.EQUIPMENT else asset.name
        raise RegistryError(
            f"{place} already has a planned outage from "
            f"{other.start_at.astimezone(zone):%d %b %H:%M} to "
            f"{other.end_at.astimezone(zone):%d %b %H:%M}"
        )


def _audited(row: PlannedOutage) -> dict[str, Any]:
    return {
        "asset_id": row.asset_id,
        "start_at": row.start_at.isoformat(),
        "end_at": row.end_at.isoformat(),
        "reason": row.reason,
    }


def plan_outage(
    session: Session, actor: Actor, asset_id: int, spec: OutageSpec, *, now: datetime
) -> OutageView:
    asset = _place(session, actor, asset_id)
    if asset.level < AssetLevel.AREA:
        raise RegistryError("Plan the outage of an area, a unit or an equipment")
    spec = _checked(spec, now)
    _no_other(session, asset, spec)
    row = PlannedOutage(
        asset_id=asset.id,
        start_at=spec.start_at,
        end_at=spec.end_at,
        reason=spec.reason,
        created_at=now,
        created_by=actor.user_id,
    )
    session.add(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="planned_outage",
        entity_id=row.id,
        action="create",
        after=_audited(row),
    )
    return _view(row, asset.code, asset.name, asset.path)


def _own(session: Session, actor: Actor, outage_id: int) -> tuple[PlannedOutage, Asset]:
    row = session.get(PlannedOutage, outage_id, with_for_update=True)
    if row is None:
        authorize(actor, Permission.PLAN_OUTAGE, None, what="planned outages")
        raise RegistryError(f"Planned outage {outage_id} does not exist")
    return row, _place(session, actor, row.asset_id)


def _move_end(session: Session, actor: Actor, row: PlannedOutage, end_at: datetime) -> None:
    before = _audited(row)
    row.end_at = end_at
    session.flush()
    audit_change(
        session,
        actor,
        entity="planned_outage",
        entity_id=row.id,
        action="update",
        before=before,
        after=_audited(row),
    )


def extend_outage(
    session: Session, actor: Actor, outage_id: int, end_at: datetime, *, now: datetime
) -> OutageView:
    row, asset = _own(session, actor, outage_id)
    if row.end_at <= now:
        raise RegistryError("The outage has ended: plan a new one")
    problem = time_problem(end_at, "the end")
    if problem is not None:
        raise RegistryError(problem)
    if end_at <= row.end_at:
        raise RegistryError("The new end must be later than the planned end")
    if end_at - row.start_at > MAX_OUTAGE:
        raise RegistryError(f"An outage lasts at most {MAX_OUTAGE.days} days")
    _no_other(session, asset, OutageSpec(row.start_at, end_at, row.reason), own=row.id)
    _move_end(session, actor, row, end_at)
    return _view(row, asset.code, asset.name, asset.path)


def end_outage(session: Session, actor: Actor, outage_id: int, *, now: datetime) -> OutageView:
    """The equipment is back before the planned end."""
    row, asset = _own(session, actor, outage_id)
    if row.end_at <= now:
        raise RegistryError("The outage has already ended")
    if row.start_at >= now:
        raise RegistryError("The outage has not started: cancel it instead")
    _move_end(session, actor, row, now)
    return _view(row, asset.code, asset.name, asset.path)


def cancel_outage(session: Session, actor: Actor, outage_id: int, *, now: datetime) -> None:
    """Before it starts, an outage can be taken back; the audit log keeps it."""
    row, _ = _own(session, actor, outage_id)
    if row.start_at < now:
        raise RegistryError("The outage has started: end it instead")
    before = _audited(row)
    session.delete(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="planned_outage",
        entity_id=outage_id,
        action="delete",
        before=before,
    )
