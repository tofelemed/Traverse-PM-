"""Calculated values (pmp.calculated): tags PMP calculates from other tags.

GET    /api/v1/calculated-values/choices?asset=   the formulas, and the tags they can take
GET    /api/v1/calculated-values?asset=           those of one equipment
POST   /api/v1/calculated-values/preview          the last seven days, without saving
POST   /api/v1/calculated-values                  add one; a job calculates its past
PUT    /api/v1/calculated-values/{tag_id}         other inputs or constants
DELETE /api/v1/calculated-values/{tag_id}         remove it with all that was calculated

What holds for every tag (name, range, limits, role) is changed on the tag.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.assets import TagOut, tag_out
from pmp.api.common import asset_for, can_see, changed_meanwhile, not_found, visible_scopes
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.calculated import (
    FORMULAS,
    GROUPS,
    CalculatedSpec,
    CalculatedView,
    CalculationError,
    Choice,
    Constant,
    Curve,
    Formula,
    change_calculated,
    create_calculated,
    get_calculated,
    list_calculated,
    made_from_calculated,
    preview,
    remove_calculated,
)
from pmp.core import JobStatus, Permission, authorize
from pmp.ingestion import tags_with_history
from pmp.modelling import models_using
from pmp.registry import RegistryError, asset_places, get_tags, tags_within, units_of

router = APIRouter(prefix="/api/v1/calculated-values", tags=["tags"])
User = Annotated[SignedIn, Depends(signed_in)]
MAX_CHOICES = 1000
type ConstantValue = float | str | list[tuple[float, float]]


class InputOut(BaseModel):
    key: str
    name: str
    required: bool
    units: list[str] = Field(description="the units a tag for it may have")
    roles: list[str] = Field(description="the roles it is found by, the first one first")


class ConstantOut(BaseModel):
    key: str
    kind: Literal["number", "choice", "curve"]
    name: str
    help: str = ""
    unit: str = ""
    low: float | None = None
    high: float | None = None
    default: float | str | None = None
    required: bool = True
    when: dict[str, list[str]] = Field(
        default_factory=dict,
        description="needed only if one of these inputs has a tag in one of these units",
    )
    unless: str | None = Field(default=None, description="not needed when this input is given")
    with_input: str | None = Field(default=None, description="needed only when this input is given")
    options: dict[str, str] = Field(default_factory=dict, description="code and label")
    x: str = Field(default="", description="of a curve: what its points run over, with unit")
    y: str = ""


class FormulaOut(BaseModel):
    code: str
    name: str
    group: str
    types: list[str] = Field(description="the equipment types it is meant for")
    unit: str
    role: str | None = Field(description="of the result, if the equipment type has it")
    help: str
    inputs: list[InputOut]
    constants: list[ConstantOut]
    runs_on: str = Field(
        description="the machine runs while this input is above the constant running_above, "
        "which is in the unit of the input's tag"
    )


class ChoiceTag(BaseModel):
    id: int
    source_name: str
    description: str
    asset_code: str
    unit: str
    role: str | None
    range_lo: float
    range_hi: float


class Choices(BaseModel):
    formulas: list[FormulaOut]
    tags: list[ChoiceTag] = Field(description="of the equipment, then of those beside it")


class CalculatedIn(BaseModel):
    asset: str = Field(description="asset code")
    formula: str
    inputs: dict[str, int] = Field(description="input of the formula and tag ID")
    constants: dict[str, ConstantValue]


class CalculatedNew(CalculatedIn):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=500)
    range_lo: float
    range_hi: float


class CalculatedChange(BaseModel):
    inputs: dict[str, int]
    constants: dict[str, ConstantValue]
    seen: int | None = Field(
        default=None,
        description="the revision the change began from: refuse it (409) if there is a later one",
    )


class InputTagOut(BaseModel):
    tag_id: int | None = Field(description="null: on equipment you may not see")
    source_name: str | None
    asset_code: str | None


class PastOut(BaseModel):
    """The past is being calculated."""

    status: str
    percent: float | None
    error: str | None


class CalculatedOut(BaseModel):
    tag: TagOut
    revision: int = Field(description="counts the changes of inputs and constants")
    formula: str
    formula_name: str
    inputs: dict[str, InputTagOut]
    constants: dict[str, ConstantValue]
    history_from: datetime | None = Field(description="null: the inputs had no stored samples")
    computed_until: datetime
    past: PastOut | None = Field(description="null: all of the past is calculated")
    models: list[str] = Field(
        description="models in service that use it; a change of inputs or constants asks for "
        "their retraining"
    )


class PreviewOut(BaseModel):
    start: datetime
    end: datetime
    unit: str
    ts: list[datetime]
    mean: list[float]
    values: int
    bad: int = Field(description="of the values: an input failed the data-quality rules")
    without_input: int = Field(description="times at which an input had no fresh sample")
    stopped: int = Field(description="times at which the machine did not run")
    impossible: int = Field(description="times at which the figures could not be right")
    range_lo: float
    range_hi: float


# ---------------------------------------------------------------- answers


def _symbols(quantities: Iterable[str]) -> list[str]:
    return [u.symbol for q in quantities for u in units_of(q)]


def _units(accepted: Mapping[str, str]) -> list[str]:
    """One unit of every quantity first, so that the start of the list shows them all."""
    return list(dict.fromkeys([*accepted.values(), *_symbols(accepted)]))


def _constant(c: Constant | Choice | Curve) -> ConstantOut:
    if isinstance(c, Choice):
        return ConstantOut(
            key=c.key, kind="choice", name=c.name, options=dict(c.options), default=c.options[0][0]
        )
    if isinstance(c, Curve):
        return ConstantOut(
            key=c.key,
            kind="curve",
            name=c.name,
            x=f"{c.x_name} ({c.x_unit})",
            y=f"{c.y_name} ({c.y_unit})",
        )
    return ConstantOut(
        key=c.key,
        kind="number",
        name=c.name,
        help=c.help,
        unit=c.unit,
        low=c.low,
        high=c.high,
        default=c.default,
        required=c.required,
        when={key: _symbols(quantities) for key, quantities in c.when.items()},
        unless=c.unless,
        with_input=c.with_input,
    )


def _formula(f: Formula) -> FormulaOut:
    return FormulaOut(
        code=f.code,
        name=f.name,
        group=GROUPS[f.group],
        types=list(f.types),
        unit=f.unit,
        role=f.role,
        help=f.help,
        inputs=[
            InputOut(
                key=i.key,
                name=i.name,
                required=i.required,
                units=_units(i.units),
                roles=list(i.roles),
            )
            for i in f.inputs
        ],
        constants=[_constant(c) for c in f.constants],
        runs_on=f.runs_on,
    )


def _out(session: Session, user: SignedIn, view: CalculatedView) -> CalculatedOut:
    places = asset_places(session, {t.asset_id for t in view.inputs.values()})
    hidden = InputTagOut(tag_id=None, source_name=None, asset_code=None)
    return CalculatedOut(
        tag=tag_out(view.tag, view.tag.id in tags_with_history(session, [view.tag.id])),
        revision=view.revision,
        formula=view.formula.code,
        formula_name=view.formula.name,
        inputs={
            key: InputTagOut(tag_id=t.id, source_name=t.source_name, asset_code=t.asset_code)
            if can_see(user, places[t.asset_id].path)
            else hidden
            for key, t in view.inputs.items()
        },
        constants={k: list(v) if isinstance(v, tuple) else v for k, v in view.constants.items()},
        history_from=view.history_from,
        computed_until=view.computed_until,
        past=PastOut(
            status=view.past.status.value,
            percent=view.past.progress,
            error=view.past.last_error if view.past.status is JobStatus.FAILED else None,
        )
        if view.past
        else None,
        models=models_using(session, [view.tag.id]).get(view.tag.id, []),
    )


def _refused(error: Exception) -> ProblemError:
    return ProblemError(400, "calculation_refused", "Not possible", str(error))


def _check_visible(session: Session, user: SignedIn, inputs: Mapping[str, int]) -> None:
    """A tag the user may not see is refused as one that does not exist."""
    tags = {t.id: t for t in get_tags(session, inputs.values())}
    places = asset_places(session, {t.asset_id for t in tags.values()})
    for key, tag_id in inputs.items():
        if tag_id not in tags or not can_see(user, places[tags[tag_id].asset_id].path):
            raise CalculationError(f"Input {key!r}: this tag does not exist")


def _spec(body: CalculatedIn) -> CalculatedSpec:
    new = body if isinstance(body, CalculatedNew) else None
    return CalculatedSpec(
        asset_code=body.asset,
        formula=body.formula,
        inputs=body.inputs,
        constants=body.constants,
        name=new.name if new else "",
        range_lo=new.range_lo if new else 0.0,
        range_hi=new.range_hi if new else 1.0,
        description=new.description if new else "",
    )


def _visible_value(session: Session, user: SignedIn, tag_id: int) -> CalculatedView:
    try:
        view = get_calculated(session, tag_id)
    except CalculationError:
        raise not_found("Calculated value") from None
    if not can_see(user, asset_places(session, [view.tag.asset_id])[view.tag.asset_id].path):
        raise not_found("Calculated value")
    return view


# ---------------------------------------------------------------- routes


@router.get("/choices", response_model=Choices, summary="Formulas, and the tags they can take")
def get_choices(
    request: Request, user: User, asset: Annotated[str, Query(description="asset code")]
) -> Choices:
    with database_of(request).session() as session:
        found = asset_for(session, user, asset)
        authorize(user.actor, Permission.REGISTRY, found.path, what="tags")
        beside = found.id if found.parent_id is None else found.parent_id
        query = tags_within(visible_scopes(user), beside)
        query = query.order_by(query.selected_columns[0]).limit(MAX_CHOICES)
        tags = {t.id: t for t in get_tags(session, session.scalars(query).all())}
        own = session.scalars(tags_within(visible_scopes(user), asset_id=found.id)).all()
        tags |= {t.id: t for t in get_tags(session, own)}
        deep = made_from_calculated(session)  # a third level is refused
    return Choices(
        formulas=[_formula(f) for f in FORMULAS],
        tags=[
            ChoiceTag(
                id=t.id,
                source_name=t.source_name,
                description=t.description,
                asset_code=t.asset_code,
                unit=t.unit,
                role=t.role_code,
                range_lo=t.range_lo,
                range_hi=t.range_hi,
            )
            for t in sorted(
                tags.values(), key=lambda t: (t.asset_id != found.id, t.asset_code, t.source_name)
            )
            if t.id not in deep
        ],
    )


@router.get("", response_model=list[CalculatedOut], summary="Calculated values of an equipment")
def get_values(
    request: Request, user: User, asset: Annotated[str, Query(description="asset code")]
) -> list[CalculatedOut]:
    with database_of(request).session() as session:
        found = asset_for(session, user, asset)
        if not can_see(user, found.path):  # above the user's part: its name only
            return []
        return [_out(session, user, v) for v in list_calculated(session, found.code)]


@router.post("/preview", response_model=PreviewOut, summary="The last seven days, without saving")
def post_preview(request: Request, user: User, body: CalculatedIn) -> PreviewOut:
    try:
        with database_of(request).session() as session:
            authorize(user.actor, Permission.REGISTRY, what="tags", anywhere=True)
            asset_for(session, user, body.asset)
            _check_visible(session, user, body.inputs)
            found = preview(session, user.actor, _spec(body), now=datetime.now(UTC))
    except CalculationError as error:
        raise _refused(error) from None
    return PreviewOut(
        start=found.start,
        end=found.end,
        unit=found.unit,
        ts=[t for t, _ in found.points],
        mean=[v for _, v in found.points],
        values=found.values,
        bad=found.bad,
        without_input=found.without_input,
        stopped=found.stopped,
        impossible=found.impossible,
        range_lo=found.range[0],
        range_hi=found.range[1],
    )


@router.post(
    "",
    status_code=201,
    response_model=CalculatedOut,
    summary="Add a calculated value; a job calculates its past",
)
def post_value(request: Request, user: User, body: CalculatedNew) -> CalculatedOut:
    try:
        with database_of(request).session() as session:
            authorize(user.actor, Permission.REGISTRY, what="tags", anywhere=True)
            asset_for(session, user, body.asset)
            _check_visible(session, user, body.inputs)
            return _out(session, user, create_calculated(session, user.actor, _spec(body)))
    except (CalculationError, RegistryError) as error:
        raise _refused(error) from None


@router.put(
    "/{tag_id}",
    response_model=CalculatedOut,
    summary="Change inputs or constants: all is calculated again, and models that use it are "
    "asked to retrain",
)
def put_value(request: Request, user: User, tag_id: int, body: CalculatedChange) -> CalculatedOut:
    try:
        with database_of(request).session() as session:
            authorize(user.actor, Permission.REGISTRY, what="tags", anywhere=True)
            now = _visible_value(session, user, tag_id)
            path = asset_places(session, [now.tag.asset_id])[now.tag.asset_id].path
            authorize(user.actor, Permission.REGISTRY, path, what="tags")
            if body.seen not in (None, now.revision):
                raise changed_meanwhile({now.tag.source_name: None})
            _check_visible(session, user, body.inputs)
            view = change_calculated(session, user.actor, tag_id, body.inputs, body.constants)
            return _out(session, user, view)
    except (CalculationError, RegistryError) as error:
        raise _refused(error) from None


@router.delete(
    "/{tag_id}", status_code=204, summary="Remove a calculated value no model uses, with its past"
)
def delete_value(request: Request, user: User, tag_id: int) -> Response:
    try:
        with database_of(request).session() as session:
            authorize(user.actor, Permission.REGISTRY, what="tags", anywhere=True)
            _visible_value(session, user, tag_id)
            remove_calculated(session, user.actor, tag_id)
    except (CalculationError, RegistryError) as error:
        raise _refused(error) from None
    return Response(status_code=204)
