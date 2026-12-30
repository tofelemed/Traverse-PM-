"""Equipment packs: an equipment type with everything built for it, as one file.

A pack carries an equipment-library type with its model templates, its failure modes and
its role-level data-quality rules, so a second site starts from a setup that works at the
first. The type and its roles are named, not created: both sites have them from the same
equipment library (G14), and a pack naming anything else is refused. Importing is all or
nothing and is previewed first: the report lists every item as created, updated or
unchanged, what an update changes, whom a change reaches at this site, and the problems
that would stop the import.

GET  /api/v1/equipment-packs/{asset_type}    export a type as a pack (JSON)
POST /api/v1/equipment-packs?preview=true    check a pack; nothing is saved
POST /api/v1/equipment-packs                 import it
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.common import not_found
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import AccessDeniedError, Actor, Permission, authorize
from pmp.dataquality import DataQualityError, RuleScope, ScopeKind, get_rule_set, save_rule_set
from pmp.diagnostics import LibraryError, list_modes, mode_from_dict, mode_to_dict, save_mode
from pmp.modelling import ModelError, list_templates, save_template
from pmp.registry import (
    Change,
    RegistryError,
    get_asset_type,
    list_subtree,
    list_tags,
)

router = APIRouter(prefix="/api/v1", tags=["registry"])
User = Annotated[SignedIn, Depends(signed_in)]
KIND = "pmp.equipment-pack"
FORMAT = 1


class Pack(BaseModel):
    kind: str = Field(default=KIND, description=f"always {KIND!r}")
    format: int = Field(default=FORMAT, description="the pack format version")
    exported_at: datetime | None = None
    asset_type: dict[str, str] = Field(description="{code, name, description, iso_class}")
    roles: list[dict[str, str]] = Field(
        default_factory=list, description="[{code, name, quantity, unit}]"
    )
    templates: list[dict[str, Any]] = Field(
        default_factory=list, description="[{name, model_name, description, definition}]"
    )
    failure_modes: list[dict[str, Any]] = Field(
        default_factory=list,
        description="[{code, name, iso_code, description, symptoms, tasks}]",
    )
    dq_rules: list[dict[str, Any]] = Field(
        default_factory=list, description="[{role, overrides}]: role-level data-quality rules"
    )


class PackItem(BaseModel):
    section: str = Field(description="type, role, template, failure_mode or dq_rule")
    item: str
    action: str = Field(description="created, updated, unchanged or refused")
    problem: str | None = None
    changes: list[str] = Field(
        default_factory=list, description="what an update changes: 'field: before → after'"
    )
    reaches: str | None = Field(
        default=None, description="what the change reaches at this site, such as tags or equipment"
    )


class PackReport(BaseModel):
    asset_type: str
    preview: bool
    imported: bool = Field(description="true when the pack was saved")
    items: list[PackItem]


def _role_scope(type_code: str, role: str) -> RuleScope:
    return RuleScope(ScopeKind.ROLE, f"{type_code}/{role}")


MAX_CHANGES = 12


def _short(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= 40 else text[:39] + "…"


def _differences(before: Any, after: Any, at: str = "") -> list[str]:
    """What differs between two JSON values, one line per field: 'field: before → after'."""
    if isinstance(before, dict) and isinstance(after, dict):
        lines: list[str] = []
        for key in sorted(set(before) | set(after), key=str):
            where = f"{at}.{key}" if at else str(key)
            if key not in before:
                lines.append(f"{where}: added {_short(after[key])}")
            elif key not in after:
                lines.append(f"{where}: removed")
            else:
                lines.extend(_differences(before[key], after[key], where))
        return lines
    if before == after:
        return []
    if isinstance(before, list) and isinstance(after, list):
        return [f"{at}: {len(before)} → {len(after)} entries, changed"]
    return [f"{at}: {_short(before)} → {_short(after)}"]


def _trimmed(lines: list[str]) -> list[str]:
    if len(lines) <= MAX_CHANGES:
        return lines
    return [*lines[: MAX_CHANGES - 1], f"and {len(lines) - MAX_CHANGES + 1} more"]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


@router.get(
    "/equipment-packs/{asset_type}",
    response_model=Pack,
    summary="Export an equipment type with its roles, templates, failure modes and rules",
)
def export_pack(request: Request, user: User, asset_type: str) -> Pack:
    with database_of(request).session() as session:
        try:
            kind = get_asset_type(session, asset_type)
        except RegistryError:
            raise not_found("Asset type") from None
        rules = []
        for role in kind.roles:
            rule_set = get_rule_set(session, _role_scope(kind.code, role.code))
            if rule_set.overrides:
                rules.append({"role": role.code, "overrides": rule_set.overrides})
        return Pack(
            exported_at=datetime.now(UTC),
            asset_type={
                "code": kind.code,
                "name": kind.name,
                "description": kind.description,
                "iso_class": kind.iso_class or "",
            },
            roles=[
                {"code": r.code, "name": r.name, "quantity": r.quantity, "unit": r.unit}
                for r in kind.roles
            ],
            templates=[
                {
                    "name": t.name,
                    "model_name": t.model_name,
                    "description": t.description,
                    "definition": t.definition,
                }
                for t in list_templates(session, kind.code)
            ],
            failure_modes=[
                {k: v for k, v in mode_to_dict(m).items() if k != "asset_type"}
                for m in list_modes(session, kind.code)
            ],
            dq_rules=rules,
        )


_FAILURES = (
    RegistryError,
    ModelError,
    LibraryError,
    DataQualityError,
    AccessDeniedError,
    KeyError,
    TypeError,
    ValueError,
)


def _apply(session: Session, actor: Actor, pack: Pack) -> list[PackItem]:
    """Save every item of the pack, each in its own savepoint so one refusal is reported
    and the others are still checked. Returns one line per item."""
    items: list[PackItem] = []
    code = str(pack.asset_type.get("code", "")).strip()

    def step(section: str, item: str, run: Callable[[], PackItem | str]) -> None:
        savepoint = session.begin_nested()
        try:
            result = run()
        except _FAILURES as error:
            savepoint.rollback()
            items.append(PackItem(section=section, item=item, action="refused", problem=str(error)))
            return
        savepoint.commit()
        if isinstance(result, str):
            result = PackItem(section=section, item=item, action=result)
        items.append(result.model_copy(update={"section": section, "item": item}))

    # Whom a change reaches here: the equipment of this type, and their tags by role.
    equipment = {a.id for a in list_subtree(session) if a.asset_type_code == code}
    tags_by_role: dict[str, int] = {}
    for tag in list_tags(session):
        if tag.asset_id in equipment and tag.role_code:
            tags_by_role[tag.role_code] = tags_by_role.get(tag.role_code, 0) + 1

    def changed(action: Change, lines: list[str], reaches: str | None = None) -> PackItem:
        return PackItem(
            section="",
            item="",
            action=action.value,
            changes=_trimmed(lines) if action is Change.UPDATED else [],
            reaches=reaches if action is not Change.UNCHANGED else None,
        )

    # Types and roles come from the equipment library (G14): a pack names them, it never
    # adds or changes them.
    def library_type() -> str:
        try:
            here = get_asset_type(session, code)
        except RegistryError:
            raise RegistryError(
                f"Equipment type {code!r} is not in the equipment library; a pack can only "
                "carry a library type"
            ) from None
        iso_class = str(pack.asset_type.get("iso_class") or "")
        if iso_class and iso_class != (here.iso_class or ""):
            raise RegistryError(
                f"The pack gives {code} the ISO 14224 class {iso_class}; the equipment library "
                f"here has {here.iso_class or 'none'}. The two sites run different library "
                "releases: upgrade PMP at the older site first"
            )
        return Change.UNCHANGED.value

    step("type", code, library_type)

    def role(raw: dict[str, str]) -> str:
        known = {r.code: r for r in get_asset_type(session, code).roles}
        here = known.get(str(raw["code"]))
        if here is None:
            raise RegistryError(f"{raw['code']!r} is not a role of {code} in the equipment library")
        for field, value in (("quantity", here.quantity), ("unit", here.unit)):
            given = str(raw.get(field) or "")
            if given and given != value:
                raise RegistryError(
                    f"The pack measures {here.code} as {field} {given}; the equipment library "
                    f"here has {value}. The two sites run different library releases: upgrade "
                    "PMP at the older site first"
                )
        return Change.UNCHANGED.value

    for raw_role in pack.roles:
        step("role", str(raw_role.get("code", "")), partial(role, raw_role))

    def template(raw: dict[str, Any]) -> PackItem:
        existing = {t.name: t for t in list_templates(session, code)}.get(str(raw["name"]))
        model_name = str(raw.get("model_name", "main"))
        description = str(raw.get("description", ""))
        after = {"model_name": model_name, "description": description, **raw["definition"]}
        before = (
            {
                "model_name": existing.model_name,
                "description": existing.description,
                **existing.definition,
            }
            if existing is not None
            else {}
        )
        lines = _differences(before, after)
        if existing is not None and not lines:
            return changed(Change.UNCHANGED, [])
        save_template(
            session,
            actor,
            code,
            str(raw["name"]),
            raw["definition"],
            model_name=model_name,
            description=description,
        )
        reaches = "models built from it later; models built already keep their definition"
        return changed(Change.CREATED if existing is None else Change.UPDATED, lines, reaches)

    for raw in pack.templates:
        step("template", str(raw.get("name", "")), partial(template, raw))

    def mode(raw: dict[str, Any]) -> PackItem:
        _, spec = mode_from_dict({**raw, "asset_type": code})
        current = {m.spec.code: m for m in list_modes(session, code)}.get(spec.code)
        saved = save_mode(session, actor, code, spec, "imported with an equipment pack")
        reaches = f"diagnosis on {_plural(len(equipment), 'equipment')} of this type"
        if current is None:
            return changed(Change.CREATED, [], reaches)
        if saved.version == current.version:
            return changed(Change.UNCHANGED, [])
        return changed(
            Change.UPDATED, _differences(mode_to_dict(current), mode_to_dict(saved)), reaches
        )

    for raw in pack.failure_modes:
        step("failure_mode", str(raw.get("code", "")), partial(mode, raw))

    def rule(raw: dict[str, Any]) -> PackItem:
        role_code = str(raw["role"])
        scope = _role_scope(code, role_code)
        before = get_rule_set(session, scope)
        saved = save_rule_set(
            session, actor, scope, raw["overrides"], "imported with an equipment pack"
        )
        reaches = (
            f"{_plural(tags_by_role.get(role_code, 0), 'tag')} mapped to {role_code} on "
            f"{_plural(len(equipment), 'equipment')} of this type, unless a tag or equipment "
            "rule overrides it"
        )
        if before.version == 0:
            return changed(Change.CREATED, [], reaches)
        if saved.version == before.version:
            return changed(Change.UNCHANGED, [])
        return changed(Change.UPDATED, _differences(before.overrides, saved.overrides), reaches)

    for raw in pack.dq_rules:
        step("dq_rule", str(raw.get("role", "")), partial(rule, raw))
    return items


@router.post(
    "/equipment-packs",
    response_model=PackReport,
    summary="Check (preview=true) or import an equipment pack; all or nothing",
)
def import_pack(request: Request, user: User, body: Pack, preview: bool = False) -> PackReport:
    authorize(user.actor, Permission.REGISTRY, None, what="equipment packs")
    if body.kind != KIND or body.format != FORMAT:
        raise ProblemError(
            400,
            "invalid_pack",
            "Not an equipment pack",
            f"Expected kind {KIND!r}, format {FORMAT}; got {body.kind!r}, format {body.format}.",
        )
    if not str(body.asset_type.get("code", "")).strip() or not body.asset_type.get("name"):
        raise ProblemError(400, "invalid_pack", "The pack names no equipment type")
    with database_of(request).session() as session:
        outer = session.begin_nested()
        items = _apply(session, user.actor, body)
        keep = not preview and all(i.action != "refused" for i in items)
        if keep:
            outer.commit()
        else:
            outer.rollback()
    return PackReport(
        asset_type=body.asset_type["code"], preview=preview, imported=keep, items=items
    )
