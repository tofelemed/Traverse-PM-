"""Failure-mode library and diagnostics (plan 8.2, UC-09 step 4, UC-16, SCR-04, SCR-12)."""

from __future__ import annotations

from datetime import UTC, datetime
from statistics import median
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from pmp.api.common import (
    WorkDetailsBody,
    asset_for,
    can_see,
    changed_meanwhile,
    details_body,
    not_found,
    utc,
)
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.cases import ModeEvidence, mode_evidence
from pmp.core import Permission, authorize, person_names
from pmp.diagnostics import (
    MAX_LEAD_DAYS,
    Direction,
    LibraryError,
    ModeExistsError,
    ModeSpec,
    ModeView,
    Need,
    Symptom,
    asset_coverage,
    diagnose,
    export_library,
    import_library,
    list_modes,
    mode_history,
    retire_mode,
    save_mode,
    set_lead_days,
    task_from,
)
from pmp.modelling import ModelError, asset_path, get_model_by_id

router = APIRouter(prefix="/api/v1", tags=["diagnostics"])
User = Annotated[SignedIn, Depends(signed_in)]


class SymptomBody(BaseModel):
    role: str = Field(description="the asset type's role, e.g. thrust_pad_temp")
    direction: Literal["up", "down", "any"]
    weight: float = Field(gt=0)
    need: Literal["usual", "key", "extra"] = Field(
        default="usual",
        description="what it means when it is not measured: usual: the mode is less certain; "
        "key: without any key symptom the mode is not judged; extra: nothing, it only counts "
        "where it is measured",
    )


def _symptom_body(s: Symptom) -> SymptomBody:
    return SymptomBody(role=s.role, direction=s.direction.value, weight=s.weight, need=s.need.value)


class TaskBody(WorkDetailsBody):
    description: str


class ModeIn(BaseModel):
    asset_type: str
    code: str = Field(description="lower-case letters, digits and underscores")
    name: str
    iso_code: str | None = Field(default=None, description="ISO 14224 failure mode code")
    description: str = ""
    symptoms: list[SymptomBody]
    tasks: list[str | TaskBody] = Field(
        default_factory=list, description="recommended tasks (FR-ADV-01), with or without details"
    )
    comment: str = Field(default="", description="kept with the version")


class ModeChange(ModeIn):
    seen: int | None = Field(
        default=None,
        description="the version the change began from: refuse it (409) if there is a later one",
    )


class ModeOut(BaseModel):
    id: int
    asset_type: str
    code: str
    version: int
    name: str
    iso_code: str | None
    description: str
    symptoms: list[SymptomBody]
    tasks: list[TaskBody]
    comment: str
    updated_at: datetime
    updated_by: int | None
    updated_by_name: str | None = None
    retired_at: datetime | None
    confirmed_cases: int = Field(
        default=0, description="closed cases that confirmed this mode as a true finding"
    )
    acted_before_failure: int = Field(
        default=0, description="of those, how many were acted on before a functional failure"
    )
    median_lead_h: float | None = Field(
        default=None,
        description="median hours from the first alert to the DCS alarm or the failure",
    )
    lead_days: int | None = Field(
        default=None, description="days this plant needs for the parts and crew of the repair"
    )
    pf_cases: int = Field(
        default=0, description="confirmed cases that show the time from deviation to failure"
    )
    pf_median_h: float | None = Field(
        default=None,
        description="P-F interval: median hours from the first deviation to the failure",
    )
    pf_shortest_h: float | None = None


def _out(v: ModeView, evidence: ModeEvidence | None = None) -> ModeOut:
    pf = evidence.pf_h if evidence else ()
    return ModeOut(
        id=v.id,
        asset_type=v.asset_type,
        code=v.spec.code,
        version=v.version,
        name=v.spec.name,
        iso_code=v.spec.iso_code,
        description=v.spec.description,
        symptoms=[_symptom_body(s) for s in v.spec.symptoms],
        tasks=[
            TaskBody(description=t.description, **details_body(t.details)) for t in v.spec.tasks
        ],
        comment=v.comment,
        updated_at=v.updated_at,
        updated_by=v.updated_by,
        retired_at=v.retired_at,
        confirmed_cases=evidence.confirmed if evidence else 0,
        acted_before_failure=evidence.before_failure if evidence else 0,
        median_lead_h=evidence.median_lead_h if evidence else None,
        lead_days=v.lead_days,
        pf_cases=len(pf),
        pf_median_h=median(pf) if pf else None,
        pf_shortest_h=pf[0] if pf else None,
    )


def _problem(error: LibraryError) -> ProblemError:
    message = str(error)
    if "does not exist" in message:
        return not_found("Failure mode, asset type or model")
    if isinstance(error, ModeExistsError):
        return ProblemError(409, "exists", message)
    return ProblemError(400, "library_refused", message)


@router.get("/library", response_model=list[ModeOut], summary="Failure modes (SCR-12)")
def get_library(
    request: Request,
    user: User,
    asset_type: str | None = None,
    include_retired: bool = False,
) -> list[ModeOut]:
    try:
        with database_of(request).session() as session:
            modes = list_modes(session, asset_type, include_retired=include_retired)
            evidence = mode_evidence(session, [m.id for m in modes])
    except LibraryError as error:
        raise _problem(error) from None
    return [_out(m, evidence.get(m.id)) for m in modes]


@router.get(
    "/library.json",
    response_class=JSONResponse,
    summary="Export the current failure modes, of every type or one, as a library file",
)
def get_library_file(request: Request, user: User, asset_type: str | None = None) -> JSONResponse:
    with database_of(request).session() as session:
        data = export_library(session, asset_type)
    name = f"failure-modes-{asset_type}.json" if asset_type else "failure-modes.json"
    return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{name}"'})


class LibraryItemOut(BaseModel):
    asset_type: str
    code: str
    action: str = Field(description="created, updated, unchanged or refused")
    problem: str | None = None


class LibraryReportOut(BaseModel):
    preview: bool
    imported: bool = Field(description="true when the file was saved")
    items: list[LibraryItemOut]


@router.post(
    "/library/import",
    response_model=LibraryReportOut,
    summary="Check (preview=true) or import a library file; all or nothing",
)
def post_library_import(
    request: Request,
    user: User,
    body: Annotated[dict[str, Any], Body(description='a library file: {"modes": [...]}')],
    preview: bool = False,
) -> LibraryReportOut:
    try:
        with database_of(request).session() as session:
            report = import_library(
                session, user.actor, body, "imported from a library file", preview=preview
            )
    except LibraryError as error:
        raise ProblemError(400, "invalid_library", str(error)) from None
    return LibraryReportOut(
        preview=report.preview,
        imported=report.imported,
        items=[
            LibraryItemOut(asset_type=i.asset_type, code=i.code, action=i.action, problem=i.problem)
            for i in report.items
        ],
    )


@router.get(
    "/library/{mode_id}/versions",
    response_model=list[ModeOut],
    summary="Every version of a failure mode, newest first",
)
def get_mode_versions(request: Request, user: User, mode_id: int) -> list[ModeOut]:
    try:
        with database_of(request).session() as session:
            versions = mode_history(session, mode_id)
            names = person_names(session, (v.updated_by for v in versions))
    except LibraryError as error:
        raise _problem(error) from None
    return [
        _out(v).model_copy(update={"updated_by_name": names.get(v.updated_by or 0)})
        for v in versions
    ]


def _spec(body: ModeIn) -> ModeSpec:
    return ModeSpec(
        code=body.code,
        name=body.name,
        symptoms=tuple(
            Symptom(s.role, Direction(s.direction), s.weight, Need(s.need)) for s in body.symptoms
        ),
        tasks=tuple(task_from(t if isinstance(t, str) else t.model_dump()) for t in body.tasks),
        iso_code=body.iso_code,
        description=body.description,
    )


@router.post(
    "/library",
    status_code=201,
    response_model=ModeOut,
    summary="Create a failure mode; refused if the type has one of that name or code (UC-16)",
)
def post_mode(request: Request, user: User, body: ModeIn) -> ModeOut:
    try:
        with database_of(request).session() as session:
            saved = save_mode(
                session, user.actor, body.asset_type, _spec(body), body.comment, create=True
            )
    except LibraryError as error:
        raise _problem(error) from None
    return _out(saved)


@router.put(
    "/library",
    response_model=ModeOut,
    summary="Create a failure mode or save a new version of it (UC-16; unchanged: no version)",
)
def put_mode(request: Request, user: User, body: ModeChange) -> ModeOut:
    try:
        with database_of(request).session() as session:
            authorize(user.actor, Permission.FAILURE_MODES, None, what="the failure-mode library")
            if body.seen is not None:
                modes = list_modes(session, body.asset_type, include_retired=True)
                now = next((m for m in modes if m.spec.code == body.code), None)
                if now is not None and now.version != body.seen:
                    raise changed_meanwhile({now.spec.name: f"version {now.version}"})
            saved = save_mode(session, user.actor, body.asset_type, _spec(body), body.comment)
    except LibraryError as error:
        raise _problem(error) from None
    return _out(saved)


@router.post(
    "/library/{mode_id}/retire",
    response_model=ModeOut,
    summary="Take a failure mode out of diagnostics (its versions stay)",
)
def post_retire(request: Request, user: User, mode_id: int) -> ModeOut:
    try:
        with database_of(request).session() as session:
            retired = retire_mode(session, user.actor, mode_id, datetime.now(UTC))
    except LibraryError as error:
        raise _problem(error) from None
    return _out(retired)


class LeadTimeIn(BaseModel):
    days: int | None = Field(ge=0, le=MAX_LEAD_DAYS, description="null: not known")


@router.put(
    "/library/{mode_id}/lead-time",
    response_model=ModeOut,
    summary="Days for the parts and crew of a mode's repair, offered to its cases",
)
def put_lead_time(request: Request, user: User, mode_id: int, body: LeadTimeIn) -> ModeOut:
    try:
        with database_of(request).session() as session:
            saved = set_lead_days(session, user.actor, mode_id, body.days)
            evidence = mode_evidence(session, [mode_id])
    except LibraryError as error:
        raise _problem(error) from None
    return _out(saved, evidence.get(mode_id))


class NotMeasuredOut(BaseModel):
    role: str
    name: str = Field(description="the role's name")
    source_name: str | None = Field(
        description="a tag of the equipment with this role that the sensors asked for leave out"
    )


class ModeCoverageOut(BaseModel):
    mode_id: int
    name: str
    detection: Literal["confirmed", "possible", "none"] = Field(
        description="confirmed: half the symptoms' weight or more is measured; "
        "possible: less, so the mode is named as unconfirmed at most; none: it cannot be seen"
    )
    measured: float = Field(description="0 to 1: share of the symptoms' weight that is measured")
    not_measured: list[NotMeasuredOut] = Field(description="the symptoms the rating lacks")
    extras: list[NotMeasuredOut] = Field(
        description="further sensors that would sharpen the mode; the rating does not need them"
    )
    same_as: list[str] = Field(
        description="names of modes that these sensors cannot tell apart from it"
    )


class CoverageOut(BaseModel):
    asset_type: str | None = Field(description="null: the equipment has no type, so no modes")
    modes: list[ModeCoverageOut]


@router.get(
    "/library/coverage",
    response_model=CoverageOut,
    summary="Which failure modes a choice of an equipment's sensors can detect (ISO 13379-1)",
)
def get_coverage(
    request: Request,
    user: User,
    asset: str,
    tag_id: Annotated[list[int] | None, Query(max_length=500)] = None,
) -> CoverageOut:
    with database_of(request).session() as session:
        code = asset_for(session, user, asset).code
        result = asset_coverage(session, code, tag_id or [])

    def named(roles: tuple[str, ...]) -> list[NotMeasuredOut]:
        return [
            NotMeasuredOut(
                role=r,
                name=result.role_names.get(r, r.replace("_", " ")),
                source_name=result.unused.get(r),
            )
            for r in roles
        ]

    return CoverageOut(
        asset_type=result.asset_type,
        modes=[
            ModeCoverageOut(
                mode_id=mode.id,
                name=mode.spec.name,
                detection=c.detection.value,
                measured=round(c.measured, 3),
                not_measured=named(c.not_measured),
                extras=named(c.extras),
                same_as=list(c.same_as),
            )
            for mode, c in result.modes
        ],
    )


class SymptomOut(BaseModel):
    role: str
    direction: str
    weight: float
    tag_id: int | None
    source_name: str | None
    z: float | None
    z_ref: float | None
    g: float | None = Field(description="agreement 0 to 1 (UCS §6.7.2); null: not evaluated")
    result: str = Field(description="match, partial, no match or not evaluated")


class TrendPoint(BaseModel):
    ts: datetime
    score: float | None = Field(description="null: insufficient evidence then")


class ModeMatchOut(BaseModel):
    mode: ModeOut
    score: float | None = Field(description="0 to 100, a relative match, not a probability")
    explained: float = Field(
        description="0 to 1: share of the equipment's deviation the mode's symptoms account "
        "for; the modes are ordered by score x explained"
    )
    insufficient_evidence: bool
    supported: bool = Field(
        description="one of its symptoms is past 3 sigma in the expected direction; "
        "these come first, and only these may be named as a cause"
    )
    evaluated_weight: float
    total_weight: float
    symptoms: list[SymptomOut]
    trend: list[TrendPoint]


class CauseOut(BaseModel):
    mode_id: int
    name: str
    confirmed: bool = Field(
        description="false: under half of the mode's symptoms are measured, so it is possible only"
    )
    not_measured: list[str] = Field(description="roles of the symptoms without a usable sensor")
    explains_largest: bool = Field(description="false: the largest deviation has another cause")
    equally_likely: list[str] = Field(
        default=[], description="names of other modes the same readings support just as well"
    )


class DeviationOut(BaseModel):
    tag_id: int | None
    source_name: str | None
    z: float


class DiagnosisOut(BaseModel):
    model_id: int
    asset_code: str
    asset_type: str | None
    version_id: int | None
    at: datetime | None = Field(description="the cycle matched; null: never scored")
    note: str = "Relative match, not probability: the score ranks failure modes."
    cause: CauseOut | None = Field(
        description="the likely cause every page names; null: no clear match"
    )
    largest: DeviationOut | None = Field(description="the largest deviation, if past 3 sigma")
    modes: list[ModeMatchOut]


@router.get(
    "/models/{model_id}/diagnostics",
    response_model=DiagnosisOut,
    summary="Failure-mode match scores at the latest cycle or a chosen time (SCR-04)",
)
def get_diagnostics(
    request: Request,
    user: User,
    model_id: int,
    at: Annotated[datetime | None, Query(description="the cycle at or before this time")] = None,
) -> DiagnosisOut:
    at = utc(at, "at")
    with database_of(request).session() as session:
        try:
            model = get_model_by_id(session, model_id)
        except ModelError:
            raise not_found("Model") from None
        if not can_see(user, asset_path(session, model.asset_code)):
            raise not_found("Model")
        try:
            result = diagnose(session, model_id, at)
        except LibraryError as error:
            raise _problem(error) from None
    return DiagnosisOut(
        model_id=result.model_id,
        asset_code=result.asset_code,
        asset_type=result.asset_type,
        version_id=result.version_id,
        at=result.at,
        cause=CauseOut(
            mode_id=next(d.mode.id for d in result.modes if d.match is result.cause.match),
            name=result.cause.match.spec.name,
            confirmed=result.cause.confirmed,
            not_measured=list(result.cause.match.not_measured),
            explains_largest=result.cause.explains_largest,
            equally_likely=[m.spec.name for m in result.cause.equal],
        )
        if result.cause
        else None,
        largest=DeviationOut(
            tag_id=result.largest.tag_id,
            source_name=result.largest.source_name,
            z=result.largest.z or 0.0,
        )
        if result.largest
        else None,
        modes=[
            ModeMatchOut(
                mode=_out(d.mode),
                score=None if d.match.score is None else round(d.match.score, 1),
                explained=round(d.match.explained, 3),
                insufficient_evidence=d.match.insufficient,
                supported=d.match.supported,
                evaluated_weight=d.match.evaluated_weight,
                total_weight=d.match.total_weight,
                symptoms=[
                    SymptomOut(
                        role=s.symptom.role,
                        direction=s.symptom.direction.value,
                        weight=s.symptom.weight,
                        tag_id=s.reading.tag_id if s.reading else None,
                        source_name=s.reading.source_name if s.reading else None,
                        z=s.reading.z if s.reading else None,
                        z_ref=s.reading.z_ref if s.reading else None,
                        g=None if s.g is None else round(s.g, 3),
                        result=s.result.value,
                    )
                    for s in d.match.symptoms
                ],
                trend=[
                    TrendPoint(ts=ts, score=None if v is None else round(v, 1)) for ts, v in d.trend
                ],
            )
            for d in result.modes
        ],
    )
