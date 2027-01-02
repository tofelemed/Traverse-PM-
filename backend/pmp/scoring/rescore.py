"""Re-scoring a past period (FR-RUN-05, UCS §6.2, plan 8.7).

A re-score replaces one version's scores and sensor outputs for a period with ones
computed again from the stored samples, the version's model and its current DI limits.
It runs as a background job, an hour of cycles per transaction. The hour is written under
the same lock as the live cycle, which waits for that at most.

A re-score changes no alert, sends no notification and leaves the live runtime status
alone: the alert rules are not evaluated, so a re-scored band follows the DI limits only.
The version's latest live cycle and everything after it are never replaced, so the
current band and Health stay those of the live cycle (decision 8.7). A cycle whose samples
are gone, as when they are past their retention period, keeps the score it has.

The same work adds the cycles an outage left out (pmp.scoring.recovery), but only those.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from pmp.core import (
    Actor,
    Database,
    LockKey,
    Permission,
    audit_change,
    authorize,
    enqueue,
    lock_for_transaction,
    report_progress,
    time_problem,
)
from pmp.dataquality import SensorReading, read_sensors_over
from pmp.modelling import LoadedModel, ModelCache, ModelError, asset_path, model_of_version
from pmp.registry import outage_plan
from pmp.scoring.models import RuntimeStatusRow
from pmp.scoring.outputs import RuntimeStatus
from pmp.scoring.runtime import (
    OUTAGE_REMEMBERED,
    CycleResult,
    evaluate,
    limits_for,
    outage_at,
    references_for,
    score_record,
)
from pmp.scoring.series import refresh_scores, score_store

logger = logging.getLogger(__name__)

RESCORE_JOB = "scoring.rescore"
MAX_RESCORE_DAYS = 366
CHUNK = timedelta(hours=1)


class RescoreError(Exception):
    """A re-score that cannot be queued or run (the message says why)."""


@dataclass(frozen=True)
class RescoreRequest:
    version_id: int
    start: datetime
    end: datetime  # exclusive

    def to_payload(self) -> dict[str, Any]:
        return {
            "version_id": self.version_id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> RescoreRequest:
        return cls(
            int(payload["version_id"]),
            datetime.fromisoformat(str(payload["start"])),
            datetime.fromisoformat(str(payload["end"])),
        )

    def check(self, now: datetime) -> None:
        problem = time_problem(self.start, "the start") or time_problem(self.end, "the end")
        if problem is not None:
            raise RescoreError(problem)
        if self.start >= self.end:
            raise RescoreError("The period must end after it starts")
        if self.end > now:
            raise RescoreError("The period cannot end in the future")
        if self.end - self.start > timedelta(days=MAX_RESCORE_DAYS):
            raise RescoreError(f"At most {MAX_RESCORE_DAYS} days can be re-scored at once")


@dataclass(frozen=True)
class RescoreResult:
    version_id: int
    start: datetime
    end: datetime  # the end actually used: never past the latest live cycle
    cycles: int
    replaced: int  # score rows removed before the period was scored again
    kept: int = 0  # cycles without samples, left as they were

    def as_dict(self) -> dict[str, Any]:
        return {
            "version_id": self.version_id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "cycles": self.cycles,
            "replaced": self.replaced,
            "kept": self.kept,
        }


def queue_rescore(session: Session, actor: Actor, request: RescoreRequest, now: datetime) -> int:
    """Check and queue a re-score in the caller's transaction; returns the job ID.

    Model engineers and administrators, for models of assets they may see."""
    authorize(actor, Permission.MODELS, None, what="model re-scores")
    try:
        model = model_of_version(session, request.version_id)
    except ModelError:
        raise RescoreError(f"Model version {request.version_id} does not exist") from None
    authorize(actor, Permission.MODELS, asset_path(session, model.asset_code), what="this model")
    request.check(now)
    try:
        ModelCache().get(session, request.version_id)
    except ModelError as error:
        raise RescoreError(f"This version cannot be scored: {error}") from None
    job_id = enqueue(session, RESCORE_JOB, request.to_payload(), max_attempts=3)
    audit_change(
        session,
        actor,
        entity="model_version",
        entity_id=request.version_id,
        action="rescore",
        after={**request.to_payload(), "job_id": job_id},
    )
    return job_id


def _cycles(start: datetime, end: datetime, cycle_s: int) -> list[datetime]:
    """Cycle times in [start, end) on whole multiples of cycle_s, as the live cycle."""
    step = max(cycle_s, 1)
    first = -(-int(start.timestamp()) // step) * step
    stop = end.timestamp()
    out = []
    at = first
    while at < stop:
        out.append(datetime.fromtimestamp(at, UTC))
        at += step
    return out


def _without_samples(
    status: RuntimeStatus, readings: Mapping[int, SensorReading], cycle: datetime
) -> bool:
    return status is RuntimeStatus.INSUFFICIENT_DATA and not any(
        r.sample_ts is not None and r.sample_ts > cycle - CHUNK for r in readings.values()
    )


def _parts(
    start: datetime, end: datetime, left_out: Iterable[datetime], cycle_s: int
) -> Iterator[tuple[datetime, datetime]]:
    """[start, end) without the cycles that are left alone."""
    for cycle in left_out:
        if cycle > start:
            yield start, cycle
        start = cycle + timedelta(seconds=cycle_s)
    if start < end:
        yield start, end


def _live_end(session: Session, model: LoadedModel, end: datetime) -> datetime:
    row = session.get(RuntimeStatusRow, model.model_id)
    if row is None or row.version_id != model.version_id or row.last_cycle is None:
        return end
    return min(end, row.last_cycle)


def rescore_period(
    database: Database,
    request: RescoreRequest,
    *,
    only_missing: bool = False,
    shadow: bool = False,
    progress: Callable[..., None] = report_progress,
) -> RescoreResult:
    """Replace the version's outputs in [start, end) (see the module docstring), or with
    `only_missing` add those of the cycles that have none. With `shadow` they are the
    version's shadow scores (pmp.scoring.shadow)."""
    with database.session() as session:
        try:
            model = ModelCache().get(session, request.version_id)
        except ModelError as error:
            raise RescoreError(f"This version cannot be scored: {error}") from None
        limits = limits_for(session, model)
        end = _live_end(session, model, request.end)
        outages = outage_plan(session, request.start - OUTAGE_REMEMBERED, [model.asset_id])
    references = references_for([model])
    tag_ids = {*model.tag_ids.values(), *model.filter_tag_ids.values()}
    cycles = _cycles(request.start, end, model.cycle_s)
    version = (model.model_id, model.version_id)
    replaced = done = passed = kept = 0
    chunk_start = request.start
    while chunk_start < end:
        chunk_end = min(chunk_start + CHUNK, end)
        with database.session() as session:
            store, records = score_store(session, shadow=shadow), []
            no_samples: list[datetime] = []
            wanted = [c for c in cycles if chunk_start <= c < chunk_end]
            passed += len(wanted)
            if only_missing:
                there = store.scored(model.model_id, model.version_id, chunk_start, chunk_end)
                wanted = [c for c in wanted if c not in there]
            settling = model.settling(session, wanted)
            for cycle, readings in read_sensors_over(
                session, wanted, tag_ids, references=references
            ):
                outage = outage_at(session, outages, model, cycle)
                status, reason, output = evaluate(
                    model,
                    readings,
                    limits,
                    settling=outage.settling or cycle in settling,
                    sensor_alerts={},
                    outage=outage.reason,
                )
                if not only_missing and _without_samples(status, readings, cycle):
                    no_samples.append(cycle)
                    continue
                result = CycleResult(
                    model.model_id, model.version_id, cycle, status, reason, output, False
                )
                records.append(score_record(model, result, readings))
            lock_for_transaction(session, LockKey.SCORE_CYCLE, model.version_id)
            if only_missing:
                done += store.fill(*version, chunk_start, chunk_end, records)
            else:
                for a, b in _parts(chunk_start, chunk_end, no_samples, model.cycle_s):
                    part = [r for r in records if a <= r.ts < b]
                    replaced += store.replace(*version, a, b, part)
                done += len(records)
                kept += len(no_samples)
        progress(100 * passed / max(len(cycles), 1), cycles=done)
        chunk_start = chunk_end
    if end > request.start:
        refresh_scores(database, request.start, end, version, shadow=shadow)
    logger.info(
        "%s version %s from %s to %s: %s cycles",
        "Scored in shadow" if shadow else "Added missed cycles of" if only_missing else "Re-scored",
        model.version_id,
        request.start,
        end,
        done,
    )
    return RescoreResult(model.version_id, request.start, end, done, replaced, kept)


def make_rescore_handler(
    database: Database, *, only_missing: bool = False
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The worker's handler for re-score jobs, or for the cycles an outage left out."""

    def handle(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        request = RescoreRequest.from_payload(payload)
        # A clock that was ahead for a while queues a recovery of cycles that are still to come.
        request = replace(request, end=min(request.end, datetime.now(UTC)))
        return rescore_period(database, request, only_missing=only_missing).as_dict()

    return handle
