"""POST /api/v1/ingest/samples: the OT gateway's REST batch interface (ARC-001 §7.1.1).
GET /api/v1/ingest/health: ingestion health for administrators (FR-ING-07, plan 8.7).

Order of checks: authentication and scope (nothing is read before the key is valid),
rate limit, body size, gzip, JSON and schema, sample count. Only then is the batch
stored, and it is committed before 202 is returned (NFR-REL-01).
"""

from __future__ import annotations

import gzip
import json
import zlib
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import OperationalError

from pmp.api.deps import (
    SignedIn,
    authenticate_api_key,
    check_key_source,
    database_of,
    settings_of,
    signed_in,
)
from pmp.api.problems import ProblemError
from pmp.api.ratelimit import RateLimiter, retry_after_header
from pmp.core import ApiKeyScope, Database, Permission, authorize
from pmp.ingestion import (
    KAFKA_TRANSPORT,
    MAX_BODY_BYTES,
    MAX_SAMPLES,
    MQTT_TRANSPORT,
    BatchIn,
    TransportView,
    accepted_between,
    broker_config,
    check_broker,
    count_rejections,
    get_transport,
    ingest_batch,
    ingestion_health,
    kafka_config,
    list_rejections,
    log_rejection,
    server_now,
)

router = APIRouter(prefix="/api/v1/ingest", tags=["ingestion"])

User = Annotated[SignedIn, Depends(signed_in)]
STATE_TRUSTED = timedelta(minutes=2)
MAX_DECOMPRESSED_BYTES = 10 * MAX_BODY_BYTES  # guard against compression bombs


class RejectedItem(BaseModel):
    index: int
    reason: str


class IngestResponse(BaseModel):
    accepted: int
    rejected: list[RejectedItem]


def _too_large(detail: str) -> ProblemError:
    return ProblemError(
        413,
        "payload_too_large",
        "Batch too large",
        detail,
        max_samples=MAX_SAMPLES,
        max_bytes=MAX_BODY_BYTES,
    )


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _too_large(f"The request body is over {MAX_BODY_BYTES} bytes.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise _too_large(f"The request body is over {MAX_BODY_BYTES} bytes.")
    if request.headers.get("content-encoding", "").lower() == "gzip":
        try:
            decompressor = zlib.decompressobj(wbits=31)
            data = decompressor.decompress(bytes(body), MAX_DECOMPRESSED_BYTES)
            if decompressor.unconsumed_tail:
                raise _too_large("The decompressed body is too large.")
            return data
        except (zlib.error, gzip.BadGzipFile) as error:
            raise ProblemError(400, "invalid_payload", "Invalid gzip body", str(error)) from None
    return bytes(body)


def _parse(body: bytes) -> BatchIn:
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ProblemError(400, "invalid_payload", "Body is not valid JSON", str(error)) from None
    except RecursionError:
        raise ProblemError(400, "invalid_payload", "Body is nested too deeply") from None
    samples = payload.get("samples") if isinstance(payload, dict) else None
    if isinstance(samples, list) and len(samples) > MAX_SAMPLES:
        raise _too_large(f"The batch has more than {MAX_SAMPLES} samples.")
    try:
        return BatchIn.model_validate(payload)
    except ValidationError as error:
        errors = [
            {"location": ".".join(str(p) for p in e["loc"]), "message": e["msg"]}
            for e in error.errors(include_url=False)
        ]
        raise ProblemError(
            400,
            "invalid_payload",
            "Batch does not match the schema",
            "Nothing was stored. See 'errors'.",
            errors=errors[:50],
        ) from None


@router.post(
    "/samples",
    status_code=202,
    response_model=IngestResponse,
    summary="Accept a batch of samples from the OT gateway",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": BatchIn.model_json_schema()}},
        }
    },
    responses={
        400: {"description": "Schema error; nothing stored"},
        401: {"description": "Missing or invalid API key"},
        403: {"description": "Key lacks the 'ingest' scope, or may not send for this source"},
        413: {"description": "Over 10,000 samples or 5 MB"},
        429: {"description": "Rate limit; see Retry-After"},
        503: {"description": "Database unavailable; retry later"},
    },
)
async def ingest_samples(request: Request) -> dict[str, Any]:
    try:
        key = await run_in_threadpool(authenticate_api_key, request, ApiKeyScope.INGEST)
    except OperationalError:
        raise _unavailable() from None
    limiter: RateLimiter = request.app.state.ingest_rate_limiter
    wait = limiter.acquire(key.id)
    if wait > 0:
        raise ProblemError(
            429,
            "rate_limited",
            "Too many requests",
            headers={"Retry-After": retry_after_header(wait)},
        )

    database = database_of(request)
    try:
        batch = _parse(await _read_body(request))
        check_key_source(request, key, batch.source)
    except ProblemError as error:
        # PHI-001 §15: nothing is dropped silently, a refused batch too.
        await run_in_threadpool(_log_refused_batch, database, key.name, error)
        raise
    late_window = timedelta(days=settings_of(request).late_data_days)

    def store() -> dict[str, Any]:
        with database.session() as session:
            result = ingest_batch(session, batch, now=server_now(session), late_window=late_window)
        return result.as_response()  # committed: the samples are durable

    try:
        return await run_in_threadpool(store)
    except OperationalError:
        raise _unavailable() from None


_REFUSED_BATCH = {413: "too_large", 403: "source_not_allowed"}


def _log_refused_batch(database: Database, key_name: str, error: ProblemError) -> None:
    try:
        with database.session() as session:
            log_rejection(
                session,
                source=f"api key {key_name}",
                transport="rest",
                reason=_REFUSED_BATCH.get(error.status, "malformed"),
                now=server_now(session),
                detail=f"{error.title}: {error.detail}" if error.detail else error.title,
            )
    except OperationalError:
        pass  # the database is down: the 400 still reaches the gateway


def _unavailable() -> ProblemError:
    return ProblemError(
        503,
        "unavailable",
        "Database unavailable",
        "Nothing was stored. Retry later.",
        headers={"Retry-After": "10"},
    )


class SourceHealthOut(BaseModel):
    source: str
    last_received_at: datetime | None
    last_sample_ts: datetime | None
    accepted_total: int
    rejected_total: int
    per_minute: float = Field(description="samples accepted per minute, last 5 minutes")
    interval_s: int = Field(description="the shortest scan interval of its tags")
    tags: int
    stale: bool = Field(description="nothing received for more than 2 scan intervals")
    stale_after_s: int
    topic: str | None = Field(default=None, description="where this source's messages arrive")
    skew_s: float | None = Field(description="receive time minus the newest sample time")
    skewed: bool = Field(description="clock skew above 60 s (ARC T-02)")
    refused_since: datetime | None = Field(
        default=None, description="set while every sample is refused, for longer than stale_after_s"
    )
    refused_reason: str | None = None


class TagHealthOut(BaseModel):
    tag_id: int
    source: str
    source_name: str
    asset_code: str
    interval_s: int
    last_sample_ts: datetime | None
    stale: bool


class BrokerOut(BaseModel):
    configured: bool = Field(description="a broker URL is set (PMP_MQTT_URL)")
    url: str | None
    tls: bool | None = Field(
        default=None, description="the connection is encrypted (PHI-001 §5.1: TLS on 8883)"
    )
    topic: str | None
    connected: bool
    last_message_at: datetime | None
    last_error: str | None
    updated_at: datetime | None


class IngestionHealthOut(BaseModel):
    checked_at: datetime
    sources: list[SourceHealthOut]
    tags: list[TagHealthOut]
    broker: BrokerOut
    results: BrokerOut  # the Kafka cluster with the results of other applications
    topic_prefix: str
    accepted_24h: int = Field(description="samples accepted in the last 24 h")
    rejected_24h: int = Field(description="refusals in the reject log in the last 24 h")


class RejectOut(BaseModel):
    received_at: datetime
    source: str
    transport: str
    tag: str | None
    sample_ts: datetime | None
    value: float | None
    reason: str
    detail: str | None


class BrokerTestOut(BaseModel):
    ok: bool
    message: str


def _connected(state: TransportView | None, now: datetime) -> bool:
    """The worker confirms the connection every 15 s; without that it is not known."""
    return state is not None and state.connected and now - state.updated_at < STATE_TRUSTED


@router.get(
    "/health",
    response_model=IngestionHealthOut,
    summary="Ingestion health per source and tag (model engineers and administrators, FR-ING-07)",
)
def get_ingestion_health(request: Request, user: User) -> IngestionHealthOut:
    config, cluster = broker_config(settings_of(request)), kafka_config(settings_of(request))
    with database_of(request).session() as session:
        now = server_now(session)
        health = ingestion_health(session, user.actor, now)
        state = get_transport(session, MQTT_TRANSPORT)
        reader = get_transport(session, KAFKA_TRANSPORT)
        accepted = sum(accepted_between(session, now - timedelta(hours=24), now).values())
        rejected = count_rejections(session, now - timedelta(hours=24))
    return IngestionHealthOut(
        broker=BrokerOut(
            configured=config is not None,
            url=config.display_url if config else (state.url if state else None),
            tls=config.tls if config else None,
            topic=config.topic if config else (state.topic if state else None),
            connected=bool(config and _connected(state, now)),
            last_message_at=state.last_message_at if state else None,
            last_error=state.last_error if state else None,
            updated_at=state.updated_at if state else None,
        ),
        results=BrokerOut(
            configured=cluster is not None,
            url=cluster.servers if cluster else None,
            tls=cluster.encrypted if cluster else None,
            topic=", ".join(cluster.topics) if cluster else None,
            connected=bool(cluster and _connected(reader, now)),
            last_message_at=reader.last_message_at if reader else None,
            last_error=reader.last_error if reader else None,
            updated_at=reader.updated_at if reader else None,
        ),
        topic_prefix=settings_of(request).mqtt_topic_prefix,
        accepted_24h=accepted,
        rejected_24h=rejected,
        checked_at=health.checked_at,
        sources=[
            SourceHealthOut(
                **asdict(s),
                stale_after_s=int(s.stale_after.total_seconds()),
                topic=config.topic_of(s.source) if config else None,
            )
            for s in health.sources
        ],
        tags=[TagHealthOut(**asdict(t)) for t in health.tags],
    )


@router.get(
    "/rejects",
    response_model=list[RejectOut],
    summary="The reject log, newest first (model engineers and administrators)",
)
def get_rejects(request: Request, user: User, limit: int = 100) -> list[RejectOut]:
    authorize(user.actor, Permission.REGISTRY, what="the reject log")
    with database_of(request).session() as session:
        rows = list_rejections(session, max(1, min(limit, 1000)))
    return [RejectOut(**asdict(r)) for r in rows]


@router.post(
    "/broker/test",
    response_model=BrokerTestOut,
    summary="Connect once to the configured MQTT broker (administrators)",
)
def post_broker_test(request: Request, user: User) -> BrokerTestOut:
    authorize(user.actor, Permission.ADMINISTRATION, what="the broker test")
    config = broker_config(settings_of(request))
    if config is None:
        return BrokerTestOut(ok=False, message="No broker is configured (PMP_MQTT_URL)")
    ok, message = check_broker(config)
    return BrokerTestOut(ok=ok, message=message)
