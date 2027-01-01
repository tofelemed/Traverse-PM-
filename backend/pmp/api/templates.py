"""Asset-type model templates (plan 8.6, UC-07, FR-MOD-08)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from pmp.alerting import RuleKind, list_alert_rules, template_rules_setter
from pmp.api.common import can_see, not_found
from pmp.api.deps import SignedIn, database_of, settings_of, signed_in
from pmp.api.problems import ProblemError
from pmp.modelling import (
    AssetResult,
    ModelError,
    TemplateView,
    apply_template,
    asset_path,
    delete_template,
    get_template,
    list_templates,
    model_of_version,
    save_template,
    template_from_version,
)

router = APIRouter(prefix="/api/v1", tags=["models"])
User = Annotated[SignedIn, Depends(signed_in)]


class TemplateIn(BaseModel):
    asset_type: str
    name: str = Field(description="unique within the asset type")
    model_name: str = Field(default="main", description="the name of each model it creates")
    description: str = ""
    definition: dict[str, Any] = Field(
        description="a model definition with roles: sensors [{role, required}], algorithm, "
        "params, training_periods, validation_period, mode_filters ('{role} > 90'), "
        "alert_rules {di, sensors [{role, warning, alert}]}"
    )


class TemplateOut(BaseModel):
    id: int
    asset_type: str
    name: str
    model_name: str
    description: str
    definition: dict[str, Any]
    required_roles: list[str]
    optional_roles: list[str]
    updated_at: datetime
    updated_by: int | None


class ApplyIn(BaseModel):
    assets: list[str] | None = Field(
        default=None, description="asset codes; null: every asset of the type"
    )
    preview: bool = Field(default=False, description="resolve and report only")
    confirm_healthy: bool = Field(
        default=False,
        description="the equipment was healthy in the training periods on every asset "
        "(PHI-001 §7.2); needed unless previewing",
    )


class AssetResultOut(BaseModel):
    asset: str
    outcome: str = Field(description="ready (preview), created or skipped")
    reason: str | None
    tags: dict[str, str] = Field(description="role -> tag")
    missing_required: list[str]
    missing_optional: list[str] = Field(description="gaps: left out of the model")
    model_id: int | None
    version_id: int | None
    job_id: int | None


def _out(v: TemplateView) -> TemplateOut:
    return TemplateOut(
        id=v.id,
        asset_type=v.asset_type,
        name=v.name,
        model_name=v.model_name,
        description=v.description,
        definition=v.definition,
        required_roles=v.required_roles,
        optional_roles=v.optional_roles,
        updated_at=v.updated_at,
        updated_by=v.updated_by,
    )


def _result(r: AssetResult) -> AssetResultOut:
    return AssetResultOut(
        asset=r.asset_code,
        outcome=r.outcome.value,
        reason=r.reason,
        tags=r.tags,
        missing_required=list(r.missing_required),
        missing_optional=list(r.missing_optional),
        model_id=r.model_id,
        version_id=r.version_id,
        job_id=r.job_id,
    )


def _problem(error: ModelError) -> ProblemError:
    if "does not exist" in str(error):
        return not_found("Template or asset type")
    return ProblemError(400, "template_refused", str(error))


@router.get("/model-templates", response_model=list[TemplateOut], summary="Model templates")
def get_templates(request: Request, user: User, asset_type: str | None = None) -> list[TemplateOut]:
    try:
        with database_of(request).session() as session:
            return [_out(t) for t in list_templates(session, asset_type)]
    except ModelError as error:
        raise _problem(error) from None


@router.get(
    "/model-templates/{template_id}", response_model=TemplateOut, summary="One model template"
)
def get_one_template(request: Request, user: User, template_id: int) -> TemplateOut:
    try:
        with database_of(request).session() as session:
            return _out(get_template(session, template_id))
    except ModelError as error:
        raise _problem(error) from None


@router.put(
    "/model-templates",
    response_model=TemplateOut,
    summary="Create or replace an asset type's template (model engineers)",
)
def put_template(request: Request, user: User, body: TemplateIn) -> TemplateOut:
    try:
        with database_of(request).session() as session:
            saved = save_template(
                session,
                user.actor,
                body.asset_type,
                body.name,
                body.definition,
                model_name=body.model_name,
                description=body.description,
            )
            return _out(saved)
    except ModelError as error:
        raise _problem(error) from None


@router.post(
    "/model-templates/{template_id}/apply",
    response_model=list[AssetResultOut],
    summary="Resolve roles per asset, report gaps, and create and train the models (UC-07)",
)
def post_apply(
    request: Request, user: User, template_id: int, body: ApplyIn
) -> list[AssetResultOut]:
    try:
        with database_of(request).session() as session:
            results = apply_template(
                session,
                user.actor,
                template_id,
                body.assets,
                now=datetime.now(UTC),
                preview=body.preview,
                confirmed_healthy=body.confirm_healthy,
                on_created=template_rules_setter(
                    user.actor, needs_approval=settings_of(request).model_approval
                ),
            )
            return [_result(r) for r in results]
    except ModelError as error:
        raise _problem(error) from None


@router.delete(
    "/model-templates/{template_id}",
    status_code=204,
    summary="Remove a template; models it created are kept (model engineers)",
)
def remove_template(request: Request, user: User, template_id: int) -> None:
    try:
        with database_of(request).session() as session:
            delete_template(session, user.actor, template_id)
    except ModelError as error:
        raise _problem(error) from None


class TemplateDraftOut(BaseModel):
    asset_type: str
    model_name: str
    definition: dict[str, Any] = Field(description="as for PUT /model-templates")
    notes: list[str] = Field(description="what could not be carried over, and why")


@router.get(
    "/versions/{version_id}/template-draft",
    response_model=TemplateDraftOut,
    summary="Propose a template from a model version, to review and save",
)
def get_template_draft(request: Request, user: User, version_id: int) -> TemplateDraftOut:
    try:
        with database_of(request).session() as session:
            model = model_of_version(session, version_id)
            if not can_see(user, asset_path(session, model.asset_code)):
                raise not_found("Model version")
            draft = template_from_version(session, version_id)
            (version,) = [v for v in model.versions if v.id == version_id]
            tag_roles = {
                s.tag_id: draft.roles[s.source_name]
                for s in version.sensors
                if s.source_name in draft.roles
            }
            rules = list_alert_rules(session, model.id)
    except ModelError as error:
        raise _problem(error) from None
    definition = dict(draft.definition)
    notes = list(draft.notes)
    alert_rules: dict[str, Any] = {"sensors": []}
    for rule in rules:
        spec = rule.spec
        limits = {"warning": spec.warning, "alert": spec.alert}
        if spec.kind is RuleKind.DI:
            alert_rules["di"] = limits
        elif spec.tag_id in tag_roles:
            alert_rules["sensors"].append({"role": tag_roles[spec.tag_id], **limits})
        else:
            notes.append("A sensor alert rule on a tag without a role is left out")
    definition["alert_rules"] = alert_rules
    return TemplateDraftOut(
        asset_type=draft.asset_type,
        model_name=draft.model_name,
        definition=definition,
        notes=notes,
    )
