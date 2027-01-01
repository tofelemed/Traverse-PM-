"""The asset hierarchy with health, tags, asset types and sensor health (ARC §7.3;
UC-08, FR-HLT-01, FR-REG-01, FR-DQ-02)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.alerting import open_alerts_by_model
from pmp.api.common import (
    MAX_LIMIT,
    Page,
    after_id,
    asset_for,
    can_see,
    encode_cursor,
    not_found,
    page,
    utc,
    visible_scopes,
)
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.dataquality import (
    DataQualityError,
    ExclusionKind,
    ExclusionView,
    add_exclusion,
    end_exclusion,
    list_exclusions,
    page_of_sensors,
)
from pmp.ingestion import tags_with_history
from pmp.modelling import model_assets, models_using
from pmp.registry import (
    AssetView,
    Consequence,
    Criticality,
    CriticalityBasis,
    RegistryError,
    TagView,
    get_asset_by_id,
    get_tags,
    list_ancestors,
    list_asset_types,
    list_subtree,
    proposed_criticality,
    tags_within,
)
from pmp.reporting import ComparisonError, compare
from pmp.scoring import ModelHealth, NodeHealth, health_tree

router = APIRouter(prefix="/api/v1", tags=["assets"])
User = Annotated[SignedIn, Depends(signed_in)]
MAX_COMPARED = 3  # machines beside the one looked at: more lines cannot be told apart


class ModelHealthOut(BaseModel):
    model_id: int
    name: str
    band: str
    health: float | None
    status: str | None
    reason: str | None = Field(description="why there is no score; null with one")
    last_cycle: datetime | None
    since: datetime | None = Field(default=None, description="when this status began")
    settling_until: datetime | None = Field(
        default=None, description="after a start: when it is scored again; else null"
    )


class BasisFields(BaseModel):
    """What a failure of the equipment would do; null: not answered."""

    safety: Consequence | None = None
    environment: Consequence | None = None
    production: Consequence | None = None
    repair_cost: Consequence | None = None
    spare_installed: bool | None = None


class BasisOut(BasisFields):
    proposed: Criticality | None = Field(
        description="the class these answers lead to; null without a consequence"
    )
    reason: str | None = Field(description="why the equipment has another class than proposed")


class AssetNodeOut(BaseModel):
    id: int
    code: str
    name: str
    level: str
    criticality: str | None
    criticality_basis: BasisOut | None = Field(
        default=None, description="the reason for the class; null: none recorded"
    )
    asset_type: str | None = Field(default=None, description="asset type code")
    asset_type_name: str | None = None
    open_alerts: int = Field(
        default=0, description="open alerts at or beneath this asset (out of service left out)"
    )
    band: str | None
    health: float | None
    counts: dict[str, int]
    worst: str | None
    models: list[ModelHealthOut]
    children: list[AssetNodeOut]


class AssetOut(BaseModel):
    id: int
    code: str
    name: str
    level: str
    parent_id: int | None
    criticality: str | None
    criticality_basis: BasisOut | None = Field(description="the reason; null: none recorded")
    asset_type: str | None
    description: str


class Crumb(BaseModel):
    id: int
    code: str
    name: str


class AssetDetailOut(AssetOut):
    ancestors: list[Crumb]
    health: AssetNodeOut


def _model_out(m: ModelHealth) -> ModelHealthOut:
    return ModelHealthOut(
        model_id=m.model_id,
        name=m.name,
        band=m.band.value,
        health=m.health,
        status=m.status.value if m.status else None,
        reason=m.why,
        last_cycle=m.last_cycle,
        since=m.since,
        settling_until=m.settling_until,
    )


@dataclass(frozen=True)
class _Extras:
    """Per-asset facts the roll-up does not carry: type, criticality and open alerts."""

    types: dict[int, tuple[str, str]]  # asset ID: (type code, type name)
    alerts: dict[int, int]  # asset ID: open alerts on its own models
    bases: dict[int, BasisOut]


def _extras(session: Session, assets: list[AssetView]) -> _Extras:
    names = {t.code: t.name for t in list_asset_types(session)}
    types = {
        a.id: (a.asset_type_code, names.get(a.asset_type_code, a.asset_type_code))
        for a in assets
        if a.asset_type_code
    }
    per_model = open_alerts_by_model(session)
    alerts: dict[int, int] = {}
    for model_id, (asset_id, _name) in model_assets(session).items():
        alerts[asset_id] = alerts.get(asset_id, 0) + per_model.get(model_id, 0)
    bases = {a.id: basis for a in assets if (basis := basis_out(a))}
    return _Extras(types, alerts, bases)


def _node_out(n: NodeHealth, extras: _Extras | None = None) -> AssetNodeOut:
    children = [_node_out(c, extras) for c in n.children]
    own = extras.alerts.get(n.asset_id, 0) if extras else 0
    kind = extras.types.get(n.asset_id) if extras else None
    return AssetNodeOut(
        id=n.asset_id,
        code=n.code,
        name=n.name,
        level=n.level.label,
        criticality=n.criticality.value if n.criticality else None,
        criticality_basis=extras.bases.get(n.asset_id) if extras else None,
        asset_type=kind[0] if kind else None,
        asset_type_name=kind[1] if kind else None,
        open_alerts=own + sum(c.open_alerts for c in children),
        band=n.band.value if n.band else None,
        health=n.health,
        counts={b.value: c for b, c in n.counts.items()},
        worst=n.worst,
        models=[_model_out(m) for m in n.models],
        children=children,
    )


def basis_out(a: AssetView) -> BasisOut | None:
    if a.basis == CriticalityBasis():
        return None
    return BasisOut(
        **asdict(a.basis), proposed=proposed_criticality(a.basis), reason=a.criticality_reason
    )


def asset_out(a: AssetView) -> AssetOut:
    return AssetOut(
        id=a.id,
        code=a.code,
        name=a.name,
        level=a.level.label,
        parent_id=a.parent_id,
        criticality=a.criticality.value if a.criticality else None,
        criticality_basis=basis_out(a),
        asset_type=a.asset_type_code,
        description=a.description,
    )


def _visible_roots(user: SignedIn, assets: list[AssetView]) -> list[AssetView]:
    """The topmost assets the user may see: everything for an unscoped user, otherwise the
    scope nodes (a scope inside another scope is covered by it)."""
    visible = [a for a in assets if can_see(user, a.path)]
    ids = {a.id for a in visible}
    return [a for a in visible if a.parent_id not in ids]


@router.get(
    "/assets",
    response_model=list[AssetNodeOut] | Page[AssetOut],
    summary="The hierarchy with health roll-up (tree=true), or a flat page of assets",
)
def get_assets(
    request: Request,
    user: User,
    tree: bool = False,
    root: Annotated[str | None, Query(description="asset code: only this subtree")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 500,
) -> list[AssetNodeOut] | Page[AssetOut]:
    with database_of(request).session() as session:
        if root is not None:
            asset_for(session, user, root)
        assets = list_subtree(session, root)
        if not tree:
            visible = [a for a in assets if can_see(user, a.path)]
            items, next_cursor = page(visible, lambda a: a.path, cursor, limit)
            return Page[AssetOut](items=[asset_out(a) for a in items], next_cursor=next_cursor)
        roots = _visible_roots(user, assets)
        extras = _extras(session, assets)
        return [_node_out(node, extras) for r in roots for node in health_tree(session, r.code)]


@router.get("/assets/{asset_id}", response_model=AssetDetailOut, summary="One asset with health")
def get_asset(request: Request, user: User, asset_id: int) -> AssetDetailOut:
    with database_of(request).session() as session:
        try:
            asset = get_asset_by_id(session, asset_id)
        except RegistryError:
            raise not_found("Asset") from None
        if not can_see(user, asset.path):
            raise not_found("Asset")
        ancestors = [
            Crumb(id=a.id, code=a.code, name=a.name)
            for a in list_ancestors(session, asset.code)
            if can_see(user, a.path)
        ]
        (node,) = health_tree(session, asset.code)
        extras = _extras(session, list_subtree(session, asset.code))
    return AssetDetailOut(
        **asset_out(asset).model_dump(), ancestors=ancestors, health=_node_out(node, extras)
    )


class MachineOut(BaseModel):
    asset_id: int
    code: str
    name: str
    tag: str | None = Field(description="null: no tag with this role")
    health: list[float | None] = Field(
        description="the lowest of each step, of the models in service; null: not scored"
    )
    values: list[float | None] = Field(
        description="the mean of each step without Bad samples and without the time in which no "
        "model was in its operating mode; null: nothing is left"
    )


class MeasurementOut(BaseModel):
    role: str
    name: str
    unit: str


class ComparisonOut(BaseModel):
    """The lists of every machine belong to the steps that begin at `ts`."""

    step_s: int
    ts: list[datetime]
    role: str | None = Field(description="null: the equipment has no tag with a role")
    unit: str = Field(description="of the values of all machines")
    measurements: list[MeasurementOut] = Field(description="the roles that can be chosen")
    machines: list[MachineOut] = Field(description="the equipment asked for first")


@router.get(
    "/assets/{asset_id}/comparison",
    response_model=ComparisonOut,
    summary="Health and one measurement of up to four machines of one type",
)
def get_comparison(
    request: Request,
    user: User,
    asset_id: int,
    others: Annotated[
        list[int], Query(alias="with", max_length=MAX_COMPARED, default_factory=list)
    ],
    role: Annotated[str | None, Query(description="default: the first by name")] = None,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to", description="default: now")] = None,
    px: Annotated[int, Query(ge=10, le=2000, description="at most this many steps")] = 600,
) -> ComparisonOut:
    finish = utc(end, "to") or datetime.now(UTC)
    begin = utc(start, "from") or finish - timedelta(days=7)
    with database_of(request).session() as session:
        try:
            assets = [get_asset_by_id(session, a) for a in dict.fromkeys([asset_id, *others])]
        except RegistryError:
            raise not_found("Asset") from None
        if not all(can_see(user, a.path) for a in assets):
            raise not_found("Asset")
        try:
            found = compare(session, assets, role, begin, finish, px)
        except ComparisonError as error:
            raise ProblemError(400, "invalid_comparison", "Not possible", str(error)) from None
    return ComparisonOut(
        step_s=found.step_s,
        ts=found.ts,
        role=found.role,
        unit=found.unit,
        measurements=[
            MeasurementOut(role=m.role, name=m.name, unit=m.unit) for m in found.measurements
        ],
        machines=[
            MachineOut(
                asset_id=m.asset.id,
                code=m.asset.code,
                name=m.asset.name,
                tag=m.tag.source_name if m.tag else None,
                health=m.health,
                values=m.values,
            )
            for m in found.machines
        ],
    )


class TagOut(BaseModel):
    id: int
    source: str
    source_name: str
    asset_id: int
    asset_code: str
    description: str
    unit: str
    range_lo: float
    range_hi: float
    interval_s: int
    alarm_lo: float | None = Field(description="DCS alarm low, in the tag's unit")
    alarm_hi: float | None = Field(description="DCS alarm high, in the tag's unit")
    trip_lo: float | None = Field(description="trip low, in the tag's unit")
    trip_hi: float | None = Field(description="trip high, in the tag's unit")
    zone_ab: float | None = Field(description="vibration zone boundary A/B, in the tag's unit")
    zone_bc: float | None = Field(description="zone boundary B/C: above it a warning is raised")
    zone_cd: float | None = Field(description="zone boundary C/D: above it an alert is raised")
    takes_zones: bool = Field(
        description="its role measures vibration or shaft displacement, so it may have zones"
    )
    role: str | None
    has_history: bool = Field(
        default=False, description="samples are stored, so the unit can no longer change"
    )
    calculated: bool = Field(
        default=False, description="PMP calculates it from other tags (/calculated-values)"
    )


@router.get("/tags", response_model=Page[TagOut], summary="Registered tags")
def get_registered_tags(
    request: Request,
    user: User,
    asset: Annotated[str | None, Query(description="asset code")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 500,
) -> Page[TagOut]:
    with database_of(request).session() as session:
        query = tags_within(visible_scopes(user), asset_id=_asset_id(session, user, asset))
        tag = query.selected_columns[0]
        found = query.where(tag > after_id(cursor)).order_by(tag).limit(limit + 1)
        ids = list(session.scalars(found).all())
        items = sorted(get_tags(session, ids[:limit]), key=lambda t: t.id)
        history = tags_with_history(session, ids[:limit])
    return Page[TagOut](
        items=[tag_out(t, t.id in history) for t in items],
        next_cursor=encode_cursor(ids[limit - 1]) if len(ids) > limit else None,
    )


def _asset_id(session: Session, user: SignedIn, code: str | None) -> int | None:
    return None if code is None else asset_for(session, user, code).id


def tag_out(t: TagView, has_history: bool = False) -> TagOut:
    return TagOut(
        id=t.id,
        source=t.source,
        source_name=t.source_name,
        asset_id=t.asset_id,
        asset_code=t.asset_code,
        description=t.description,
        unit=t.unit,
        range_lo=t.range_lo,
        range_hi=t.range_hi,
        interval_s=t.interval_s,
        alarm_lo=t.alarm_lo,
        alarm_hi=t.alarm_hi,
        trip_lo=t.trip_lo,
        trip_hi=t.trip_hi,
        zone_ab=t.zones.ab,
        zone_bc=t.zones.bc,
        zone_cd=t.zones.cd,
        takes_zones=t.takes_zones,
        role=t.role_code,
        has_history=has_history,
        calculated=t.calculated,
    )


class RoleOut(BaseModel):
    code: str
    name: str
    unit: str = Field(description="default unit, from the units list")
    quantity: str = Field(description="what the role measures, e.g. temperature")


class AssetTypeOut(BaseModel):
    id: int
    code: str
    name: str
    description: str
    iso_class: str | None = Field(description="ISO 14224 equipment class")
    retired: bool = Field(description="kept for its equipment; not given to more")
    roles: list[RoleOut]


@router.get("/asset-types", response_model=list[AssetTypeOut], summary="Asset types and roles")
def get_asset_types(request: Request, user: User) -> list[AssetTypeOut]:
    with database_of(request).session() as session:
        types = list_asset_types(session)
    return [
        AssetTypeOut(
            id=t.id,
            code=t.code,
            name=t.name,
            description=t.description,
            iso_class=t.iso_class,
            retired=t.retired,
            roles=[
                RoleOut(code=r.code, name=r.name, unit=r.unit, quantity=r.quantity) for r in t.roles
            ],
        )
        for t in types
    ]


@router.get(
    "/asset-types/{type_id}/roles", response_model=list[RoleOut], summary="An asset type's roles"
)
def get_type_roles(request: Request, user: User, type_id: int) -> list[RoleOut]:
    found = next((t for t in get_asset_types(request, user) if t.id == type_id), None)
    if found is None:
        raise not_found("Asset type")
    return found.roles


class SensorHealthOut(BaseModel):
    tag_id: int
    source: str
    source_name: str
    asset_code: str
    status: str
    rule: str
    effect: str
    since: datetime
    evaluated_at: datetime
    models: list[str] = Field(
        default_factory=list, description="models whose version in service scores this sensor"
    )
    exclusion: ExclusionOut | None = Field(
        default=None, description="the active manual exclusion or override (UC-14)"
    )


class ExclusionIn(BaseModel):
    kind: Literal["exclude", "override"] = Field(
        description="exclude: Function check, left out of every model; override: force Good"
    )
    reason: str = Field(min_length=1, max_length=500)
    until: datetime = Field(description="expiry, ISO 8601 with a time zone (at most 90 days)")


class ExclusionOut(BaseModel):
    id: int
    tag_id: int
    source_name: str
    asset_code: str
    kind: str
    reason: str
    starts_at: datetime
    expires_at: datetime
    ended_at: datetime | None
    created_by: int | None


SensorHealthOut.model_rebuild()  # ExclusionOut is defined after it


def _exclusion_out(v: ExclusionView) -> ExclusionOut:
    return ExclusionOut(
        id=v.id,
        tag_id=v.tag_id,
        source_name=v.source_name,
        asset_code=v.asset_code,
        kind=v.kind.value,
        reason=v.reason,
        starts_at=v.starts_at,
        expires_at=v.expires_at,
        ended_at=v.ended_at,
        created_by=v.created_by,
    )


@router.get(
    "/sensors/health",
    response_model=Page[SensorHealthOut],
    summary="Each sensor's NE 107 status as of the latest scoring cycle (UCS §6.1)",
)
def get_sensor_health(
    request: Request,
    user: User,
    asset: Annotated[str | None, Query(description="asset code: this asset's tags")] = None,
    scope: Annotated[
        str | None, Query(description="asset code: tags anywhere beneath it, e.g. a site")
    ] = None,
    status: Annotated[str | None, Query(description="only this NE 107 status")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 500,
) -> Page[SensorHealthOut]:
    with database_of(request).session() as session:
        within = _asset_id(session, user, scope)
        tags = tags_within(
            visible_scopes(user),
            *([] if within is None else [within]),
            asset_id=_asset_id(session, user, asset),
        )
        items, more = page_of_sensors(session, tags, status, after_id(cursor), limit)
        ids = [v.tag_id for v in items]
        users = models_using(session, ids)
        manual = {e.tag_id: e for e in list_exclusions(session, ids, active_at=datetime.now(UTC))}
    return Page[SensorHealthOut](
        items=[
            SensorHealthOut(
                tag_id=v.tag_id,
                source=v.source,
                source_name=v.source_name,
                asset_code=v.asset_code,
                status=v.status.value,
                rule=v.rule.value,
                effect=v.effect.value,
                since=v.since,
                evaluated_at=v.evaluated_at,
                models=users.get(v.tag_id, []),
                exclusion=_exclusion_out(manual[v.tag_id]) if v.tag_id in manual else None,
            )
            for v in items
        ],
        next_cursor=encode_cursor(ids[-1]) if more else None,
    )


# ------------------------------------------------------------------ exclusions (UC-14)


@router.post(
    "/sensors/{tag_id}/exclusions",
    status_code=201,
    response_model=ExclusionOut,
    summary="Exclude a sensor, or override its status to Good, until an expiry (UC-14)",
)
def post_exclusion(request: Request, user: User, tag_id: int, body: ExclusionIn) -> ExclusionOut:
    try:
        with database_of(request).session() as session:
            view = add_exclusion(
                session,
                user.actor,
                tag_id,
                ExclusionKind(body.kind),
                body.reason,
                body.until,
                datetime.now(UTC),
            )
    except DataQualityError as error:
        raise _dq_problem(error) from None
    return _exclusion_out(view)


@router.post(
    "/sensor-exclusions/{exclusion_id}/end",
    response_model=ExclusionOut,
    summary="End an exclusion or override now; the normal rules apply from the next cycle",
)
def post_end_exclusion(request: Request, user: User, exclusion_id: int) -> ExclusionOut:
    try:
        with database_of(request).session() as session:
            view = end_exclusion(session, user.actor, exclusion_id, datetime.now(UTC))
    except DataQualityError as error:
        raise _dq_problem(error) from None
    return _exclusion_out(view)


@router.get(
    "/sensor-exclusions",
    response_model=list[ExclusionOut],
    summary="Exclusions and overrides, newest first (active only by default)",
)
def get_exclusions(request: Request, user: User, include_ended: bool = False) -> list[ExclusionOut]:
    with database_of(request).session() as session:
        visible = session.scalars(tags_within(visible_scopes(user))).all()
        views = list_exclusions(
            session, visible, active_at=None if include_ended else datetime.now(UTC)
        )
    return [_exclusion_out(v) for v in views]


def _dq_problem(error: DataQualityError) -> ProblemError:
    message = str(error)
    if "does not exist" in message:
        return not_found("Sensor or exclusion")
    return ProblemError(400, "exclusion_refused", message)
