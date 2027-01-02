"""Registry application services (UC-03, FR-REG-01 to -04, FR-AUD-01).

Every write takes the caller's session (one transaction) and an Actor, and writes an
audit entry in the same transaction. Reads return frozen views, never ORM objects, so
other modules cannot depend on the registry's tables.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from pmp.core import Actor, Permission, audit_change, authorize
from pmp.registry.domain import (
    CONSEQUENCES,
    NO_BASIS,
    NO_ZONES,
    AssetLevel,
    Consequence,
    Criticality,
    CriticalityBasis,
    InUseError,
    RegistryError,
    TagSpec,
    VibrationZones,
    check_code,
    check_criticality,
    check_criticality_reason,
    check_description,
    check_name,
    check_parent_level,
    check_role_code,
    is_descendant_path,
)
from pmp.registry.models import (
    Asset,
    AssetType,
    GatewaySource,
    Role,
    Tag,
    TagRoleMap,
    TypeRole,
)
from pmp.registry.reference import require_iso_class
from pmp.registry.units import (
    find_unit,
    measures,
    require_quantity,
    require_unit,
    takes_zones,
)


class Change(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class TagGuard:
    """What the modules above the registry know about a tag: which models in service use
    it, and what to do when its values come to mean something else, with the reason (a new
    unit, another way to calculate them). The modelling module installs it
    (it depends on the registry, not the other way round), so every route that changes a
    tag, from the screens, the API, a workbook import or the command line, is checked."""

    models_in_service: Callable[[Session, int], list[str]]  # "AG-101 / main v2" per model
    meaning_changed: Callable[[Session, Actor, int, str], None]


def _in_use(what: str, uses: list[str]) -> InUseError:
    shown = "; ".join(uses[:5]) + (f"; and {len(uses) - 5} more" if len(uses) > 5 else "")
    return InUseError(f"{what} is in use ({shown}); retire it instead, or remove those first", uses)


_tag_guard: TagGuard | None = None


def set_tag_guard(guard: TagGuard | None) -> None:
    global _tag_guard
    _tag_guard = guard


# The ingestion module says whether a tag has stored samples (it owns them).
HistoryCheck = Callable[[Session, int], bool]
_history_check: HistoryCheck | None = None


def set_history_check(check: HistoryCheck | None) -> None:
    global _history_check
    _history_check = check


# The source of the tags PMP calculates itself (pmp.calculated). It has no gateway: nothing
# sends to it, and no list of gateway sources names it.
CALCULATED_SOURCE = "PMP-calculated"

# Which calculated values are made from a tag, answered by the module that calculates them.
CalculationCheck = Callable[[Session, int], list[str]]
_calculation_check: CalculationCheck | None = None


def set_calculation_check(check: CalculationCheck | None) -> None:
    global _calculation_check
    _calculation_check = check


def _made_from(session: Session, tag_id: int) -> list[str]:
    return _calculation_check(session, tag_id) if _calculation_check else []


def is_calculated_source(source: str) -> bool:
    return source.strip().lower() == CALCULATED_SOURCE.lower()


def _has_history(session: Session, tag_id: int) -> bool:
    return _history_check(session, tag_id) if _history_check else False


def recalculated(session: Session, actor: Actor, tag_id: int) -> list[str]:
    """A calculated tag is calculated in another way from now on: the models in service
    that use it are asked to retrain. Returns their labels."""
    if _tag_guard is None:
        return []
    (tag,) = get_tags(session, [tag_id])
    _tag_guard.meaning_changed(
        session,
        actor,
        tag_id,
        f"{tag.source_name} is calculated in another way; retrain the model on its new values.",
    )
    return _models_using(session, tag_id)


def _models_using(session: Session, tag_id: int) -> list[str]:
    return _tag_guard.models_in_service(session, tag_id) if _tag_guard else []


# ------------------------------------------------------------------ inputs and views


@dataclass(frozen=True)
class AssetSpec:
    code: str
    name: str
    level: AssetLevel
    parent_code: str | None = None
    criticality: Criticality | None = None
    asset_type_code: str | None = None
    description: str = ""
    basis: CriticalityBasis = NO_BASIS
    criticality_reason: str | None = None  # needed for another class than the basis proposes


@dataclass(frozen=True)
class RoleSpec:
    code: str
    name: str
    unit: str = ""
    quantity: str = ""


@dataclass(frozen=True)
class SourceView:
    """A registered gateway source and how many tags it carries."""

    code: str
    name: str
    description: str
    tags: int


@dataclass(frozen=True)
class RoleView:
    """A catalogue role, with the equipment types that use it."""

    id: int
    code: str
    name: str
    quantity: str
    unit: str
    description: str
    retired: bool
    types: tuple[str, ...]


@dataclass(frozen=True)
class AssetView:
    id: int
    code: str
    name: str
    level: AssetLevel
    path: str
    parent_id: int | None
    criticality: Criticality | None
    asset_type_code: str | None
    description: str
    basis: CriticalityBasis = NO_BASIS
    criticality_reason: str | None = None

    @property
    def depth(self) -> int:
        return self.path.count(".") + 1


@dataclass(frozen=True)
class TagView:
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
    role_code: str | None
    asset_type_code: str | None = None
    alarm_lo: float | None = None
    alarm_hi: float | None = None
    trip_lo: float | None = None
    trip_hi: float | None = None
    zones: VibrationZones = NO_ZONES

    @property
    def takes_zones(self) -> bool:
        """Whether zone limits make sense: its role measures vibration or displacement."""
        unit = find_unit(self.unit)
        return self.role_code is not None and unit is not None and takes_zones(unit)

    @property
    def calculated(self) -> bool:
        return self.source == CALCULATED_SOURCE


@dataclass(frozen=True)
class AssetTypeView:
    id: int
    code: str
    name: str
    description: str
    roles: tuple[RoleSpec, ...]
    iso_class: str | None = None
    retired: bool = False


# ------------------------------------------------------------------ helpers


def _asset_snapshot(asset: Asset, type_code: str | None) -> dict[str, Any]:
    return {
        "code": asset.code,
        "name": asset.name,
        "level": AssetLevel(asset.level).label,
        "parent_id": asset.parent_id,
        "path": asset.path,
        "criticality": asset.criticality,
        **{c: getattr(asset, c) for c in CONSEQUENCES},
        "spare_installed": asset.spare_installed,
        "criticality_reason": asset.criticality_reason,
        "asset_type": type_code,
        "description": asset.description,
    }


def _tag_snapshot(tag: Tag, asset_code: str, role_code: str | None) -> dict[str, Any]:
    return {
        "source": tag.source,
        "source_name": tag.source_name,
        "asset": asset_code,
        "description": tag.description,
        "unit": tag.unit,
        "range_lo": tag.range_lo,
        "range_hi": tag.range_hi,
        "interval_s": tag.interval_s,
        "alarm_lo": tag.alarm_lo,
        "alarm_hi": tag.alarm_hi,
        "trip_lo": tag.trip_lo,
        "trip_hi": tag.trip_hi,
        "zone_ab": tag.zone_ab,
        "zone_bc": tag.zone_bc,
        "zone_cd": tag.zone_cd,
        "role": role_code,
    }


def _find_asset(session: Session, code: str) -> Asset | None:
    """Codes are unique regardless of case (G2): P-104C and p-104c are one asset."""
    return session.scalars(
        select(Asset).where(func.lower(Asset.code) == code.strip().lower())
    ).one_or_none()


def _same_spelling(what: str, given: str, stored: str) -> None:
    """A code written with other capitals than the stored one is refused, so one thing never
    appears under two spellings in files, screens and audit records."""
    if given.strip() != stored:
        raise RegistryError(f"{what} {given.strip()!r} exists as {stored!r}; use that spelling")


def _require_asset(session: Session, code: str) -> Asset:
    asset = _find_asset(session, code)
    if asset is None:
        raise RegistryError(f"Asset {code!r} does not exist")
    return asset


def _find_type(session: Session, code: str) -> AssetType | None:
    return session.scalars(
        select(AssetType).where(func.lower(AssetType.code) == code.strip().lower())
    ).one_or_none()


def _require_type(session: Session, code: str) -> AssetType:
    asset_type = _find_type(session, code)
    if asset_type is None:
        raise RegistryError(f"Asset type {code!r} does not exist")
    return asset_type


def _type_code(session: Session, type_id: int | None) -> str | None:
    if type_id is None:
        return None
    return session.get_one(AssetType, type_id).code


def _role_code_of_tag(session: Session, tag_id: int) -> str | None:
    return session.scalar(
        select(Role.code)
        .join(TypeRole, TypeRole.role_id == Role.id)
        .join(TagRoleMap, TagRoleMap.type_role_id == TypeRole.id)
        .where(TagRoleMap.tag_id == tag_id)
    )


def _consequence(value: str | None) -> Consequence | None:
    return Consequence(value) if value else None


def _asset_view(asset: Asset, type_code: str | None) -> AssetView:
    return AssetView(
        id=asset.id,
        code=asset.code,
        name=asset.name,
        level=AssetLevel(asset.level),
        path=asset.path,
        parent_id=asset.parent_id,
        criticality=Criticality(asset.criticality) if asset.criticality else None,
        asset_type_code=type_code,
        description=asset.description,
        basis=CriticalityBasis(
            _consequence(asset.safety),
            _consequence(asset.environment),
            _consequence(asset.production),
            _consequence(asset.repair_cost),
            asset.spare_installed,
        ),
        criticality_reason=asset.criticality_reason,
    )


def _one_view(session: Session, asset: Asset) -> AssetView:
    return _asset_view(asset, _type_code(session, asset.asset_type_id))


def _tag_views(session: Session, *where: ColumnElement[bool]) -> list[TagView]:
    """Views of many tags from one query, in order of source and name. Scoring reads thousands
    in each cycle, so no ORM objects are built for them."""
    rows = session.execute(
        select(
            Tag.id,
            Tag.source,
            Tag.source_name,
            Tag.asset_id,
            Asset.code,
            Tag.description,
            Tag.unit,
            Tag.range_lo,
            Tag.range_hi,
            Tag.interval_s,
            Role.code,
            AssetType.code,
            Tag.alarm_lo,
            Tag.alarm_hi,
            Tag.trip_lo,
            Tag.trip_hi,
            Tag.zone_ab,
            Tag.zone_bc,
            Tag.zone_cd,
        )
        .join(Asset, Asset.id == Tag.asset_id)
        .outerjoin(AssetType, AssetType.id == Asset.asset_type_id)
        .outerjoin(TagRoleMap, TagRoleMap.tag_id == Tag.id)
        .outerjoin(TypeRole, TypeRole.id == TagRoleMap.type_role_id)
        .outerjoin(Role, Role.id == TypeRole.role_id)
        .where(*where)
        .order_by(Tag.source, Tag.source_name)
    )
    return [
        TagView(
            id=tag_id,
            source=source,
            source_name=source_name,
            asset_id=asset_id,
            asset_code=asset_code,
            description=description,
            unit=unit,
            range_lo=range_lo,
            range_hi=range_hi,
            interval_s=interval_s,
            role_code=role_code,
            asset_type_code=type_code,
            alarm_lo=alarm_lo,
            alarm_hi=alarm_hi,
            trip_lo=trip_lo,
            trip_hi=trip_hi,
            zones=VibrationZones(ab, bc, cd) if ab or bc or cd else NO_ZONES,
        )
        for (
            tag_id,
            source,
            source_name,
            asset_id,
            asset_code,
            description,
            unit,
            range_lo,
            range_hi,
            interval_s,
            role_code,
            type_code,
            alarm_lo,
            alarm_hi,
            trip_lo,
            trip_hi,
            ab,
            bc,
            cd,
        ) in rows.tuples()
    ]


def _tag_view(session: Session, tag: Tag) -> TagView:
    asset = session.get_one(Asset, tag.asset_id)
    return TagView(
        id=tag.id,
        source=tag.source,
        source_name=tag.source_name,
        asset_id=tag.asset_id,
        asset_code=asset.code,
        description=tag.description,
        unit=tag.unit,
        range_lo=tag.range_lo,
        range_hi=tag.range_hi,
        interval_s=tag.interval_s,
        role_code=_role_code_of_tag(session, tag.id),
        asset_type_code=_type_code(session, asset.asset_type_id),
        alarm_lo=tag.alarm_lo,
        alarm_hi=tag.alarm_hi,
        trip_lo=tag.trip_lo,
        trip_hi=tag.trip_hi,
        zones=VibrationZones(tag.zone_ab, tag.zone_bc, tag.zone_cd),
    )


# ------------------------------------------------------------------ asset types and roles


def upsert_asset_type(
    session: Session,
    actor: Actor,
    *,
    code: str,
    name: str,
    description: str = "",
    iso_class: str | None = None,
) -> Change:
    """Create or update an equipment type. Only the equipment library's sync calls this
    (data governance G14). `iso_class` is its ISO 14224 equipment class (PHI-001 §5.2);
    None leaves an existing type's class as it is."""
    authorize(actor, Permission.REGISTRY, what="asset types")
    code = check_code(code, "Asset type code")
    name = check_name(name, "Asset type name")
    description = check_description(description)
    iso = require_iso_class(iso_class)
    existing = _find_type(session, code)
    if existing is not None:
        _same_spelling("Equipment type", code, existing.code)
    if existing is None:
        asset_type = AssetType(code=code, name=name, description=description, iso_class=iso)
        session.add(asset_type)
        session.flush()
        audit_change(
            session,
            actor,
            entity="asset_type",
            entity_id=asset_type.id,
            action="create",
            after={"code": code, "name": name, "description": description, "iso_class": iso},
        )
        return Change.CREATED
    iso = iso if iso_class is not None else existing.iso_class
    before = {
        "code": existing.code,
        "name": existing.name,
        "description": existing.description,
        "iso_class": existing.iso_class,
    }
    after = {"code": code, "name": name, "description": description, "iso_class": iso}
    if before == after:
        return Change.UNCHANGED
    existing.name, existing.description, existing.iso_class = name, description, iso
    audit_change(
        session,
        actor,
        entity="asset_type",
        entity_id=existing.id,
        action="update",
        before=before,
        after=after,
    )
    return Change.UPDATED


def _role_view(session: Session, role: Role) -> RoleView:
    return _role_views(session, [role])[0]


def _role_views(session: Session, roles: Sequence[Role]) -> list[RoleView]:
    """With the types that have them, in one query for all of them."""
    types: dict[int, list[str]] = {r.id: [] for r in roles}
    for role_id, code in session.execute(
        select(TypeRole.role_id, AssetType.code)
        .join(AssetType, TypeRole.asset_type_id == AssetType.id)
        .where(TypeRole.role_id.in_(types))
        .order_by(AssetType.code)
    ):
        types[role_id].append(code)
    return [
        RoleView(
            id=role.id,
            code=role.code,
            name=role.name,
            quantity=role.quantity,
            unit=role.unit,
            description=role.description,
            retired=role.retired_at is not None,
            types=tuple(types[role.id]),
        )
        for role in roles
    ]


def _find_role(session: Session, code: str) -> Role | None:
    return session.scalars(select(Role).where(Role.code == code.strip().lower())).one_or_none()


def list_roles(session: Session, *, include_retired: bool = False) -> list[RoleView]:
    """The role catalogue, by code."""
    query = select(Role).order_by(Role.code)
    if not include_retired:
        query = query.where(Role.retired_at.is_(None))
    return _role_views(session, session.scalars(query).all())


def get_role(session: Session, code: str) -> RoleView:
    role = _find_role(session, code)
    if role is None:
        raise RegistryError(f"Role {code!r} is not in the role catalogue")
    return _role_view(session, role)


def create_role(
    session: Session,
    actor: Actor,
    *,
    code: str,
    name: str,
    quantity: str,
    unit: str,
    description: str = "",
) -> RoleView:
    """Add a role to the catalogue. Only the equipment library's sync calls this (data
    governance G14). Its code is what failure modes, templates and rules refer to; its
    quantity decides which units its tags may use."""
    authorize(actor, Permission.REGISTRY, what="the role catalogue")
    code = check_role_code(code)
    name = check_name(name, "Role name")
    quantity = require_quantity(quantity)
    found = require_unit(unit, "Default unit")
    description = check_description(description)
    if not measures(found, quantity):
        raise RegistryError(f"{found.symbol} does not measure {quantity.replace('_', ' ')}")
    if _find_role(session, code) is not None:
        raise RegistryError(f"Role {code!r} is already in the catalogue")
    role = Role(code=code, name=name, quantity=quantity, unit=found.symbol, description=description)
    session.add(role)
    session.flush()
    audit_change(
        session,
        actor,
        entity="role",
        entity_id=role.id,
        action="create",
        after={"code": code, "name": name, "quantity": quantity, "unit": found.symbol},
    )
    return _role_view(session, role)


def _catalogue_role(session: Session, actor: Actor, spec: RoleSpec) -> Role:
    """The catalogue role a registry file or older client names by code, name and unit: the
    existing one when its quantity matches the unit given, or a new one."""
    code = check_role_code(spec.code)
    existing = _find_role(session, code)
    unit = find_unit(spec.unit) if spec.unit.strip() else None
    if existing is not None:
        if unit is not None and not measures(unit, existing.quantity):
            raise RegistryError(
                f"Role {code!r} measures {existing.quantity.replace('_', ' ')} "
                f"({existing.unit}); {unit.symbol} is "
                f"{unit.quantity.replace('_', ' ')}. Use another role code for this "
                "measurement."
            )
        return existing
    if unit is None:
        require_unit(spec.unit, f"Unit of new role {code!r}")
    assert unit is not None
    view = create_role(
        session,
        actor,
        code=code,
        name=spec.name,
        quantity=unit.quantity,
        unit=unit.symbol,
    )
    return session.get_one(Role, view.id)


def _update_catalogue_role(session: Session, actor: Actor, role: Role, spec: RoleSpec) -> bool:
    """Take a newer name, or another default unit of the same quantity, from an import.
    The code and the quantity never change here. Returns whether anything changed."""
    name = spec.name.strip() or role.name
    unit = find_unit(spec.unit) if spec.unit.strip() else None
    symbol = unit.symbol if unit is not None and measures(unit, role.quantity) else role.unit
    if (name, symbol) == (role.name, role.unit):
        return False
    before = {"name": role.name, "unit": role.unit}
    role.name, role.unit = check_name(name, "Role name"), symbol
    session.flush()
    audit_change(
        session,
        actor,
        entity="role",
        entity_id=role.id,
        action="update",
        before=before,
        after={"name": role.name, "unit": role.unit},
    )
    return True


def upsert_role(session: Session, actor: Actor, type_code: str, role: RoleSpec) -> Change:
    """Give an equipment type a catalogue role (adding it to the catalogue first when the
    code is new). Returns CREATED when the type gains the role, UNCHANGED when it has it."""
    authorize(actor, Permission.REGISTRY, what="asset-type roles")
    asset_type = _require_type(session, type_code)
    catalogue = _catalogue_role(session, actor, role)
    renamed = _update_catalogue_role(session, actor, catalogue, role)
    existing = session.scalars(
        select(TypeRole).where(
            TypeRole.asset_type_id == asset_type.id, TypeRole.role_id == catalogue.id
        )
    ).one_or_none()
    if existing is not None:
        return Change.UPDATED if renamed else Change.UNCHANGED
    link = TypeRole(asset_type_id=asset_type.id, role_id=catalogue.id)
    session.add(link)
    session.flush()
    audit_change(
        session,
        actor,
        entity="type_role",
        entity_id=link.id,
        action="create",
        after={"asset_type": asset_type.code, "role": catalogue.code},
    )
    return Change.CREATED


def get_asset_type(session: Session, code: str) -> AssetTypeView:
    return _type_views(session, [_require_type(session, code)])[0]


def list_asset_types(session: Session) -> list[AssetTypeView]:
    return _type_views(session, session.scalars(select(AssetType).order_by(AssetType.code)).all())


def _type_views(session: Session, types: Sequence[AssetType]) -> list[AssetTypeView]:
    """With their roles, in one query for all of them: every page reads the types."""
    roles: dict[int, list[RoleSpec]] = {t.id: [] for t in types}
    for type_id, role in session.execute(
        select(TypeRole.asset_type_id, Role)
        .join(Role, TypeRole.role_id == Role.id)
        .where(TypeRole.asset_type_id.in_(roles))
        .order_by(Role.code)
    ):
        roles[type_id].append(RoleSpec(role.code, role.name, role.unit, role.quantity))
    return [
        AssetTypeView(
            id=t.id,
            code=t.code,
            name=t.name,
            description=t.description,
            roles=tuple(roles[t.id]),
            iso_class=t.iso_class,
            retired=t.retired_at is not None,
        )
        for t in types
    ]


# ------------------------------------------------------------------ assets


def upsert_asset(session: Session, actor: Actor, spec: AssetSpec) -> Change:
    """Create an asset, or update it (including moving it) if the code already exists."""
    code = check_code(spec.code, "Asset code")
    name = check_name(spec.name, "Asset name")
    check_criticality(spec.level, spec.criticality)
    reason = check_criticality_reason(spec.criticality, spec.basis, spec.criticality_reason)
    parent = _require_asset(session, spec.parent_code) if spec.parent_code else None
    existing_asset = _find_asset(session, code)
    authorize(actor, Permission.REGISTRY, parent.path if parent else None, what=f"asset {code}")
    if existing_asset is not None:  # moving or changing it also needs rights where it is
        authorize(actor, Permission.REGISTRY, existing_asset.path, what=f"asset {code}")
    check_parent_level(spec.level, AssetLevel(parent.level) if parent else None)
    new_type = _require_type(session, spec.asset_type_code) if spec.asset_type_code else None
    type_id = new_type.id if new_type else None
    current_type = existing_asset.asset_type_id if existing_asset is not None else None
    if new_type is not None and new_type.retired_at is not None and new_type.id != current_type:
        raise RegistryError(f"Equipment type {new_type.code!r} is retired; choose a current type")
    values: dict[str, Any] = {
        "name": name,
        "asset_type_id": type_id,
        "criticality": spec.criticality.value if spec.criticality else None,
        **{c: v.value if v else None for c, v in spec.basis.consequences.items()},
        "spare_installed": spec.basis.spare_installed,
        "criticality_reason": reason,
        "description": check_description(spec.description),
    }

    existing = _find_asset(session, code)
    if existing is not None:
        _same_spelling("Asset", code, existing.code)
    if existing is None:
        new_id = session.scalar(text("SELECT nextval(pg_get_serial_sequence('asset', 'id'))"))
        assert new_id is not None
        asset = Asset(
            id=new_id,
            parent_id=parent.id if parent else None,
            code=code,
            level=int(spec.level),
            path=f"{parent.path}.{new_id}" if parent else str(new_id),
            **values,
        )
        session.add(asset)
        session.flush()
        audit_change(
            session,
            actor,
            entity="asset",
            entity_id=asset.id,
            action="create",
            after=_asset_snapshot(asset, spec.asset_type_code),
        )
        return Change.CREATED

    if existing.level != int(spec.level):
        raise RegistryError(
            f"Asset {code!r} is a {AssetLevel(existing.level).label}; its level cannot change"
        )
    changed = False
    if (existing.parent_id or None) != (parent.id if parent else None):
        move_asset(session, actor, code, spec.parent_code)
        session.refresh(existing)
        changed = True
    if existing.asset_type_id != type_id:
        mapped = session.scalar(
            select(func.count()).select_from(TagRoleMap).where(TagRoleMap.asset_id == existing.id)
        )
        if mapped:
            old_type = _type_code(session, existing.asset_type_id)
            raise RegistryError(
                f"{code} has {mapped} tag{'s' if mapped != 1 else ''} mapped to roles of "
                f"{old_type!r}; remove those mappings before changing its type"
            )
    before = _asset_snapshot(existing, _type_code(session, existing.asset_type_id))
    for column, value in values.items():
        setattr(existing, column, value)
    after = _asset_snapshot(existing, spec.asset_type_code)
    if before != after:
        session.flush()
        audit_change(
            session,
            actor,
            entity="asset",
            entity_id=existing.id,
            action="update",
            before=before,
            after=after,
        )
        changed = True
    return Change.UPDATED if changed else Change.UNCHANGED


def move_asset(session: Session, actor: Actor, code: str, new_parent_code: str | None) -> None:
    """Move an asset and its whole subtree under a new parent (or to the top)."""
    asset = _require_asset(session, code)
    new_parent = _require_asset(session, new_parent_code) if new_parent_code else None
    authorize(actor, Permission.REGISTRY, asset.path, what=f"asset {code}")
    authorize(
        actor, Permission.REGISTRY, new_parent.path if new_parent else None, what=f"asset {code}"
    )
    if new_parent is not None and is_descendant_path(new_parent.path, asset.path):
        raise RegistryError(
            f"Cannot move {code!r} under {new_parent.code!r}: that is the asset itself "
            "or one of its descendants"
        )
    check_parent_level(
        AssetLevel(asset.level), AssetLevel(new_parent.level) if new_parent else None
    )
    if asset.parent_id == (new_parent.id if new_parent else None):
        return

    old_path = asset.path
    new_path = f"{new_parent.path}.{asset.id}" if new_parent else str(asset.id)
    before = {"parent_id": asset.parent_id, "path": old_path}
    session.flush()
    session.execute(
        text(
            "UPDATE asset"
            " SET path = CAST(:new AS ltree) || subpath(path, nlevel(CAST(:old AS ltree))),"
            " updated_at = now()"
            " WHERE path <@ CAST(:old AS ltree) AND path <> CAST(:old AS ltree)"
        ),
        {"new": new_path, "old": old_path},
    )
    session.execute(
        text(
            "UPDATE asset SET path = CAST(:new AS ltree), parent_id = :parent, updated_at = now()"
            " WHERE id = :id"
        ),
        {"new": new_path, "parent": new_parent.id if new_parent else None, "id": asset.id},
    )
    session.expire_all()
    audit_change(
        session,
        actor,
        entity="asset",
        entity_id=asset.id,
        action="move",
        before=before,
        after={"parent_id": new_parent.id if new_parent else None, "path": new_path},
    )


def get_asset(session: Session, code: str) -> AssetView:
    return _one_view(session, _require_asset(session, code))


def get_asset_by_id(session: Session, asset_id: int) -> AssetView:
    asset = session.get(Asset, asset_id)
    if asset is None:
        raise RegistryError(f"Asset {asset_id} does not exist")
    return _one_view(session, asset)


def asset_codes(session: Session, asset_ids: Iterable[int]) -> dict[int, str]:
    """Asset codes by ID, in one query (for lists of models and versions)."""
    ids = set(asset_ids)
    if not ids:
        return {}
    rows = session.execute(select(Asset.id, Asset.code).where(Asset.id.in_(ids))).all()
    return {row.id: row.code for row in rows}


def asset_criticalities(session: Session, asset_ids: Iterable[int]) -> dict[int, Criticality]:
    """By ID, in one query; an asset without a class counts as C (decision 4.2)."""
    ids = set(asset_ids)
    rows = session.execute(select(Asset.id, Asset.criticality).where(Asset.id.in_(ids))).all()
    return {id_: Criticality(value) if value else Criticality.C for id_, value in rows}


@dataclass(frozen=True)
class AssetPlace:
    id: int
    code: str
    path: str


def asset_places(session: Session, asset_ids: Iterable[int]) -> dict[int, AssetPlace]:
    """Code and path of assets by ID, in one query (for lists); unknown IDs are left out."""
    ids = list(set(asset_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(Asset.id, Asset.code, Asset.path).where(Asset.id == func.any(ids))
    ).all()
    return {r.id: AssetPlace(r.id, r.code, r.path) for r in rows}


def assets_within(scopes: Collection[int] | None, *under: int) -> Select[int]:
    """A query of the assets at or beneath one of `scopes` (None: all), and at or beneath
    each of `under`. For filters in SQL: `Row.asset_id.in_(assets_within(...))`."""
    query = select(Asset.id)
    limits: list[Collection[int]] = [] if scopes is None else [scopes]
    for tops in [*limits, *([u] for u in under)]:
        top = aliased(Asset)
        query = query.where(
            select(top.id).where(top.id.in_(tops), Asset.path.op("<@")(top.path)).exists()
        )
    return query


def tags_within(
    scopes: Collection[int] | None, *under: int, asset_id: int | None = None
) -> Select[int]:
    """A query of the tags on `assets_within` (or, of those, on `asset_id` itself only)."""
    query = select(Tag.id)
    if scopes is not None or under:
        query = query.where(Tag.asset_id.in_(assets_within(scopes, *under)))
    return query if asset_id is None else query.where(Tag.asset_id == asset_id)


def assets_named(text: str) -> Select[int]:
    """A query of the assets whose code contains `text`, in any case."""
    return select(Asset.id).where(Asset.code.icontains(text, autoescape=True))


def find_asset(session: Session, code: str) -> AssetView | None:
    asset = _find_asset(session, code)
    return _one_view(session, asset) if asset else None


def list_subtree(session: Session, code: str | None = None) -> list[AssetView]:
    """The asset and everything under it, in tree order (all assets if code is None)."""
    query = select(Asset)
    if code is not None:
        root = _require_asset(session, code)
        query = query.where(text("path <@ CAST(:root AS ltree)").bindparams(root=root.path))
    assets = session.scalars(query.order_by(Asset.path)).all()
    type_ids = {a.asset_type_id for a in assets if a.asset_type_id is not None}
    codes: dict[int, str] = {}
    if type_ids:
        rows = session.execute(
            select(AssetType.id, AssetType.code).where(AssetType.id.in_(type_ids))
        ).all()
        codes = {row.id: row.code for row in rows}
    return [
        _asset_view(a, codes.get(a.asset_type_id) if a.asset_type_id is not None else None)
        for a in assets
    ]


def list_ancestors(session: Session, code: str) -> list[AssetView]:
    """Ancestors from the top down, excluding the asset itself."""
    asset = _require_asset(session, code)
    assets = session.scalars(
        select(Asset)
        .where(text("path @> CAST(:p AS ltree)").bindparams(p=asset.path))
        .where(Asset.id != asset.id)
        .order_by(func.nlevel(Asset.path))
    ).all()
    return [_one_view(session, a) for a in assets]


def count_assets(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Asset)) or 0


# ------------------------------------------------------------------ tags


def upsert_tag(
    session: Session,
    actor: Actor,
    spec: TagSpec,
    *,
    role_code: str | None = None,
    confirm_unit_change: bool = False,
    calculated: bool = False,
) -> Change:
    """Create or update a tag keyed on (source, source_name), and set its role if given.
    Only the module that calculates a tag's values creates it or changes what it measures
    (`calculated`).

    A tag used by a model in service cannot move to other equipment: the model would score
    a sensor that is no longer on its asset. A tag with stored history keeps its unit: the
    history was recorded in it, so a new unit is a new tag. Without history its unit can
    change, with `confirm_unit_change` when models in service use it; those models are then
    asked to retrain, and alarm, trip and zone limits not given anew are cleared, since they
    were written in the old unit. Zone limits are for a role that measures vibration; a tag
    that gets another role loses them."""
    spec = spec.validated()
    asset = _require_asset(session, spec.asset_code)
    authorize(actor, Permission.REGISTRY, asset.path, what=f"tags of {asset.code}")
    role: TypeRole | None = None
    if role_code:
        role = _resolve_role(session, asset, check_role_code(role_code))
    spec = _with_unit(session, spec, role)
    if calculated:  # no gateway registers this source, so the first calculated tag does
        session.execute(
            insert(GatewaySource)
            .values(code=CALCULATED_SOURCE, name="Calculated by PMP", description="")
            .on_conflict_do_nothing()
        )
    spec = replace(spec, source=_registered_source(session, spec.source))

    tag = _find_tag_row(session, spec.source, spec.source_name)
    if tag is not None:
        _same_spelling("Tag", spec.source_name, tag.source_name)
    if spec.source == CALCULATED_SOURCE and not calculated:
        _check_calculated(tag, asset, spec)
    spec = _with_zones(spec, role, tag)
    if tag is None:
        tag = Tag(
            source=spec.source,
            source_name=spec.source_name,
            asset_id=asset.id,
            description=spec.description,
            unit=spec.unit,
            range_lo=spec.range_lo,
            range_hi=spec.range_hi,
            interval_s=spec.interval_s,
            alarm_lo=spec.alarm_lo,
            alarm_hi=spec.alarm_hi,
            trip_lo=spec.trip_lo,
            trip_hi=spec.trip_hi,
            zone_ab=spec.zone_ab,
            zone_bc=spec.zone_bc,
            zone_cd=spec.zone_cd,
        )
        session.add(tag)
        session.flush()
        _set_role(session, tag, asset, role)
        audit_change(
            session,
            actor,
            entity="tag",
            entity_id=tag.id,
            action="create",
            after=_tag_snapshot(tag, asset.code, _code_of(session, role)),
        )
        return Change.CREATED

    old_asset = session.get_one(Asset, tag.asset_id)
    if old_asset.id != asset.id:  # moving a tag needs the right on both assets (ARC §9.2)
        authorize(actor, Permission.REGISTRY, old_asset.path, what=f"tags of {old_asset.code}")
    old_asset_code = old_asset.code
    unit_changes = tag.unit != spec.unit
    if unit_changes and _has_history(session, tag.id):
        raise RegistryError(
            f"{tag.source_name} has history stored in {tag.unit}, so its unit cannot change: "
            f"the stored values would read as {spec.unit}. Register a new tag for the "
            f"{spec.unit} signal and map it to the role instead"
        )
    if old_asset.id != asset.id or unit_changes:
        if made := _made_from(session, tag.id):
            raise RegistryError(
                f"{tag.source_name} is an input of {', '.join(made)}; choose another input "
                "there before changing its unit or equipment"
            )
        in_use = _models_using(session, tag.id)
        if in_use and old_asset.id != asset.id:
            raise RegistryError(
                f"{tag.source_name} is used by models in service ({', '.join(in_use)}); "
                "pause or retire them before moving the tag to other equipment"
            )
        if in_use and unit_changes and not confirm_unit_change:
            raise RegistryError(
                f"{tag.source_name} is used by models in service ({', '.join(in_use)}). "
                f"Changing its unit from {tag.unit} to {spec.unit} needs confirmation; "
                "those models are then asked to retrain"
            )
    before = _tag_snapshot(tag, old_asset_code, _role_code_of_tag(session, tag.id))
    old_unit = tag.unit
    tag.asset_id = asset.id
    tag.description = spec.description
    tag.unit = spec.unit
    tag.range_lo = spec.range_lo
    tag.range_hi = spec.range_hi
    tag.interval_s = spec.interval_s
    # Limits carried over unchanged across a unit change are in the old unit.
    tag.alarm_lo = None if unit_changes and spec.alarm_lo == tag.alarm_lo else spec.alarm_lo
    tag.alarm_hi = None if unit_changes and spec.alarm_hi == tag.alarm_hi else spec.alarm_hi
    tag.trip_lo = None if unit_changes and spec.trip_lo == tag.trip_lo else spec.trip_lo
    tag.trip_hi = None if unit_changes and spec.trip_hi == tag.trip_hi else spec.trip_hi
    tag.zone_ab = None if unit_changes and spec.zone_ab == tag.zone_ab else spec.zone_ab
    tag.zone_bc = None if unit_changes and spec.zone_bc == tag.zone_bc else spec.zone_bc
    tag.zone_cd = None if unit_changes and spec.zone_cd == tag.zone_cd else spec.zone_cd
    session.flush()
    if unit_changes and _tag_guard is not None:
        _tag_guard.meaning_changed(
            session,
            actor,
            tag.id,
            f"The unit of a sensor it uses changed from {old_unit or 'none'} to {spec.unit}; "
            "retrain the model on data in the new unit.",
        )
    _set_role(session, tag, asset, role)
    after = _tag_snapshot(tag, asset.code, _code_of(session, role))
    if before == after:
        return Change.UNCHANGED
    audit_change(
        session, actor, entity="tag", entity_id=tag.id, action="update", before=before, after=after
    )
    return Change.UPDATED


def _check_calculated(tag: Tag | None, asset: Asset, spec: TagSpec) -> None:
    if tag is None:
        raise RegistryError(
            f"{spec.source_name!r}: tags of {CALCULATED_SOURCE} are made by adding a "
            "calculated value, not by registering them"
        )
    if (tag.asset_id, tag.unit, tag.interval_s) != (asset.id, spec.unit, spec.interval_s):
        raise RegistryError(
            f"{tag.source_name} is calculated: its equipment, unit and interval come from "
            "its formula"
        )


def _code_of(session: Session, role: TypeRole | None) -> str | None:
    return session.get_one(Role, role.role_id).code if role is not None else None


def _with_zones(spec: TagSpec, role: TypeRole | None, stored: Tag | None) -> TagSpec:
    """The spec, its zone limits checked against what the tag measures. Limits the tag already
    had go with a role they no longer fit, instead of standing in the way of it."""
    given = (spec.zone_ab, spec.zone_bc, spec.zone_cd)
    if given == (None, None, None) or (role is not None and takes_zones(require_unit(spec.unit))):
        return spec
    if stored is not None and given == (stored.zone_ab, stored.zone_bc, stored.zone_cd):
        return replace(spec, zone_ab=None, zone_bc=None, zone_cd=None)
    raise RegistryError(
        f"Tag {spec.source_name!r} takes no zone limits: they are for a tag with a role that "
        "measures vibration or shaft displacement"
    )


@dataclass(frozen=True)
class TagLimits:
    """The limits of a tag that are checked every scoring cycle."""

    tag_id: int
    asset_id: int
    unit: str
    range_lo: float  # of the instrument
    range_hi: float
    alarm_lo: float | None
    alarm_hi: float | None
    zones: VibrationZones

    @property
    def span(self) -> float:
        return self.range_hi - self.range_lo


def tag_limits(session: Session, asset_ids: Collection[int]) -> list[TagLimits]:
    """The tags of these assets with an alarm limit or a limit of zone C or D."""
    rows = session.execute(
        select(
            Tag.id,
            Tag.asset_id,
            Tag.unit,
            Tag.range_lo,
            Tag.range_hi,
            Tag.alarm_lo,
            Tag.alarm_hi,
            Tag.zone_ab,
            Tag.zone_bc,
            Tag.zone_cd,
        )
        .where(
            Tag.asset_id.in_(asset_ids),
            func.num_nonnulls(Tag.alarm_lo, Tag.alarm_hi, Tag.zone_bc, Tag.zone_cd) > 0,
        )
        .order_by(Tag.id)
    ).all()
    return [
        TagLimits(tag_id, asset_id, unit, low, high, lo, hi, VibrationZones(ab, bc, cd))
        for tag_id, asset_id, unit, low, high, lo, hi, ab, bc, cd in rows
    ]


def _with_unit(session: Session, spec: TagSpec, role: TypeRole | None) -> TagSpec:
    """The tag's unit from the units list, written as its canonical symbol; a tag with a
    role must measure the role's quantity."""
    unit = require_unit(spec.unit, f"Unit of tag {spec.source_name!r}")
    if role is not None:
        catalogue = session.get_one(Role, role.role_id)
        if not measures(unit, catalogue.quantity):
            raise RegistryError(
                f"Tag {spec.source_name!r} is in {unit.symbol} "
                f"({unit.quantity.replace('_', ' ')}), but role {catalogue.code!r} measures "
                f"{catalogue.quantity.replace('_', ' ')} ({catalogue.unit})"
            )
    return replace(spec, unit=unit.symbol)


def _resolve_role(session: Session, asset: Asset, role_code: str) -> TypeRole:
    if asset.asset_type_id is None:
        raise RegistryError(
            f"Asset {asset.code!r} has no asset type, so its tags cannot be given roles"
        )
    role = session.scalars(
        select(TypeRole)
        .join(Role, TypeRole.role_id == Role.id)
        .where(TypeRole.asset_type_id == asset.asset_type_id, Role.code == role_code)
    ).one_or_none()
    if role is None:
        type_code = _type_code(session, asset.asset_type_id)
        raise RegistryError(f"Asset type {type_code!r} has no role {role_code!r}")
    return role


def remove_tag(session: Session, actor: Actor, tag_id: int, *, calculated: bool = False) -> None:
    """Take out a tag registered by mistake, which would count as a failed sensor for good.
    One with stored history or in a version of a model is part of the record and stays.
    `calculated`: the caller calculated the values itself and removes them with the tag."""
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise RegistryError(f"Tag {tag_id} does not exist")
    asset = session.get_one(Asset, tag.asset_id)
    authorize(actor, Permission.REGISTRY, asset.path, what=f"tags of {asset.code}")
    name = tag.source_name
    if made := _made_from(session, tag_id):
        raise RegistryError(f"{name} is an input of {', '.join(made)}, so it cannot be removed")
    if tag.source == CALCULATED_SOURCE and not calculated:
        raise RegistryError(f"{name} is calculated; remove the calculated value instead")
    if not calculated and _has_history(session, tag_id):
        raise RegistryError(f"{name} has stored history, so it cannot be removed")
    before = _tag_snapshot(tag, asset.code, _role_code_of_tag(session, tag_id))
    try:
        with session.begin_nested():
            session.delete(tag)
            session.flush()
    except IntegrityError:
        raise RegistryError(f"A model uses {name}, so it cannot be removed") from None
    audit_change(session, actor, entity="tag", entity_id=tag_id, action="delete", before=before)


def _set_role(session: Session, tag: Tag, asset: Asset, role: TypeRole | None) -> None:
    current = session.scalars(select(TagRoleMap).where(TagRoleMap.tag_id == tag.id)).one_or_none()
    if role is None:
        if current is not None:
            session.delete(current)
            session.flush()
        return
    if current is not None and current.type_role_id == role.id and current.asset_id == asset.id:
        return
    catalogue = session.get_one(Role, role.role_id)
    if catalogue.retired_at is not None:
        raise RegistryError(
            f"Role {catalogue.code!r} is retired at this site; a tag cannot be mapped to it"
        )
    holder = session.scalars(
        select(TagRoleMap).where(
            TagRoleMap.asset_id == asset.id, TagRoleMap.type_role_id == role.id
        )
    ).one_or_none()
    if holder is not None and holder.tag_id != tag.id:
        other = session.get_one(Tag, holder.tag_id)
        raise RegistryError(
            f"Role {session.get_one(Role, role.role_id).code!r} on asset {asset.code!r} is "
            "already filled by tag "
            f"{other.source_name!r}"
        )
    if current is not None:
        session.delete(current)
        session.flush()
    session.add(TagRoleMap(asset_id=asset.id, type_role_id=role.id, tag_id=tag.id))
    session.flush()


def source_key(code: str) -> str:
    """Letters and digits only, numbers without leading zeros: gw-site-a-01 and GW_SITE_A_1
    compare equal, so a near-miss spelling of a registered source is caught (G3)."""
    parts = re.findall(r"[a-z]+|[0-9]+", code.lower())
    return "".join(p.lstrip("0") or "0" if p.isdigit() else p for p in parts)


# ------------------------------------------------------------------ editing and retiring (G7, G8)


def _audit(
    session: Session,
    actor: Actor,
    entity: str,
    entity_id: int,
    action: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    audit_change(
        session,
        actor,
        entity=entity,
        entity_id=entity_id,
        action=action,
        before=before,
        after=after,
    )


def set_type_retired(session: Session, actor: Actor, code: str, retired: bool) -> AssetTypeView:
    """A retired type keeps its equipment, roles, failure modes and templates; it cannot be
    given to more equipment. Restoring it undoes that."""
    authorize(actor, Permission.REGISTRY, what="asset types")
    asset_type = _require_type(session, code)
    if (asset_type.retired_at is not None) != retired:
        asset_type.retired_at = func.now() if retired else None
        session.flush()
        _audit(session, actor, "asset_type", asset_type.id, "retire" if retired else "restore")
    session.refresh(asset_type)
    return get_asset_type(session, asset_type.code)


def _role_types(session: Session, role: Role) -> list[str]:
    return list(
        session.scalars(
            select(AssetType.code)
            .join(TypeRole, TypeRole.asset_type_id == AssetType.id)
            .where(TypeRole.role_id == role.id)
            .order_by(AssetType.code)
        ).all()
    )


def update_role(
    session: Session,
    actor: Actor,
    code: str,
    *,
    name: str | None = None,
    description: str | None = None,
    unit: str | None = None,
    new_code: str | None = None,
    quantity: str | None = None,
) -> RoleView:
    """Edit a catalogue role. Its name, description and default unit (of the same quantity)
    can always change. Its code and quantity can change only while no type uses it: failure
    modes, templates, rules and tags refer to them."""
    authorize(actor, Permission.REGISTRY, what="the role catalogue")
    role = _find_role(session, code)
    if role is None:
        raise RegistryError(f"Role {code!r} is not in the role catalogue")
    before = {
        "code": role.code,
        "name": role.name,
        "description": role.description,
        "quantity": role.quantity,
        "unit": role.unit,
    }
    types = _role_types(session, role)
    if new_code is not None and new_code.strip().lower() != role.code:
        if types:
            raise _in_use(f"Role {role.code!r}", [f"equipment type {t}" for t in types])
        target = check_role_code(new_code)
        if _find_role(session, target) is not None:
            raise RegistryError(f"Role {target!r} is already in the catalogue")
        role.code = target
    if quantity is not None and quantity != role.quantity:
        if types:
            raise _in_use(f"Role {role.code!r}", [f"equipment type {t}" for t in types])
        role.quantity = require_quantity(quantity)
        if unit is None:
            raise RegistryError("A new quantity needs a default unit of that quantity")
    if unit is not None:
        found = require_unit(unit, "Default unit")
        if not measures(found, role.quantity):
            raise RegistryError(
                f"{found.symbol} does not measure {role.quantity.replace('_', ' ')}"
            )
        role.unit = found.symbol
    if name is not None:
        role.name = check_name(name, "Role name")
    if description is not None:
        role.description = check_description(description)
    after = {
        "code": role.code,
        "name": role.name,
        "description": role.description,
        "quantity": role.quantity,
        "unit": role.unit,
    }
    if after != before:
        session.flush()
        _audit(session, actor, "role", role.id, "update", before=before, after=after)
    return _role_view(session, role)


def set_role_retired(session: Session, actor: Actor, code: str, retired: bool) -> RoleView:
    """A retired role stays on the types that have it, with its tags, failure modes and
    templates; no further tag can be mapped to it. Restoring it undoes that."""
    authorize(actor, Permission.REGISTRY, what="the role catalogue")
    role = _find_role(session, code)
    if role is None:
        raise RegistryError(f"Role {code!r} is not in the role catalogue")
    if (role.retired_at is not None) != retired:
        role.retired_at = func.now() if retired else None
        session.flush()
        _audit(session, actor, "role", role.id, "retire" if retired else "restore")
    session.refresh(role)
    return _role_view(session, role)


def update_source(
    session: Session, actor: Actor, code: str, *, name: str, description: str
) -> SourceView:
    """A gateway source's code is what its gateway sends; only its name and description
    change here."""
    authorize(actor, Permission.REGISTRY, what="gateway sources")
    row = session.scalars(
        select(GatewaySource).where(func.lower(GatewaySource.code) == code.strip().lower())
    ).one_or_none()
    if row is None or row.code == CALCULATED_SOURCE:
        raise RegistryError(f"Gateway source {code!r} is not registered")
    before = {"name": row.name, "description": row.description}
    row.name, row.description = check_name(name, "Source name"), check_description(description)
    after = {"name": row.name, "description": row.description}
    if after != before:
        session.flush()
        _audit(session, actor, "gateway_source", row.id, "update", before=before, after=after)
    tags = session.scalar(select(func.count()).select_from(Tag).where(Tag.source == row.code))
    return SourceView(row.code, row.name, row.description, int(tags or 0))


def delete_source(session: Session, actor: Actor, code: str) -> None:
    """Delete a gateway source no tag names."""
    authorize(actor, Permission.REGISTRY, what="gateway sources")
    row = session.scalars(
        select(GatewaySource).where(func.lower(GatewaySource.code) == code.strip().lower())
    ).one_or_none()
    if row is None or row.code == CALCULATED_SOURCE:
        raise RegistryError(f"Gateway source {code!r} is not registered")
    tags = session.scalar(select(func.count()).select_from(Tag).where(Tag.source == row.code))
    if tags:
        raise RegistryError(
            f"Gateway source {row.code!r} carries {tags} tags; it cannot be deleted"
        )
    before = {"code": row.code, "name": row.name}
    session.delete(row)
    session.flush()
    _audit(session, actor, "gateway_source", row.id, "delete", before=before)


def list_sources(session: Session) -> list[SourceView]:
    """The gateways and historians that send samples."""
    counts = dict(session.execute(select(Tag.source, func.count()).group_by(Tag.source)).all())
    return [
        SourceView(s.code, s.name, s.description, int(counts.get(s.code, 0)))
        for s in session.scalars(
            select(GatewaySource)
            .where(GatewaySource.code != CALCULATED_SOURCE)
            .order_by(GatewaySource.code)
        ).all()
    ]


def registered_sources(session: Session, codes: Sequence[str]) -> list[str]:
    """The registered spelling of each code. Raises RegistryError for one that is not registered,
    and for PMP's own, which takes no samples from outside."""
    known = {s.code.lower(): s.code for s in list_sources(session)}
    missing = [c for c in codes if c.strip().lower() not in known]
    if missing:
        raise RegistryError(f"Gateway source {', '.join(missing)} is not registered")
    return [known[c.strip().lower()] for c in codes]


def register_source(
    session: Session, actor: Actor, *, code: str, name: str, description: str = ""
) -> SourceView:
    """Register a gateway source. A code that matches a registered one apart from case,
    separators or leading zeros is refused: it is that source mistyped."""
    authorize(actor, Permission.REGISTRY, what="gateway sources")
    code = check_code(code, "Source code")
    name = check_name(name, "Source name")
    if source_key(code) == source_key(CALCULATED_SOURCE):
        raise RegistryError(f"Source code {code!r} is kept for the values PMP calculates")
    for other in session.scalars(select(GatewaySource)).all():
        if source_key(other.code) == source_key(code):
            raise RegistryError(
                f"Source {code!r} is already registered as {other.code!r}; use that code"
            )
    row = GatewaySource(code=code, name=name, description=check_description(description))
    session.add(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="gateway_source",
        entity_id=row.id,
        action="create",
        after={"code": code, "name": name, "description": row.description},
    )
    return SourceView(code, name, row.description, 0)


def _registered_source(session: Session, code: str) -> str:
    """The registered spelling of a tag's source; an unknown source is refused (G3)."""
    row = session.scalars(
        select(GatewaySource).where(func.lower(GatewaySource.code) == code.strip().lower())
    ).one_or_none()
    if row is None:
        raise RegistryError(
            f"Gateway source {code.strip()!r} is not registered; register it on Ingestion "
            "health (or in the registry file's sources sheet) first"
        )
    return row.code


def _find_tag_row(session: Session, source: str, source_name: str) -> Tag | None:
    """Tag names are unique per source regardless of case (G2), as historians treat them."""
    return session.scalars(
        select(Tag).where(
            func.lower(Tag.source) == source.strip().lower(),
            func.lower(Tag.source_name) == source_name.strip().lower(),
        )
    ).one_or_none()


def find_tag(session: Session, source: str, source_name: str) -> TagView | None:
    tag = _find_tag_row(session, source, source_name)
    return _tag_view(session, tag) if tag else None


def list_tags(session: Session, asset_code: str | None = None) -> list[TagView]:
    if asset_code is None:
        return _tag_views(session)
    return _tag_views(session, Tag.asset_id == _require_asset(session, asset_code).id)


def get_tags(session: Session, tag_ids: Iterable[int]) -> list[TagView]:
    """Tags by ID, ordered by source and name; unknown IDs are left out."""
    ids = list(set(tag_ids))
    return _tag_views(session, Tag.id == func.any(ids)) if ids else []


def tag_sources(session: Session, tag_ids: Iterable[int]) -> dict[int, str]:
    """The source each tag comes from."""
    rows = session.execute(select(Tag.id, Tag.source).where(Tag.id == func.any(list(tag_ids))))
    return dict(rows.tuples().all())


def role_gaps(session: Session, asset_code: str) -> Sequence[str]:
    """Roles of the asset's type that no tag fills yet (reported by templates, FR-REG-04)."""
    asset = _require_asset(session, asset_code)
    if asset.asset_type_id is None:
        return []
    filled = select(TagRoleMap.type_role_id).where(TagRoleMap.asset_id == asset.id)
    return session.scalars(
        select(Role.code)
        .join(TypeRole, TypeRole.role_id == Role.id)
        .where(TypeRole.asset_type_id == asset.asset_type_id, TypeRole.id.not_in(filled))
        .order_by(Role.code)
    ).all()


def resolve_tag_ids(session: Session, source: str, source_names: Iterable[str]) -> dict[str, int]:
    """Map a source's tag names to tag IDs in one query; unknown names are left out. Every
    sample from outside finds its tag here, so the calculated tags are never found."""
    names = list(set(source_names))
    if not names or is_calculated_source(source):
        return {}
    by_lower = {name.lower(): name for name in names}
    rows = session.execute(
        select(Tag.source_name, Tag.id).where(
            func.lower(Tag.source) == source.lower(),
            func.lower(Tag.source_name).in_(list(by_lower)),
        )
    )
    # Keyed by the names as given: a gateway that writes k101.ti1012.pv reaches K101.TI1012.PV.
    return {
        by_lower[str(name).lower()]: int(tag_id)
        for name, tag_id in rows
        if str(name).lower() in by_lower
    }
