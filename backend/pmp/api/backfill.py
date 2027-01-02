"""History import over HTTP (UC-02, FR-ING-03, ARC-001 §7.1.3) and job status.

POST /api/v1/ingest/backfill             upload a file; queue a preview or an import job
POST /api/v1/ingest/backfill/{id}/load   import a file that was uploaded for preview
GET  /api/v1/ingest/backfill             recent history imports, newest first
GET  /api/v1/jobs/{id}                   job status, progress and result

Authentication: an `ingest` API key (a gateway or script), or a signed-in user allowed to
change the registry and its imports (ARC §9.2: Model Engineer or Administrator, plan 6.6).
A key limited to some gateway sources imports for those only. A key reads only the jobs it
started; signed-in users read every job.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from pmp.api.deps import (
    SignedIn,
    authenticate_api_key,
    check_key_source,
    client_ip,
    database_of,
    resolve_user,
    settings_of,
)
from pmp.api.problems import ProblemError
from pmp.core import (
    Actor,
    ActorType,
    ApiKeyScope,
    ApiKeyView,
    JobStatus,
    Permission,
    audit_change,
    authorize,
    enqueue,
    get_job,
    list_jobs,
    person_names,
)
from pmp.ingestion import (
    BACKFILL_JOB,
    HISTORY_JOB,
    BackfillError,
    BackfillOptions,
    Layout,
    OverlapMode,
    ProfileError,
    check_file,
    get_profile,
    resolve_profile,
)
from pmp.modelling import ModelError, asset_path, model_of_version

router = APIRouter(tags=["ingestion"])
_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")
SUFFIXES = {".csv", ".parquet"}
MAX_ATTEMPTS = 3


class QueuedJob(BaseModel):
    job_id: int
    upload_id: str
    preview: bool


# Column names and the like, which the audit log keeps with each import.
_ShortText = Annotated[str, StringConstraints(max_length=200)]
_Source = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class LoadRequest(BaseModel):
    source: _Source
    layout: Layout | None = None
    mode: OverlapMode = OverlapMode.SKIP
    naive_as_utc: bool = False
    ts_column: _ShortText = "ts"
    tag_column: _ShortText = "tag"
    value_column: _ShortText = "value"
    quality_column: _ShortText = Field(
        default="quality", description="empty: no quality column, all samples are good"
    )
    delimiter: Annotated[str, Field(pattern=r"^(,|;|\t|\|)$")] = ","
    decimal: Annotated[str, Field(pattern=r"^[.,]$")] = "."
    ts_format: _ShortText | None = None
    timezone: _ShortText | None = None
    profile_id: int | None = Field(
        default=None, description="an import profile: its tag aliases and unit conversions apply"
    )


class JobView(BaseModel):
    id: int
    type: str
    status: JobStatus
    progress: float | None
    attempts: int
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


def _upload_dir(request: Request) -> Path:
    directory = Path(settings_of(request).artefact_dir) / "uploads"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _find_upload(request: Request, upload_id: str) -> Path:
    if _UPLOAD_ID.match(upload_id):
        for suffix in SUFFIXES:
            path = _upload_dir(request) / f"{upload_id}{suffix}"
            if path.exists():
                return path
    raise ProblemError(
        404,
        "not_found",
        "Upload not found",
        "Upload the file again; imported files are removed after loading.",
    )


def _with_profile(
    request: Request, who: _Uploader, options: BackfillOptions, profile_id: int | None
) -> BackfillOptions:
    """The options with the profile's aliases and conversions, checked against the source's
    tags now (a tag may have been removed since the profile was saved). For a key, a profile
    of another source than its own does not exist."""
    if profile_id is None:
        return options
    with database_of(request).session() as session:
        try:
            profile = get_profile(session, profile_id)
        except ProfileError:
            profile = None
        if profile is None or (who.key is not None and not who.key.may_send_for(profile.source)):
            raise ProblemError(404, "not_found", "Import profile not found")
        resolved = resolve_profile(session, options.source, profile)
    if resolved.problems:
        raise ProblemError(
            400,
            "profile_refused",
            f"Import profile {profile.name} does not fit this source",
            "; ".join(resolved.problems),
            problems=resolved.problems,
        )
    return replace(options, aliases=resolved.aliases, conversions=resolved.conversions)


def _check_columns(path: Path, options: BackfillOptions) -> None:
    try:
        check_file(path, options)
    except BackfillError as error:
        raise ProblemError(400, "invalid_file", "File cannot be imported", str(error)) from None


class _Uploader:
    """Who uploads: an ingest key, or a signed-in user. Both are audited."""

    def __init__(self, actor: Actor, key: ApiKeyView | None = None) -> None:
        self.actor = actor
        self.key = key


def _uploader(request: Request) -> _Uploader:
    if request.headers.get("authorization", "").lower().startswith("apikey "):
        key = authenticate_api_key(request, ApiKeyScope.INGEST)
        return _Uploader(Actor(ActorType.API_KEY, ip=client_ip(request)), key)
    user = resolve_user(request)
    authorize(user.actor, Permission.REGISTRY, what="history imports")
    return _Uploader(user.actor)


def _check_rights(request: Request, who: _Uploader, source: str, mode: OverlapMode) -> None:
    """A key imports for its own sources. History that models were trained on is replaced only
    by a person who answers for it, whatever the key's sources."""
    if who.key is not None:
        check_key_source(request, who.key, source)
    if who.key is not None and mode is OverlapMode.OVERWRITE:
        raise ProblemError(
            403,
            "forbidden",
            "Not allowed with an API key",
            "Only a signed-in model engineer or administrator may overwrite stored history.",
        )


def _queue(
    request: Request, who: _Uploader, upload_id: str, options: BackfillOptions, preview: bool
) -> QueuedJob:
    name_file = _find_upload(request, upload_id).with_suffix(".name")
    payload = {
        "filename": name_file.read_text() if name_file.exists() else None,
        "user": who.actor.user_id,
        # Only this key may read the job (ARC §1.2: keys write only).
        "key_id": who.key.id if who.key else None,
        "upload": _find_upload(request, upload_id).name,
        "options": options.to_payload(),
        "preview": preview,
    }
    with database_of(request).session() as session:
        job_id = enqueue(session, BACKFILL_JOB, payload, max_attempts=MAX_ATTEMPTS)
        if not preview:
            by = {"api_key": f"{who.key.name} ({who.key.prefix})"} if who.key else {}
            audit_change(
                session,
                who.actor,
                entity="history_import",
                entity_id=job_id,
                action="queue",
                before=None,
                after={"upload": upload_id, "options": options.to_payload(), **by},
            )
    return QueuedJob(job_id=job_id, upload_id=upload_id, preview=preview)


@router.post(
    "/api/v1/ingest/backfill",
    status_code=202,
    response_model=QueuedJob,
    summary="Upload a history file (CSV or Parquet) to preview or import",
)
def upload_history(
    request: Request,
    file: Annotated[UploadFile, File(description="CSV or Parquet, long or wide format")],
    source: Annotated[_Source, Form()],
    preview: Annotated[bool, Form()] = False,
    layout: Annotated[Layout | None, Form()] = None,
    mode: Annotated[OverlapMode, Form()] = OverlapMode.SKIP,
    naive_as_utc: Annotated[bool, Form()] = False,
    ts_column: Annotated[_ShortText, Form()] = "ts",
    tag_column: Annotated[_ShortText, Form()] = "tag",
    value_column: Annotated[_ShortText, Form()] = "value",
    quality_column: Annotated[_ShortText, Form()] = "quality",
    has_quality: Annotated[
        bool, Form(description="false: the file has no quality column, all samples are good")
    ] = True,
    delimiter: Annotated[str, Form(pattern=r"^(,|;|\t|\|)$")] = ",",
    decimal: Annotated[str, Form(pattern=r"^[.,]$")] = ".",
    ts_format: Annotated[_ShortText | None, Form()] = None,
    timezone: Annotated[_ShortText | None, Form()] = None,
    profile_id: Annotated[int | None, Form()] = None,
) -> QueuedJob:
    who = _uploader(request)
    _check_rights(request, who, source, mode)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in SUFFIXES:
        raise ProblemError(
            415, "unsupported_file", "Unsupported file type", "Upload a .csv or .parquet file."
        )
    limit = settings_of(request).backfill_max_mb * 1024 * 1024
    upload_id = uuid.uuid4().hex
    path = _upload_dir(request) / f"{upload_id}{suffix}"
    size = 0
    with path.open("wb") as target:
        while chunk := file.file.read(1 << 20):
            size += len(chunk)
            if size > limit:
                target.close()
                path.unlink(missing_ok=True)
                raise ProblemError(
                    413,
                    "payload_too_large",
                    "File too large",
                    f"History files are limited to {settings_of(request).backfill_max_mb} MB.",
                )
            target.write(chunk)
    options = BackfillOptions(
        source,
        layout,
        mode,
        naive_as_utc,
        ts_column,
        tag_column,
        value_column,
        quality_column if has_quality else "",
        delimiter,
        decimal,
        ts_format or None,
        timezone or None,
    )
    try:
        options = _with_profile(request, who, options, profile_id)
        _check_columns(path, options)
    except ProblemError:
        path.unlink(missing_ok=True)
        raise
    path.with_suffix(".name").write_text(Path(file.filename or path.name).name[:200])
    return _queue(request, who, upload_id, options, preview)


@router.post(
    "/api/v1/ingest/backfill/{upload_id}/load",
    status_code=202,
    response_model=QueuedJob,
    summary="Import a file that was uploaded for preview",
)
def load_history(request: Request, upload_id: str, body: LoadRequest) -> QueuedJob:
    who = _uploader(request)
    _check_rights(request, who, body.source, body.mode)
    path = _find_upload(request, upload_id)
    fields = body.model_dump(exclude={"profile_id"})
    options = _with_profile(request, who, BackfillOptions(**fields), body.profile_id)
    _check_columns(path, options)
    return _queue(request, who, upload_id, options, preview=False)


def _user_sees_job(session: Session, user: SignedIn, payload: Mapping[str, Any]) -> bool:
    """ARC §9.2 scope: the job of a model version (training, re-scoring ...) is seen by users
    who may see its asset. A history import can hold any tag, and the others cover the whole
    plant: those are for the people who look after the data."""
    principal = user.session.principal
    if "version_id" in payload:
        try:
            model = model_of_version(session, int(payload["version_id"]))
        except ModelError:
            return principal.grant(Permission.VIEW, None)
        return principal.grant(Permission.VIEW, asset_path(session, model.asset_code))
    return principal.grant(Permission.REGISTRY, None)


class ImportOut(BaseModel):
    job_id: int
    filename: str | None
    user_id: int | None
    user: str | None = Field(default=None, description="null: sent by a gateway")
    status: str
    created_at: datetime
    finished_at: datetime | None
    result: dict[str, Any] | None
    error: str | None


@router.get(
    "/api/v1/ingest/backfill",
    response_model=list[ImportOut],
    summary="Recent history imports (not previews), newest first",
)
def list_imports(request: Request) -> list[ImportOut]:
    user = resolve_user(request)
    authorize(user.actor, Permission.REGISTRY, what="history imports")
    with database_of(request).session() as session:
        found = list_jobs(session, BACKFILL_JOB, 100) + list_jobs(session, HISTORY_JOB, 100)
        jobs = [j for j in found if not j.payload.get("preview")]
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        names = person_names(session, {u for j in jobs if (u := j.payload.get("user")) is not None})
    return [
        ImportOut(
            job_id=j.id,
            filename=j.payload.get("filename"),
            user_id=j.payload.get("user"),
            user=names.get(j.payload.get("user", 0)),
            status=j.status,
            created_at=j.created_at,
            finished_at=j.finished_at,
            result=dict(j.result) if j.result else None,
            error=j.last_error,
        )
        for j in jobs[:20]
    ]


@router.get(
    "/api/v1/jobs/{job_id}",
    response_model=JobView,
    tags=["jobs"],
    summary="Status, progress and result of a background job",
)
def job_status(request: Request, job_id: int) -> JobView:
    """With an ingest key: only the history imports that key started (ARC §1.2). Signed-in
    users see the jobs of the models they may see; the others are for those who look after the
    data."""
    by_key = request.headers.get("authorization", "").lower().startswith("apikey ")
    key = authenticate_api_key(request, ApiKeyScope.INGEST) if by_key else None
    user = None if key is not None else resolve_user(request)
    with database_of(request).session() as session:
        job = get_job(session, job_id)
        visible = job is not None and (
            job.payload.get("key_id") == key.id and job.type == BACKFILL_JOB
            if key is not None
            else _user_sees_job(session, user, job.payload)  # type: ignore[arg-type]
        )
    if job is None or not visible:
        raise ProblemError(404, "not_found", "Job not found")
    if key is not None:
        check_key_source(request, key, job.payload["options"]["source"])
    return JobView(
        id=job.id,
        type=job.type,
        status=job.status,
        progress=job.progress,
        attempts=job.attempts,
        result=dict(job.result) if job.result else None,
        error=job.last_error,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )
