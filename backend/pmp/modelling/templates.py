"""Asset-type model templates (UC-07, FR-MOD-08).

A template is a model definition written with the asset type's roles: sensors as roles
(some required), the algorithm and its parameters, relative training and validation
periods, operating-mode filters with roles in braces ("{motor_current} > 90") and alert
rules with roles. Applied to assets of the type, each role resolves to the asset's tag
mapped to it. An asset missing a required role (or a role a mode filter uses) is skipped
and listed (UC-07 2a); a missing optional role is left out and reported as a gap. Each
eligible asset gets a draft model named after the template's model name, submitted for
training at once (UC-07 step 3).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Identity, Integer, String, Text, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from pmp.core import Actor, Base, Permission, audit_change, authorize
from pmp.modelling.definitions import (
    MAX_DESCRIPTION,
    MAX_PARAMS,
    MIN_SENSORS,
    ModelError,
    definition_from_dict,
)
from pmp.modelling.maintenance_periods import usable_periods
from pmp.modelling.service import find_model, model_of_version, save_draft, start_training
from pmp.registry import (
    ANGLE,
    RegistryError,
    get_asset,
    get_asset_type,
    list_asset_types,
    list_subtree,
    list_tags,
)

PLACEHOLDER = re.compile(r"\{([a-z0-9_]+)\}")
SENSOR_PARAMS = ("duty_sensors", "inputs")  # parameters that name sensors


class TemplateRow(Base):
    __tablename__ = "model_template"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    asset_type_id: Mapped[int] = mapped_column(ForeignKey("asset_type.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(64))
    model_name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="")
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[int | None] = mapped_column(Integer)


@dataclass(frozen=True)
class TemplateView:
    id: int
    asset_type: str
    name: str
    model_name: str
    description: str
    definition: dict[str, Any]  # sensors as roles; see the module docstring
    updated_at: datetime
    updated_by: int | None

    @property
    def required_roles(self) -> list[str]:
        roles = [s["role"] for s in self.definition["sensors"] if s.get("required")]
        for f in self.definition.get("mode_filters", []):
            roles += [r for r in PLACEHOLDER.findall(str(f)) if r not in roles]
        return roles

    @property
    def optional_roles(self) -> list[str]:
        required = set(self.required_roles)
        return [s["role"] for s in self.definition["sensors"] if s["role"] not in required]


class Outcome(StrEnum):
    READY = "ready"  # preview: would be created
    CREATED = "created"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class AssetResult:
    asset_code: str
    outcome: Outcome
    reason: str | None = None
    tags: dict[str, str] = field(default_factory=dict)  # role -> tag source name
    missing_required: tuple[str, ...] = ()
    missing_optional: tuple[str, ...] = ()  # gaps: left out of this asset's model
    model_id: int | None = None
    version_id: int | None = None
    job_id: int | None = None


def _view(session: Session, row: TemplateRow) -> TemplateView:
    types = {t.id: t.code for t in list_asset_types(session)}
    return TemplateView(
        row.id,
        types.get(row.asset_type_id, "?"),
        row.name,
        row.model_name,
        row.description,
        dict(row.definition),
        row.updated_at,
        row.updated_by,
    )


def _check(definition: Mapping[str, Any], roles: Iterable[str]) -> dict[str, Any]:
    """The template's definition, checked against the asset type's roles and the model
    definition rules (periods, algorithm parameters) with the roles standing in for tags."""
    known = set(roles)
    if not isinstance(definition, Mapping):
        raise ModelError("A template definition must be an object")
    sensors = definition.get("sensors")
    if not isinstance(sensors, list):
        raise ModelError("A template lists its sensor roles")
    used: list[str] = []
    for s in sensors:
        if not isinstance(s, Mapping) or "role" not in s:
            raise ModelError('Each template sensor is {"role": ..., "required": true/false}')
        if s["role"] not in known:
            raise ModelError(f"The asset type has no role {s['role']!r}")
        if s["role"] in used:
            raise ModelError(f"Role {s['role']!r} is listed twice")
        used.append(str(s["role"]))
    if len(used) < MIN_SENSORS:
        raise ModelError(
            f"A template needs at least {MIN_SENSORS} sensor roles: the model estimates each "
            "sensor from the others"
        )
    for f in definition.get("mode_filters", []):
        for role in PLACEHOLDER.findall(str(f)):
            if role not in known:
                raise ModelError(f"Mode filter {f!r}: the asset type has no role {role!r}")
    rules = definition.get("alert_rules") or {}
    for r in rules.get("sensors", []) if isinstance(rules, Mapping) else []:
        if not isinstance(r, Mapping) or r.get("role") not in used:
            raise ModelError("Each sensor alert rule names one of the template's roles")
    for key, named in _sensor_params(definition.get("params")).items():
        for role in named:
            if role not in used:
                raise ModelError(f"params.{key}: {role!r} is not one of the template's roles")
    sample = resolve_roles(definition, {r: r for r in known}, "TEMPLATE", "check")
    definition_from_dict(sample, datetime.now().astimezone())  # periods and parameters
    return {k: v for k, v in definition.items() if k not in ("asset", "name")}


def _sensor_params(params: Any) -> dict[str, list[str]]:
    """The parameters that name sensors: roles in a template, tags in a definition."""
    found = {k: params.get(k) for k in SENSOR_PARAMS} if isinstance(params, Mapping) else {}
    return {k: [str(n) for n in v] for k, v in found.items() if isinstance(v, list | tuple)}


def resolve_roles(
    definition: Mapping[str, Any], tags: Mapping[str, str], asset_code: str, model_name: str
) -> dict[str, Any]:
    """A template's definition as the model definition file content of one asset: each role
    replaced by the asset's tag, and the roles it has no tag for left out."""
    sensors = [
        {"tag": tags[s["role"]], "required": bool(s.get("required", False))}
        for s in definition["sensors"]
        if s["role"] in tags
    ]
    filters = [
        PLACEHOLDER.sub(lambda m: tags[m.group(1)], str(f))
        for f in definition.get("mode_filters", [])
    ]
    data = {
        **{k: v for k, v in definition.items() if k not in ("sensors", "mode_filters")},
        "asset": asset_code,
        "name": model_name,
        "sensors": sensors,
        "mode_filters": filters,
    }
    if named := _sensor_params(definition.get("params")):
        chosen = {k: [tags[r] for r in v if r in tags] for k, v in named.items()}
        data["params"] = {**definition["params"], **chosen}
    rules = definition.get("alert_rules")
    if isinstance(rules, Mapping):
        data["alert_rules"] = {
            **({"di": rules["di"]} if rules.get("di") is not None else {}),
            "sensors": [
                {**{k: v for k, v in r.items() if k != "role"}, "tag": tags[r["role"]]}
                for r in rules.get("sensors", [])
                if r.get("role") in tags
            ],
        }
    return data


def list_templates(session: Session, asset_type: str | None = None) -> list[TemplateView]:
    query = select(TemplateRow).order_by(TemplateRow.name)
    if asset_type is not None:
        try:
            query = query.where(TemplateRow.asset_type_id == get_asset_type(session, asset_type).id)
        except RegistryError:
            raise ModelError(f"Asset type {asset_type!r} does not exist") from None
    return [_view(session, r) for r in session.scalars(query).all()]


def get_template(session: Session, template_id: int) -> TemplateView:
    row = session.get(TemplateRow, template_id)
    if row is None:
        raise ModelError(f"Template {template_id} does not exist")
    return _view(session, row)


def save_template(
    session: Session,
    actor: Actor,
    asset_type: str,
    name: str,
    definition: Mapping[str, Any],
    *,
    model_name: str = "main",
    description: str = "",
    create: bool = False,
    now: datetime | None = None,
) -> TemplateView:
    """Create or replace the asset type's template of this name (audited). `create`: a new
    one only."""
    authorize(actor, Permission.MODELS, None, what="model templates")
    try:
        type_view = get_asset_type(session, asset_type)
    except RegistryError:
        raise ModelError(f"Asset type {asset_type!r} does not exist") from None
    name = name.strip()
    if not re.fullmatch(r"[A-Za-z0-9 _.-]{1,64}", name):
        raise ModelError("A template name has 1 to 64 letters, digits, spaces, '.', '_' or '-'")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", model_name):
        raise ModelError("The model name has 1 to 64 letters, digits, '.', '_' or '-'")
    content = _check(definition, [r.code for r in type_view.roles])
    if len(description) > MAX_DESCRIPTION or len(json.dumps(content)) > MAX_PARAMS:
        raise ModelError("The description or the definition is too long")
    angles = {r.code for r in type_view.roles if r.quantity == ANGLE}
    if refused := [s["role"] for s in content["sensors"] if s["role"] in angles]:
        raise ModelError(f"An angle cannot be a model input: {', '.join(refused)}")
    row = session.scalars(
        select(TemplateRow).where(
            TemplateRow.asset_type_id == type_view.id, TemplateRow.name == name
        )
    ).one_or_none()
    before = None
    if row is None:
        row = TemplateRow(asset_type_id=type_view.id, name=name)
        session.add(row)
    elif create:
        raise ModelError(f"{type_view.name} already has a template named {name}")
    else:
        before = {"model_name": row.model_name, "definition": row.definition}
    row.model_name = model_name
    row.description = description.strip()
    row.definition = content
    row.updated_by = actor.user_id
    row.updated_at = now or func.now()
    session.flush()
    session.refresh(row)
    audit_change(
        session,
        actor,
        entity="model_template",
        entity_id=row.id,
        action="create" if before is None else "update",
        before=before,
        after={"asset_type": asset_type, "name": name, "model_name": model_name, **content},
    )
    return _view(session, row)


def delete_template(session: Session, actor: Actor, template_id: int) -> None:
    """Remove a template (audited). Models it created are not affected."""
    authorize(actor, Permission.MODELS, None, what="model templates")
    row = session.get(TemplateRow, template_id)
    if row is None:
        raise ModelError(f"Template {template_id} does not exist")
    view = _view(session, row)
    session.delete(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="model_template",
        entity_id=template_id,
        action="delete",
        before={"asset_type": view.asset_type, "name": view.name, **view.definition},
    )


@dataclass(frozen=True)
class TemplateDraft:
    """A template proposed from a model version, for the engineer to review and save."""

    asset_type: str
    model_name: str
    definition: dict[str, Any]  # as a template: sensors and filters by role, relative periods
    roles: dict[str, str]  # tag source name -> role, for the version's sensors with a role
    notes: tuple[str, ...]  # what could not be carried over, and why


def _days_before(moment: datetime, reference: datetime) -> str:
    """A moment as '-Nd' relative to the reference day (template periods are relative)."""
    midnight = reference.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return f"-{max(0, round((midnight - moment.astimezone(UTC)).total_seconds() / 86_400))}d"


def template_from_version(session: Session, version_id: int) -> TemplateDraft:
    """Propose a template from a model version: each sensor becomes its role on the asset,
    mode filters are rewritten with roles, and periods become days before the version was
    created. Sensors and filters that use a tag without a role are left out and noted.
    Alert rules are added by the caller (the alerting module sits above this one)."""
    model = model_of_version(session, version_id)
    version = next(v for v in model.versions if v.id == version_id)
    asset = get_asset(session, model.asset_code)
    if asset.asset_type_code is None:
        raise ModelError(f"{model.asset_code} has no equipment type; a template is made for a type")
    role_of = {t.source_name: t.role_code for t in list_tags(session, model.asset_code)}
    notes: list[str] = []
    sensors: list[dict[str, Any]] = []
    roles: dict[str, str] = {}
    for sensor in version.sensors:
        role = role_of.get(sensor.source_name)
        if role is None:
            notes.append(f"{sensor.source_name} has no role on {model.asset_code}; left out")
            continue
        if role in roles.values():
            notes.append(f"{sensor.source_name} repeats the role {role}; left out")
            continue
        roles[sensor.source_name] = role
        sensors.append({"role": role, "required": sensor.required})
    if not sensors:
        raise ModelError(
            f"None of the sensors of {model.asset_code} / {model.name} v{version.version} "
            "is mapped to a role, so no template can be made from it"
        )
    names = sorted(roles, key=len, reverse=True)
    alternatives = "|".join(re.escape(n) for n in names)
    pattern = re.compile(rf"(?<![\w.-])(?:{alternatives})(?![\w.-])")
    filters: list[str] = []
    unmapped = [n for n, r in role_of.items() if r is None]
    for expression in version.mode_filters:
        if any(re.search(rf"(?<![\w.-]){re.escape(n)}(?![\w.-])", expression) for n in unmapped):
            notes.append(f"Mode filter {expression!r} uses a tag without a role; left out")
            continue
        filters.append(pattern.sub(lambda m: "{" + roles[m.group(0)] + "}", expression))
    created = version.created_at
    params = dict(version.params)
    for key, named in _sensor_params(params).items():
        params[key] = [roles[n] for n in named if n in roles]
    definition: dict[str, Any] = {
        "algorithm": version.algorithm,
        "params": params,
        "sensors": sensors,
        "training_periods": [
            {"start": _days_before(p.start, created), "end": _days_before(p.end, created)}
            for p in version.training_periods
        ],
        "mode_filters": filters,
    }
    if version.validation_period is not None:
        p = version.validation_period
        definition["validation_period"] = {
            "start": _days_before(p.start, created),
            "end": _days_before(p.end, created),
        }
    else:
        notes.append("The version has no validation period; set one before saving")
    if version.exclusion_periods:
        notes.append("Excluded periods are specific to this equipment and are not carried over")
    return TemplateDraft(asset.asset_type_code, model.name, definition, roles, tuple(notes))


def template_from_dict(raw: Any) -> dict[str, Any]:
    """One entry of a templates file: {"asset_type", "name", "model_name"?, "description"?,
    "sensors", ...}."""
    if not isinstance(raw, Mapping) or "asset_type" not in raw or "name" not in raw:
        raise ModelError('A template needs "asset_type" and "name"')
    return dict(raw)


OnCreated = Callable[[Session, int, Mapping[str, Any], Mapping[str, int]], None]


def apply_template(
    session: Session,
    actor: Actor,
    template_id: int,
    asset_codes: Iterable[str] | None = None,
    *,
    now: datetime,
    preview: bool = False,
    confirmed_healthy: bool = False,
    on_created: OnCreated | None = None,
) -> list[AssetResult]:
    """UC-07: resolve the roles on each asset (all assets of the type when none are
    given), report the gaps and, unless previewing, create a draft model per eligible
    asset and submit it for training. `on_created(session, model_id, alert_rules,
    tag_ids)` sets the alert rules (the alerting module sits above this one). Creating
    the models needs `confirmed_healthy`: the engineer confirms the template's training
    periods were healthy on every asset it is applied to (PHI-001 §7.2)."""
    authorize(actor, Permission.MODELS, None, what="model templates")
    if not preview and not confirmed_healthy:
        raise ModelError(
            "Confirm that the equipment was healthy in the training periods: anything in "
            "training is learnt as normal"
        )
    template = get_template(session, template_id)
    of_type = {a.code: a for a in list_subtree(session) if a.asset_type_code == template.asset_type}
    codes = list(dict.fromkeys(asset_codes)) if asset_codes is not None else sorted(of_type)
    results: list[AssetResult] = []
    for code in codes:
        asset = of_type.get(code)
        if asset is None:
            results.append(
                AssetResult(code, Outcome.SKIPPED, f"{code} is not a {template.asset_type}")
            )
            continue
        by_role: dict[str, str] = {}
        tag_ids: dict[str, int] = {}
        for tag in list_tags(session, code):
            if tag.role_code and tag.role_code not in by_role:
                by_role[tag.role_code] = tag.source_name
                tag_ids[tag.source_name] = tag.id
        # A mode filter's role need not be a sensor of the model.
        wanted = dict.fromkeys([*template.required_roles, *template.optional_roles])
        tags = {r: by_role[r] for r in wanted if r in by_role}
        missing_required = tuple(r for r in template.required_roles if r not in by_role)
        missing_optional = tuple(r for r in template.optional_roles if r not in by_role)
        gaps = (tags, missing_required, missing_optional)
        if missing_required:
            reason = "required roles not mapped: " + ", ".join(missing_required)
            results.append(AssetResult(code, Outcome.SKIPPED, reason, *gaps))
            continue
        if find_model(session, code, template.model_name) is not None:
            reason = f"already has a model named {template.model_name!r}"
            results.append(AssetResult(code, Outcome.SKIPPED, reason, *gaps))
            continue
        data = resolve_roles(template.definition, tags, code, template.model_name)
        if preview:
            chosen = definition_from_dict(data, now)
            left = usable_periods(
                session, asset.id, chosen.training_periods, chosen.validation_period
            )
            outcome = Outcome.SKIPPED if left.problem else Outcome.READY
            results.append(AssetResult(code, outcome, left.problem, *gaps))
            continue
        data["description"] = data.get("description") or f"From template {template.name}"
        savepoint = session.begin_nested()  # one asset's failure leaves the others
        try:
            model = save_draft(session, actor, definition_from_dict(data, now))
            if on_created is not None:
                on_created(session, model.id, data.get("alert_rules") or {}, tag_ids)
            view, job = start_training(
                session, actor, code, template.model_name, confirmed_healthy=True
            )
        except ModelError as error:
            savepoint.rollback()
            problems = getattr(error, "problems", None) or [str(error)]
            results.append(AssetResult(code, Outcome.SKIPPED, "; ".join(problems), *gaps))
            continue
        savepoint.commit()
        results.append(AssetResult(code, Outcome.CREATED, None, *gaps, model.id, view.id, job))
    if not preview:
        audit_change(
            session,
            actor,
            entity="model_template",
            entity_id=template.id,
            action="apply",
            after={
                "created": [r.asset_code for r in results if r.outcome is Outcome.CREATED],
                "skipped": {
                    r.asset_code: r.reason for r in results if r.outcome is Outcome.SKIPPED
                },
            },
        )
    return results
