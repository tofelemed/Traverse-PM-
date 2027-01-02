"""Registry changes: assets, tags, asset types and roles, imports, unmapped tags
(ARC §7.3; UC-02, UC-03, FR-REG-01 to -04, FR-ING-06). The registry services check the
user's role and scope (ARC §9.2: Model Engineer or Administrator)."""

from __future__ import annotations

import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.assets import (
    AssetOut,
    AssetTypeOut,
    BasisFields,
    TagOut,
    asset_out,
    get_asset_types,
    tag_out,
)
from pmp.api.common import (
    MAX_LIMIT,
    Page,
    can_see,
    not_found,
    page,
    refuse_changed_since,
    utc,
    visible_scopes,
)
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import Permission, authorize
from pmp.ingestion import (
    list_unmapped_tags,
    promote_unmapped_tag,
    tag_coverage,
    tag_trend,
    tags_with_history,
)
from pmp.registry import (
    QUANTITIES,
    AssetLevel,
    AssetSpec,
    Criticality,
    CriticalityBasis,
    InUseError,
    IsoCode,
    RegistryError,
    RoleView,
    TagSpec,
    delete_source,
    export_role_catalogue,
    find_asset,
    find_tag,
    get_asset_by_id,
    get_tags,
    import_files,
    iso_equipment_classes,
    iso_failure_modes,
    list_roles,
    list_sources,
    proposed_criticality,
    register_source,
    remove_tag,
    set_role_retired,
    set_type_retired,
    tags_within,
    takes_zones,
    units_of,
    update_source,
    upsert_asset,
    upsert_tag,
)

_NOT_IN_A_NAME = re.compile(r"[\x00-\x1f/\\]")
router = APIRouter(prefix="/api/v1", tags=["registry"])
User = Annotated[SignedIn, Depends(signed_in)]
LEVELS = {level.label: level for level in AssetLevel}


def _refused(error: Exception) -> ProblemError:
    if isinstance(error, InUseError):
        return ProblemError(409, "in_use", "In use", str(error), uses=error.uses)
    return ProblemError(400, "registry_refused", "Registry change refused", str(error))


# ------------------------------------------------------------------ assets


class AssetIn(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    level: str = Field(description="enterprise, site, area, unit or equipment")
    parent: str | None = Field(default=None, description="parent asset code")
    criticality: Criticality | None = None
    criticality_basis: BasisFields | None = Field(
        default=None, description="what a failure would do: the reason for the class"
    )
    criticality_reason: str | None = Field(
        default=None, description="needed for another class than the basis leads to"
    )
    asset_type: str | None = Field(default=None, description="asset type code")
    description: str = ""


class AssetPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent: str | None = Field(default=None, description="move under this asset code")
    criticality: Criticality | None = None
    criticality_basis: BasisFields | None = Field(
        default=None, description="replaces every answer; null clears them"
    )
    criticality_reason: str | None = None
    asset_type: str | None = None
    description: str | None = None


def _basis(body: BasisFields | None) -> CriticalityBasis:
    return CriticalityBasis(**body.model_dump()) if body else CriticalityBasis()


class ProposalOut(BaseModel):
    criticality: Criticality | None = Field(description="null until a consequence is given")


@router.get(
    "/criticality/proposal",
    response_model=ProposalOut,
    summary="The criticality class that the consequences of a failure lead to",
)
def get_proposal(user: User, basis: Annotated[BasisFields, Query()]) -> ProposalOut:
    return ProposalOut(criticality=proposed_criticality(_basis(basis)))


def _level(label: str) -> AssetLevel:
    if label not in LEVELS:
        raise ProblemError(
            400, "invalid_level", "Unknown level", f"Use one of {', '.join(LEVELS)}."
        )
    return LEVELS[label]


def _create_asset(session: Session, user: SignedIn, body: AssetIn) -> None:
    parent = find_asset(session, body.parent) if body.parent else None
    # ARC §9.2 before anything else, so the answer says nothing to others
    authorize(user.actor, Permission.REGISTRY, parent.path if parent else None)
    if find_asset(session, body.code) is not None:
        raise ProblemError(409, "exists", "Asset exists", f"Asset {body.code} exists.")
    upsert_asset(
        session,
        user.actor,
        AssetSpec(
            body.code,
            body.name,
            _level(body.level),
            body.parent,
            body.criticality,
            body.asset_type,
            body.description,
            _basis(body.criticality_basis),
            body.criticality_reason,
        ),
    )


@router.post("/assets", status_code=201, response_model=AssetOut, summary="Create an asset")
def post_asset(request: Request, user: User, body: AssetIn) -> AssetOut:
    try:
        with database_of(request).session() as session:
            _create_asset(session, user, body)
            asset = find_asset(session, body.code)
            assert asset is not None
            return asset_out(asset)
    except RegistryError as error:
        raise _refused(error) from None


@router.patch("/assets/{asset_id}", response_model=AssetOut, summary="Change or move an asset")
def patch_asset(request: Request, user: User, asset_id: int, body: AssetPatch) -> AssetOut:
    try:
        with database_of(request).session() as session:
            try:
                asset = get_asset_by_id(session, asset_id)
            except RegistryError:
                raise not_found("Asset") from None
            if not can_see(user, asset.path):
                raise not_found("Asset")
            parent_code = (
                get_asset_by_id(session, asset.parent_id).code if asset.parent_id else None
            )
            fields = body.model_fields_set
            criticality = body.criticality if "criticality" in fields else asset.criticality
            # A reason belongs to the class it was given for: another class needs its own.
            reason = asset.criticality_reason if criticality == asset.criticality else None
            upsert_asset(
                session,
                user.actor,
                AssetSpec(
                    asset.code,
                    body.name if body.name is not None else asset.name,
                    asset.level,
                    body.parent if "parent" in fields else parent_code,
                    criticality,
                    body.asset_type if "asset_type" in fields else asset.asset_type_code,
                    body.description if body.description is not None else asset.description,
                    _basis(body.criticality_basis)
                    if "criticality_basis" in fields
                    else asset.basis,
                    body.criticality_reason if "criticality_reason" in fields else reason,
                ),
            )
            return asset_out(get_asset_by_id(session, asset_id))
    except RegistryError as error:
        raise _refused(error) from None


# ------------------------------------------------------------------ tags


class TagIn(BaseModel):
    source: str = Field(min_length=1, max_length=100)
    source_name: str = Field(min_length=1, max_length=200)
    asset: str = Field(description="asset code")
    unit: str = Field(min_length=1, max_length=50)
    range_lo: float
    range_hi: float
    interval_s: int = Field(gt=0)
    description: str = ""
    alarm_lo: float | None = Field(default=None, description="DCS alarm low, in `unit`")
    alarm_hi: float | None = Field(default=None, description="DCS alarm high, in `unit`")
    trip_lo: float | None = Field(default=None, description="trip low, below the alarm")
    trip_hi: float | None = Field(default=None, description="trip high, above the alarm")
    zone_ab: float | None = Field(
        default=None, description="vibration zone boundary A/B, for a role that measures vibration"
    )
    zone_bc: float | None = Field(default=None, description="zone boundary B/C, above A/B")
    zone_cd: float | None = Field(default=None, description="zone boundary C/D, above B/C")
    role: str | None = Field(default=None, description="role code of the asset's type")


def _spec(body: TagIn) -> TagSpec:
    return TagSpec(
        source=body.source,
        source_name=body.source_name,
        asset_code=body.asset,
        unit=body.unit,
        range_lo=body.range_lo,
        range_hi=body.range_hi,
        interval_s=body.interval_s,
        description=body.description,
        alarm_lo=body.alarm_lo,
        alarm_hi=body.alarm_hi,
        trip_lo=body.trip_lo,
        trip_hi=body.trip_hi,
        zone_ab=body.zone_ab,
        zone_bc=body.zone_bc,
        zone_cd=body.zone_cd,
    )


def _tag_by_id(session: Session, tag_id: int) -> TagOut:
    (tag,) = get_tags(session, [tag_id])
    return tag_out(tag, tag_id in tags_with_history(session, [tag_id]))


@router.post("/tags", status_code=201, response_model=TagOut, summary="Register a tag")
def post_tag(request: Request, user: User, body: TagIn) -> TagOut:
    try:
        with database_of(request).session() as session:
            target = find_asset(session, body.asset)
            authorize(user.actor, Permission.REGISTRY, target.path if target else None)
            if find_tag(session, body.source, body.source_name) is not None:
                raise ProblemError(409, "exists", "Tag exists", f"{body.source_name} exists.")
            spec = _spec(body)
            upsert_tag(session, user.actor, spec, role_code=body.role)
            tag = find_tag(session, body.source, body.source_name)
            assert tag is not None
            return _tag_by_id(session, tag.id)
    except RegistryError as error:
        raise _refused(error) from None


class TagValues(BaseModel):
    unit: str | None = None
    range_lo: float | None = None
    range_hi: float | None = None
    description: str | None = None
    alarm_lo: float | None = Field(default=None, description="null clears it")
    alarm_hi: float | None = Field(default=None, description="null clears it")
    trip_lo: float | None = Field(default=None, description="null clears it")
    trip_hi: float | None = Field(default=None, description="null clears it")
    zone_ab: float | None = Field(default=None, description="null clears it")
    zone_bc: float | None = Field(default=None, description="null clears it")
    zone_cd: float | None = Field(default=None, description="null clears it")


TAG_FIELDS = {
    "unit": "Unit",
    "range_lo": "Range low",
    "range_hi": "Range high",
    "description": "Description",
    "alarm_lo": "Alarm low",
    "alarm_hi": "Alarm high",
    "trip_lo": "Trip low",
    "trip_hi": "Trip high",
    "zone_ab": "Zone limit A/B",
    "zone_bc": "Zone limit B/C",
    "zone_cd": "Zone limit C/D",
}


class TagPatch(TagValues):
    asset: str | None = None
    interval_s: int | None = Field(default=None, gt=0)
    role: str | None = None
    seen: TagValues | None = Field(
        default=None,
        description="refuse the change (409) if someone else has changed one of these since",
    )
    confirm_unit_change: bool = Field(
        default=False,
        description="needed to change the unit of a tag that models in service use; they "
        "are then asked to retrain",
    )


@router.patch("/tags/{tag_id}", response_model=TagOut, summary="Change a tag")
def patch_tag(request: Request, user: User, tag_id: int, body: TagPatch) -> TagOut:
    try:
        with database_of(request).session() as session:
            found = get_tags(session, [tag_id])
            if not found:
                raise not_found("Tag")
            t = found[0]
            path = get_asset_by_id(session, t.asset_id).path
            if not can_see(user, path):
                raise not_found("Tag")
            authorize(user.actor, Permission.REGISTRY, path, what=f"tags of {t.asset_code}")
            now = {
                f: getattr(t.zones, f[-2:]) if f.startswith("zone") else getattr(t, f)
                for f in TAG_FIELDS
            }
            refuse_changed_since(session, body.seen, now, TAG_FIELDS)
            spec = TagSpec(
                t.source,
                t.source_name,
                body.asset or t.asset_code,
                body.unit if body.unit is not None else t.unit,
                body.range_lo if body.range_lo is not None else t.range_lo,
                body.range_hi if body.range_hi is not None else t.range_hi,
                body.interval_s or t.interval_s,
                body.description if body.description is not None else t.description,
                body.alarm_lo if "alarm_lo" in body.model_fields_set else t.alarm_lo,
                body.alarm_hi if "alarm_hi" in body.model_fields_set else t.alarm_hi,
                body.trip_lo if "trip_lo" in body.model_fields_set else t.trip_lo,
                body.trip_hi if "trip_hi" in body.model_fields_set else t.trip_hi,
                body.zone_ab if "zone_ab" in body.model_fields_set else t.zones.ab,
                body.zone_bc if "zone_bc" in body.model_fields_set else t.zones.bc,
                body.zone_cd if "zone_cd" in body.model_fields_set else t.zones.cd,
            )
            role = body.role if "role" in body.model_fields_set else t.role_code
            upsert_tag(
                session,
                user.actor,
                spec,
                role_code=role,
                confirm_unit_change=body.confirm_unit_change,
            )
            return _tag_by_id(session, tag_id)
    except RegistryError as error:
        raise _refused(error) from None


@router.delete(
    "/tags/{tag_id}",
    status_code=204,
    summary="Remove a tag registered by mistake: without stored history or a model",
)
def delete_tag(request: Request, user: User, tag_id: int) -> None:
    authorize(user.actor, Permission.REGISTRY, what="tags", anywhere=True)
    try:
        with database_of(request).session() as session:
            found = get_tags(session, [tag_id])
            if not found or not can_see(user, get_asset_by_id(session, found[0].asset_id).path):
                raise not_found("Tag")
            remove_tag(session, user.actor, tag_id)
    except RegistryError as error:
        raise _refused(error) from None


class ImportProblem(BaseModel):
    sheet: str
    line: int
    column: str
    message: str


class ImportChange(BaseModel):
    sheet: str
    line: int
    item: str
    column: str
    before: str
    after: str


class ImportOut(BaseModel):
    committed: bool
    dry_run: bool
    counts: dict[str, dict[str, int]]
    problems: list[ImportProblem]
    changes: list[ImportChange] = Field(
        description="each stored field the import changes on records that already exist"
    )


@router.post(
    "/tags/import",
    response_model=ImportOut,
    summary="Import the registry from CSV files or one Excel workbook (UC-03)",
)
def post_import(
    request: Request,
    user: User,
    files: Annotated[list[UploadFile], File(description="assets.csv, tags.csv ... or a .xlsx")],
    dry_run: Annotated[bool, Query(description="validate only")] = False,
) -> ImportOut:
    folder = Path(tempfile.mkdtemp(prefix="pmp-import-"))
    try:
        paths = []
        for number, upload in enumerate(files):
            # The name says which sheet it is; each file has a folder of its own, so two
            # files of one name are both read, and refused as the same sheet given twice.
            name = _NOT_IN_A_NAME.sub("_", upload.filename or "")[-100:].strip(" .") or "upload"
            (folder / str(number)).mkdir()
            target = folder / str(number) / name
            with target.open("wb") as out:
                shutil.copyfileobj(upload.file, out)
            paths.append(target)
        with database_of(request).session() as session:
            report = import_files(session, user.actor, paths, dry_run=dry_run)
            if report.problems:
                session.rollback()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return ImportOut(
        committed=report.ok and not dry_run,
        dry_run=dry_run,
        counts={sheet: dict(c) for sheet, c in report.counts.items()},
        problems=[ImportProblem(**vars(p)) for p in report.problems],
        changes=[ImportChange(**vars(c)) for c in report.changes],
    )


class EquipmentIn(BaseModel):
    asset: AssetIn
    tags: list[TagIn] = Field(
        default_factory=list, description="unmapped tags to register on it, with their roles"
    )


class EquipmentOut(BaseModel):
    asset: AssetOut
    tags: list[TagOut]


@router.post(
    "/equipment",
    status_code=201,
    response_model=EquipmentOut,
    summary="Add a piece of equipment with its tags and roles; all or nothing",
)
def post_equipment(request: Request, user: User, body: EquipmentIn) -> EquipmentOut:
    """The Add equipment screen in one transaction: a refused tag leaves no equipment."""
    try:
        with database_of(request).session() as session:
            _create_asset(session, user, body.asset)
            ids = []
            for t in body.tags:
                if t.asset != body.asset.code:
                    raise ProblemError(
                        400,
                        "invalid_tag",
                        "Tag on other equipment",
                        f"{t.source_name} names {t.asset}, not {body.asset.code}.",
                    )
                spec = _spec(t)
                promote_unmapped_tag(session, user.actor, spec, role_code=t.role)
                tag = find_tag(session, t.source, t.source_name)
                assert tag is not None
                ids.append(tag.id)
            asset = find_asset(session, body.asset.code)
            assert asset is not None
            return EquipmentOut(
                asset=asset_out(asset), tags=[tag_out(v) for v in get_tags(session, ids)]
            )
    except RegistryError as error:
        raise _refused(error) from None


# ------------------------------------------------------------------ asset types and roles


class CatalogueRoleOut(BaseModel):
    code: str
    name: str
    quantity: str
    unit: str
    description: str
    retired: bool
    types: list[str] = Field(description="equipment types that use the role")


class UnitOut(BaseModel):
    symbol: str
    name: str
    takes_zones: bool = Field(
        description="Whether a tag in this unit can carry vibration zone boundaries"
    )


class QuantityOut(BaseModel):
    code: str
    name: str
    units: list[UnitOut]


class IsoCodeOut(BaseModel):
    code: str
    name: str
    category: str


class IsoReferenceOut(BaseModel):
    equipment_classes: list[IsoCodeOut]
    failure_modes: list[IsoCodeOut]


def _role_out(view: RoleView) -> CatalogueRoleOut:
    return CatalogueRoleOut(
        code=view.code,
        name=view.name,
        quantity=view.quantity,
        unit=view.unit,
        description=view.description,
        retired=view.retired,
        types=list(view.types),
    )


@router.get(
    "/roles.csv",
    response_class=PlainTextResponse,
    summary="The roles of the equipment library, as CSV, for preparing tag files",
)
def get_roles_csv(request: Request, user: User) -> PlainTextResponse:
    with database_of(request).session() as session:
        body = export_role_catalogue(session)
    return PlainTextResponse(
        body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="role_catalogue.csv"'},
    )


@router.get("/roles", response_model=list[CatalogueRoleOut], summary="The role catalogue")
def get_roles(request: Request, user: User, retired: bool = False) -> list[CatalogueRoleOut]:
    with database_of(request).session() as session:
        return [_role_out(r) for r in list_roles(session, include_retired=retired)]


class SourceIn(BaseModel):
    code: str = Field(min_length=1, max_length=100, description="as the gateway sends it")
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


class SourceOut(BaseModel):
    code: str
    name: str
    description: str
    tags: int = Field(description="tags registered on the source")


@router.get("/gateway-sources", response_model=list[SourceOut], summary="Registered sources")
def get_sources(request: Request, user: User) -> list[SourceOut]:
    authorize(user.actor, Permission.REGISTRY, what="gateway sources")
    with database_of(request).session() as session:
        return [
            SourceOut(code=x.code, name=x.name, description=x.description, tags=x.tags)
            for x in list_sources(session)
        ]


@router.post(
    "/gateway-sources",
    status_code=201,
    response_model=SourceOut,
    summary="Register a gateway source",
)
def post_source(request: Request, user: User, body: SourceIn) -> SourceOut:
    authorize(user.actor, Permission.REGISTRY, what="gateway sources")
    try:
        with database_of(request).session() as session:
            view = register_source(
                session, user.actor, code=body.code, name=body.name, description=body.description
            )
    except RegistryError as error:
        raise _refused(error) from None
    return SourceOut(code=view.code, name=view.name, description=view.description, tags=view.tags)


@router.get("/units", response_model=list[QuantityOut], summary="Quantities and their units")
def get_units(user: User) -> list[QuantityOut]:
    return [
        QuantityOut(
            code=q.code,
            name=q.name,
            units=[
                UnitOut(symbol=u.symbol, name=u.name, takes_zones=takes_zones(u))
                for u in units_of(q.code)
            ],
        )
        for q in QUANTITIES
    ]


@router.get(
    "/reference/iso14224",
    response_model=IsoReferenceOut,
    summary="ISO 14224 equipment classes and failure-mode codes",
)
def get_iso_reference(user: User) -> IsoReferenceOut:
    def out(c: IsoCode) -> IsoCodeOut:
        return IsoCodeOut(code=c.code, name=c.name, category=c.category)

    return IsoReferenceOut(
        equipment_classes=[out(c) for c in iso_equipment_classes()],
        failure_modes=[out(m) for m in iso_failure_modes()],
    )


def _type_out(request: Request, user: SignedIn, code: str) -> AssetTypeOut:
    return next(t for t in get_asset_types(request, user) if t.code == code)


# ------------------------------------------------------------------ unmapped tags


class UnmappedOut(BaseModel):
    source: str
    source_name: str
    first_seen: str
    last_seen: str
    count: int


@router.get("/unmapped-tags", response_model=Page[UnmappedOut], summary="FR-ING-06")
def get_unmapped(
    request: Request,
    user: User,
    source: str | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 500,
) -> Page[UnmappedOut]:
    authorize(user.actor, Permission.REGISTRY, what="unregistered tags")
    with database_of(request).session() as session:
        rows = list_unmapped_tags(session, source)
    items, next_cursor = page(rows, lambda r: [r.source, r.source_name], cursor, limit)
    return Page[UnmappedOut](
        items=[
            UnmappedOut(
                source=r.source,
                source_name=r.source_name,
                first_seen=r.first_seen.isoformat(),
                last_seen=r.last_seen.isoformat(),
                count=r.count,
            )
            for r in items
        ],
        next_cursor=next_cursor,
    )


class CoverageOut(BaseModel):
    tag_id: int
    first_ts: str
    last_ts: str
    samples: int
    gaps: int = Field(description="gaps longer than an hour with no sample")


@router.get(
    "/tags/coverage",
    response_model=list[CoverageOut],
    summary="Stored data per tag: first and last sample and count",
)
def get_tag_coverage(request: Request, user: User) -> list[CoverageOut]:
    with database_of(request).session() as session:
        rows = tag_coverage(session, session.scalars(tags_within(visible_scopes(user))).all())
    return [
        CoverageOut(
            tag_id=r.tag_id,
            first_ts=r.first_ts.isoformat(),
            last_ts=r.last_ts.isoformat(),
            samples=r.samples,
            gaps=r.gaps,
        )
        for r in rows
    ]


class TrendOut(BaseModel):
    ts: list[str]
    mean: list[float]


@router.get(
    "/tags/{tag_id}/trend",
    response_model=TrendOut,
    summary="A tag's stored values as hourly (or coarser) means, for period charts",
)
def get_tag_trend(
    request: Request,
    user: User,
    tag_id: int,
    start: datetime,
    end: datetime,
    points: Annotated[int, Query(ge=10, le=2000)] = 400,
) -> TrendOut:
    start, end = utc(start, "start"), utc(end, "end")
    if end <= start:
        raise ProblemError(400, "invalid_period", "The period ends before it starts")
    with database_of(request).session() as session:
        query = tags_within(visible_scopes(user))
        if session.scalar(query.where(query.selected_columns[0] == tag_id)) is None:
            raise not_found("Tag")
        rows = tag_trend(session, tag_id, start, end, points)
    return TrendOut(ts=[t.isoformat() for t, _ in rows], mean=[v for _, v in rows])


@router.post(
    "/unmapped-tags/promote",
    status_code=201,
    response_model=TagOut,
    summary="Register an unmapped tag (UC-03 2a)",
)
def post_promote(request: Request, user: User, body: TagIn) -> TagOut:
    try:
        with database_of(request).session() as session:
            spec = _spec(body)
            promote_unmapped_tag(session, user.actor, spec, role_code=body.role)
            tag = find_tag(session, body.source, body.source_name)
            assert tag is not None
            return _tag_by_id(session, tag.id)
    except RegistryError as error:
        raise _refused(error) from None


# ------------------------------------------------------------------ editing and retiring


def _known_type(request: Request, user: SignedIn, type_id: int) -> AssetTypeOut:
    """The type a change is aimed at; permission is checked first, so a user who may not
    change types learns nothing about which ones exist."""
    authorize(user.actor, Permission.REGISTRY, what="asset types")
    found = next((t for t in get_asset_types(request, user) if t.id == type_id), None)
    if found is None:
        raise not_found("Asset type")
    return found


@router.post(
    "/asset-types/{type_id}/retire", response_model=AssetTypeOut, summary="Retire an asset type"
)
def retire_asset_type(request: Request, user: User, type_id: int) -> AssetTypeOut:
    return _type_retired(request, user, type_id, retired=True)


@router.post(
    "/asset-types/{type_id}/restore",
    response_model=AssetTypeOut,
    summary="Restore a retired asset type",
)
def restore_asset_type(request: Request, user: User, type_id: int) -> AssetTypeOut:
    return _type_retired(request, user, type_id, retired=False)


def _type_retired(request: Request, user: SignedIn, type_id: int, *, retired: bool) -> AssetTypeOut:
    current = _known_type(request, user, type_id)
    try:
        with database_of(request).session() as session:
            set_type_retired(session, user.actor, current.code, retired)
    except RegistryError as error:
        raise _refused(error) from None
    return _type_out(request, user, current.code)


@router.post("/roles/{code}/retire", response_model=CatalogueRoleOut, summary="Retire a role")
def retire_role(request: Request, user: User, code: str) -> CatalogueRoleOut:
    return _role_retired(request, user, code, retired=True)


@router.post(
    "/roles/{code}/restore", response_model=CatalogueRoleOut, summary="Restore a retired role"
)
def restore_role(request: Request, user: User, code: str) -> CatalogueRoleOut:
    return _role_retired(request, user, code, retired=False)


def _role_retired(
    request: Request, user: SignedIn, code: str, *, retired: bool
) -> CatalogueRoleOut:
    try:
        with database_of(request).session() as session:
            view = set_role_retired(session, user.actor, code, retired)
    except RegistryError as error:
        raise _refused(error) from None
    return _role_out(view)


class SourcePatch(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


@router.patch(
    "/gateway-sources/{code}", response_model=SourceOut, summary="Change a gateway source"
)
def patch_source(request: Request, user: User, code: str, body: SourcePatch) -> SourceOut:
    try:
        with database_of(request).session() as session:
            view = update_source(
                session, user.actor, code, name=body.name, description=body.description
            )
    except RegistryError as error:
        raise _refused(error) from None
    return SourceOut(code=view.code, name=view.name, description=view.description, tags=view.tags)


@router.delete("/gateway-sources/{code}", status_code=204, summary="Delete a source no tag names")
def delete_gateway_source(request: Request, user: User, code: str) -> Response:
    try:
        with database_of(request).session() as session:
            delete_source(session, user.actor, code)
    except RegistryError as error:
        raise _refused(error) from None
    return Response(status_code=204)
