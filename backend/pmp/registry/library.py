"""The equipment library (data governance G14): the equipment types and sensor roles PMP
ships with, in reference/library.json. Nobody adds to or changes them in a running system;
a new type or role arrives with a PMP release. `pmp migrate` copies the library into the
database, and that copy is the only way a type, a role or a type's role comes to exist.

A plant chooses from it: equipment is given a library type, and its tags are mapped to that
type's roles. A plant may retire a type or role it does not use; it cannot rename, edit or
delete one.

The file is checked whole before anything is written: every role measures a quantity in a
unit of the units list, every type has an ISO 14224 equipment class from the reference
list and lists roles the library defines, and no two roles or types look alike.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import Actor
from pmp.registry.domain import RegistryError, check_code, check_name, check_role_code
from pmp.registry.models import AssetType, Role, TypeRole
from pmp.registry.reference import require_iso_class
from pmp.registry.service import (
    RoleSpec,
    create_role,
    update_role,
    upsert_asset_type,
    upsert_role,
)
from pmp.registry.similarity import look_alikes
from pmp.registry.units import find_unit, measures, require_quantity

LIBRARY_FILE = Path(__file__).parent / "reference" / "library.json"
KIND, FORMAT = "pmp.equipment-library", 1


@dataclass(frozen=True)
class LibraryRole:
    code: str
    name: str
    quantity: str
    unit: str
    description: str


@dataclass(frozen=True)
class LibraryType:
    code: str
    name: str
    description: str
    iso_class: str
    roles: tuple[str, ...]


@dataclass(frozen=True)
class Library:
    release: str
    roles: tuple[LibraryRole, ...]
    types: tuple[LibraryType, ...]

    def role(self, code: str) -> LibraryRole | None:
        return next((r for r in self.roles if r.code == code), None)

    def type(self, code: str) -> LibraryType | None:
        return next((t for t in self.types if t.code == code), None)


def parse_library(raw: Any) -> Library:
    """A library from its JSON, every entry checked; the first problem is raised."""
    if not isinstance(raw, dict) or raw.get("kind") != KIND or raw.get("format") != FORMAT:
        raise RegistryError(f"Not an equipment library: expected kind {KIND!r}, format {FORMAT}")
    try:
        roles = tuple(_role(r) for r in raw["roles"])
        types = tuple(_type(t) for t in raw["types"])
        library = Library(str(raw["release"]), roles, types)
    except (KeyError, TypeError) as error:
        raise RegistryError(f"The equipment library is malformed: {error}") from None
    _check_whole(library)
    return library


def _role(raw: dict[str, Any]) -> LibraryRole:
    code = check_role_code(str(raw["code"]))
    quantity = require_quantity(str(raw["quantity"]))
    unit = find_unit(str(raw["unit"]))
    if unit is None or not measures(unit, quantity):
        raise RegistryError(f"Library role {code!r}: {raw['unit']!r} is not a unit of {quantity}")
    return LibraryRole(
        code,
        check_name(str(raw["name"]), "Role name"),
        quantity,
        unit.symbol,
        str(raw.get("description", "")),
    )


def _type(raw: dict[str, Any]) -> LibraryType:
    code = check_code(str(raw["code"]), "Asset type code")
    iso = require_iso_class(str(raw["iso_class"]))
    if iso is None:
        raise RegistryError(f"Library type {code!r} needs its ISO 14224 equipment class")
    return LibraryType(
        code,
        check_name(str(raw["name"]), "Asset type name"),
        str(raw.get("description", "")),
        iso,
        tuple(str(r) for r in raw["roles"]),
    )


def _check_whole(library: Library) -> None:
    for what, codes in (
        ("role", [r.code for r in library.roles]),
        ("type", [t.code for t in library.types]),
    ):
        seen = {c.lower() for c in codes}
        if len(seen) != len(codes):
            raise RegistryError(f"The equipment library lists a {what} code twice")
    known = {r.code for r in library.roles}
    for t in library.types:
        unknown = sorted(set(t.roles) - known)
        if unknown:
            raise RegistryError(f"Library type {t.code!r} lists undefined roles: {unknown}")
        if len(set(t.roles)) != len(t.roles):
            raise RegistryError(f"Library type {t.code!r} lists a role twice")
    for what, entries in (
        ("role", [(r.code, r.name) for r in library.roles]),
        ("type", [(t.code, t.name) for t in library.types]),
    ):
        for code, name in entries:
            alike = look_alikes(code, name, [e for e in entries if e[0] != code])
            if alike:
                raise RegistryError(
                    f"Library {what} {code!r} looks like {[c for c, _ in alike]}: one thing "
                    "must have one entry"
                )


@cache
def equipment_library() -> Library:
    """The library this PMP release ships."""
    return parse_library(json.loads(LIBRARY_FILE.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class SyncReport:
    release: str
    types_added: int
    roles_added: int
    type_roles_added: int


def sync_library(session: Session, library: Library | None = None) -> SyncReport:
    """Bring the database's types and roles to the library: add what is new, take the
    library's names, descriptions, units and ISO classes for what exists. Run by
    `pmp migrate`.

    Nothing outside the library may exist: a type, role or type role the database has and
    the library does not stops the sync, listed, before anything is written. So does a role
    whose quantity the library changed while types use it (InUseError)."""
    library = library or equipment_library()
    _require_nothing_outside(session, library)
    actor = Actor.system()
    roles_added = types_added = links_added = 0
    for role in library.roles:
        if session.scalars(select(Role.id).where(Role.code == role.code)).first() is None:
            create_role(
                session,
                actor,
                code=role.code,
                name=role.name,
                quantity=role.quantity,
                unit=role.unit,
                description=role.description,
            )
            roles_added += 1
        else:
            update_role(
                session,
                actor,
                role.code,
                name=role.name,
                description=role.description,
                quantity=role.quantity,
                unit=role.unit,
            )
    for kind in library.types:
        existed = session.scalars(select(AssetType.id).where(AssetType.code == kind.code)).first()
        upsert_asset_type(
            session,
            actor,
            code=kind.code,
            name=kind.name,
            description=kind.description,
            iso_class=kind.iso_class,
        )
        types_added += existed is None
        for code in kind.roles:
            links_added += upsert_role(session, actor, kind.code, RoleSpec(code, "")).value == (
                "created"
            )
    return SyncReport(library.release, types_added, roles_added, links_added)


def outside_library(session: Session, library: Library | None = None) -> list[str]:
    """The types, roles and type roles of the database that the library does not have."""
    library = library or equipment_library()
    roles = {r.code for r in library.roles}
    types = {t.code: set(t.roles) for t in library.types}
    outside = [f"role {c}" for c in session.scalars(select(Role.code)).all() if c not in roles]
    outside += [
        f"type {c}" for c in session.scalars(select(AssetType.code)).all() if c not in types
    ]
    outside += [
        f"role {r} on type {t}"
        for t, r in session.execute(
            select(AssetType.code, Role.code)
            .join(TypeRole, TypeRole.asset_type_id == AssetType.id)
            .join(Role, Role.id == TypeRole.role_id)
        ).all()
        if t in types and r not in types[t]
    ]
    return sorted(outside)


def _require_nothing_outside(session: Session, library: Library) -> None:
    outside = outside_library(session, library)
    if outside:
        raise RegistryError(
            f"The database holds what equipment library {library.release} does not: "
            + "; ".join(outside)
            + ". They were made before the library: a PMP release must add them to it before "
            "this database can be migrated."
        )
