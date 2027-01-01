"""Limits on request bodies, checked before a body is read (ASVS 5.2, 2.10; SEC review).

The framework reads a whole form into a temporary file, or a whole JSON body into memory,
before it looks at who sent it. This middleware runs first and sees only the headers: on
the routes that accept files it checks the credentials and the free disk space, and on
every route it stops a body that is larger than the route accepts. The reverse proxy has
the same limits (deploy/Caddyfile), so most oversized requests never reach PMP.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pmp.api.deps import authenticate_api_key, resolve_user, settings_of
from pmp.api.problems import ProblemError, problem_response
from pmp.cases import MAX_ATTACHMENT_BYTES
from pmp.core import AccessDeniedError, ApiKeyScope, Permission, authorize
from pmp.registry import MAX_IMPORT_BYTES

MB = 1024 * 1024
FORM_ALLOWANCE = MB  # the other fields and the separators of a form with a file
MAX_BODY = 2 * MB  # everything that is not a file: a library export is a tenth of this

BACKFILL = "/api/v1/ingest/backfill"
SAMPLES = "/api/v1/ingest/samples"
REGISTRY_IMPORT = "/api/v1/tags/import"
_ATTACHMENTS = re.compile(r"^/api/v1/cases/\d+/attachments$")


@dataclass(frozen=True)
class _Upload:
    max_bytes: int
    permission: Permission | None  # None: depends on the case, which the route checks
    api_keys: bool = False


def _upload(request: Request) -> _Upload | None:
    """What the route accepts, if it accepts a file."""
    path = request.url.path
    if request.method != "POST":
        return None
    if path == BACKFILL:
        size = settings_of(request).backfill_max_mb * MB
        return _Upload(size + FORM_ALLOWANCE, Permission.REGISTRY, api_keys=True)
    if path == REGISTRY_IMPORT:
        return _Upload(MAX_IMPORT_BYTES + FORM_ALLOWANCE, Permission.REGISTRY)
    if _ATTACHMENTS.match(path):
        return _Upload(MAX_ATTACHMENT_BYTES + FORM_ALLOWANCE, None)
    return None


def _too_large(limit: int) -> ProblemError:
    return ProblemError(
        413, "payload_too_large", "Request too large", f"At most {limit // MB} MB is accepted here."
    )


def _check_credentials(request: Request, upload: _Upload) -> None:
    scheme = request.headers.get("authorization", "").partition(" ")[0].lower()
    if upload.api_keys and scheme == "apikey":
        authenticate_api_key(request, ApiKeyScope.INGEST)
        return
    user = resolve_user(request)
    if upload.permission is not None:
        authorize(user.actor, upload.permission, what="imports")


def _check_space(request: Request, size: int) -> None:
    """A file is first spooled to the temporary folder, and a history file is then copied
    to the artefact folder."""
    settings = settings_of(request)
    needed = size + settings.upload_reserve_mb * MB
    for folder in (Path(tempfile.gettempdir()), Path(settings.artefact_dir)):
        if folder.exists() and shutil.disk_usage(folder).free < needed:
            raise ProblemError(
                507,
                "no_space",
                "Not enough disk space",
                "The server has too little free disk space for this file. Ask an administrator.",
            )


def _declared(request: Request) -> int | None:
    length = request.headers.get("content-length", "")
    return int(length) if length.isdigit() else None


async def _limit(request: Request) -> int:
    """The most this request may send. Raises if it may not send a body at all."""
    upload = _upload(request)
    if upload is None:
        limit = MAX_BODY
    else:
        limit = upload.max_bytes
        await run_in_threadpool(_check_credentials, request, upload)
    length = _declared(request)
    if length is not None and length > limit:
        raise _too_large(limit)
    if upload is not None:
        _check_space(request, limit if length is None else length)
    return limit


class BodyLimits:
    """ASGI middleware: the checks of `_limit`, then a count of what arrives."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] in ("GET", "HEAD", "OPTIONS")
            or scope["path"] == SAMPLES  # checks the key first, then counts and logs by itself
        ):
            await self.app(scope, receive, send)
            return
        try:
            limit = await _limit(Request(scope))
        except ProblemError as error:
            await problem_response(error)(scope, receive, send)
            return
        except AccessDeniedError as error:
            refused = ProblemError(403, "forbidden", "Not allowed", str(error))
            await problem_response(refused)(scope, receive, send)
            return
        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # The framework passes an HTTPException from here on unchanged.
                    raise HTTPException(413, f"At most {limit // MB} MB is accepted here.")
            return message

        await self.app(scope, counted, send)
