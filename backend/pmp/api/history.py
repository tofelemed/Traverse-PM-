"""Direct history retrieval over HTTP (UC-02, FR-ING-03): the connections an administrator
configured on the server, a connection test, a tag search and the import as a job.

GET  /api/v1/ingest/history-connections                  the configured connections
POST /api/v1/ingest/history-connections/{name}/test      sign in and report
GET  /api/v1/ingest/history-connections/{name}/tags      search the system's tags
POST /api/v1/ingest/history-connections/{name}/import    queue an import or a preview

Rights are those of history imports. A connection's address and account are not shown:
they stay in the server's file.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from pmp.api.deps import database_of, resolve_user, settings_of
from pmp.api.problems import ProblemError
from pmp.core import Actor, Permission, audit_change, authorize, enqueue
from pmp.ingestion import (
    HISTORY_JOB,
    HistoryError,
    HistoryRequest,
    HistorySource,
    HistoryUnavailableError,
    OverlapMode,
    find_connection,
    load_connections,
    open_source,
)

router = APIRouter(prefix="/api/v1/ingest/history-connections", tags=["ingestion"])
MAX_ATTEMPTS = 3


class ConnectionOut(BaseModel):
    name: str
    kind: str = Field(description="pi_web_api, iotdb, sql or a plug-in's kind")
    source: str = Field(description="the gateway source its tags belong to")


class ConnectionTestOut(BaseModel):
    ok: bool
    message: str


class FoundTagOut(BaseModel):
    name: str
    unit: str
    description: str


class HistoryImportIn(BaseModel):
    start: datetime
    end: datetime
    tags: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list,
        max_length=5000,
        description="registered tag names; empty: every tag of the source",
    )
    every_s: float | None = Field(
        default=None, ge=1, le=86400, description="averages per interval; none: as recorded"
    )
    mode: OverlapMode = OverlapMode.SKIP
    preview: bool = False


class HistoryJobOut(BaseModel):
    job_id: int
    preview: bool


def _user(request: Request) -> Actor:
    actor = resolve_user(request).actor
    authorize(actor, Permission.REGISTRY, what="history imports")
    return actor


@contextmanager
def _problems() -> Iterator[None]:
    try:
        yield
    except HistoryUnavailableError as error:
        raise ProblemError(
            502, "history_unavailable", "The history system does not answer", str(error)
        ) from None
    except HistoryError as error:
        raise ProblemError(400, "history_refused", "History cannot be read", str(error)) from None


@contextmanager
def _opened(request: Request, name: str) -> Iterator[HistorySource]:
    path = settings_of(request).history_file
    with _problems():
        if name not in load_connections(path):
            raise ProblemError(404, "not_found", "History connection not found")
        source = open_source(find_connection(path, name))
        try:
            yield source
        finally:
            source.close()


@router.get("", response_model=list[ConnectionOut], summary="The configured history connections")
def list_connections(request: Request) -> list[ConnectionOut]:
    _user(request)
    with _problems():
        connections = load_connections(settings_of(request).history_file)
    return [ConnectionOut(name=c.name, kind=c.kind, source=c.source) for c in connections.values()]


@router.post(
    "/{name}/test", response_model=ConnectionTestOut, summary="Sign in to a history connection"
)
def test_connection(request: Request, name: str) -> ConnectionTestOut:
    _user(request)
    try:
        with _opened(request, name) as source:
            return ConnectionTestOut(ok=True, message=source.check())
    except ProblemError as problem:
        if problem.status == 404:
            raise
        return ConnectionTestOut(ok=False, message=problem.detail or problem.title)


@router.get(
    "/{name}/tags", response_model=list[FoundTagOut], summary="Search a history system's tags"
)
def find_tags(
    request: Request,
    name: str,
    pattern: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> list[FoundTagOut]:
    _user(request)
    with _opened(request, name) as source:
        found = source.find(pattern, limit)
    return [FoundTagOut(name=t.name, unit=t.unit, description=t.description) for t in found]


@router.post(
    "/{name}/import",
    status_code=202,
    response_model=HistoryJobOut,
    summary="Import a period of history as a background job",
)
def import_history(request: Request, name: str, body: HistoryImportIn) -> HistoryJobOut:
    actor = _user(request)
    with _problems():
        if name not in load_connections(settings_of(request).history_file):
            raise ProblemError(404, "not_found", "History connection not found")
        wanted = HistoryRequest(
            name,
            body.start,
            body.end,
            tuple(body.tags),
            timedelta(seconds=body.every_s) if body.every_s else None,
            body.mode,
        )
    payload = {
        **wanted.to_payload(),
        "filename": f"{name}, {body.start:%Y-%m-%d} to {body.end:%Y-%m-%d}",
        "user": actor.user_id,
        "preview": body.preview,
    }
    with database_of(request).session() as session:
        job_id = enqueue(session, HISTORY_JOB, payload, max_attempts=MAX_ATTEMPTS)
        if not body.preview:
            audit_change(
                session,
                actor,
                entity="history_import",
                entity_id=job_id,
                action="queue",
                before=None,
                after=wanted.to_payload(),
            )
    return HistoryJobOut(job_id=job_id, preview=body.preview)
