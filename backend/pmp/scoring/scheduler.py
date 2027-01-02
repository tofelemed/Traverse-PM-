"""The scoring scheduler (FR-RUN-01, ARC §5.1): one leader, cycles on the wall clock.

Only one worker schedules at a time: the leader holds the SCHEDULER advisory lock on its
own connection, and if it dies PostgreSQL releases the lock so another worker takes over.

Each model's cycle times are whole multiples of its cycle (default 60 s, minimum 10 s).
Cycle T is scored once T + grace has passed, so late gateway samples are still included.
The grace is 3 s by default (PMP_SCORING_GRACE_S), which leaves 2 s for scoring and delivery
if a score is to be on the screens within one cycle plus 5 s (NFR-PERF-02, AC-05; `make
perf-latency`). So the scheduler wakes at the moment a cycle is due, and leaves what can
wait to the quiet time between two cycles. A source that sends late can have its own grace
(`pmp ingest grace`), and a model waits for the longest grace among its sensors' sources.
Only the latest due cycle is scored (ARC §5.1). Cycles missed during an outage are added
by a background job (pmp.scoring.recovery), without alerts for a time that is over.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from pmp.alerting import (
    close_ruleless_alerts,
    expire_shelves,
    sync_out_of_service,
    zone_alert_models,
)
from pmp.calculated import calculate_due, calculated_graces
from pmp.core import (
    RETENTION_JOB,
    SCORING_STATE,
    Database,
    EventBus,
    LockKey,
    RetainedTable,
    RetentionPlan,
    apply_retention,
    enqueue,
    holds_advisory_lock,
    record_state,
    retention_due,
    try_advisory_lock,
)
from pmp.dataquality import forget_later_statuses, read_sensors
from pmp.ingestion import SAMPLES, source_graces
from pmp.modelling import ActiveVersion, LoadedModel, ModelCache, ModelError, list_active_versions
from pmp.registry import list_tags, tag_sources
from pmp.scoring.drift import queue_drift_check
from pmp.scoring.recovery import clock_was_ahead, forget_last_cycle
from pmp.scoring.runtime import (
    CycleResult,
    InService,
    last_cycles,
    mark_out_of_service,
    references_for,
    score_models,
)
from pmp.scoring.shadow import SHADOW_EVERY, queue_shadow

logger = logging.getLogger(__name__)
MIN_CYCLE_S = 10
# The time series retention applies to, each named by its owner (ARC §4, §6.3).
SCORE_TABLES = (
    RetainedTable("score", "score_1h", counted="status"),
    RetainedTable("sensor_output", "sensor_output_1h", counted="dq_status"),
    RetainedTable("shadow_score", "shadow_score_1h", counted="status"),
    RetainedTable("shadow_sensor_output", "shadow_sensor_output_1h", counted="dq_status"),
)
RETAINED_TABLES = (SAMPLES, *SCORE_TABLES)
OVERRUN_SHARE = 0.5  # ARC §10.3: a cycle overruns past half its length
KEEP_EVERY = timedelta(seconds=10)  # alerts follow rules and models that changed
KEEP_LATEST = timedelta(seconds=60)  # also when every look at the clock finds a cycle due
WAKE_S = 0.002  # after the moment a cycle is due: clocks are not read at the same instant
STATUS_CYCLE_S = 60  # sensors no deployed model scores are checked on this cycle


def latest_due_cycle(now: datetime, cycle_s: int, grace_s: int) -> datetime:
    """The newest cycle time T with T + grace <= now."""
    cycle_s = max(MIN_CYCLE_S, cycle_s)
    seconds = int((now - timedelta(seconds=grace_s)).timestamp()) // cycle_s * cycle_s
    return datetime.fromtimestamp(seconds, tz=UTC)


class Scheduler:
    def __init__(
        self,
        database: Database,
        *,
        grace_s: int = 3,
        bus: EventBus | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        poll_s: float = 1.0,
        retention_months: int | None = None,
        alive: Callable[[], None] = lambda: None,
    ) -> None:
        """`retention_months`: apply data retention once a day (the worker passes
        PMP_RETENTION_MONTHS as the default); None leaves retention off. `alive` is called
        after every tick that worked, and while another worker leads."""
        self.database = database
        self.alive = alive
        self.retention_months = retention_months
        self.grace_s = grace_s
        self.bus = bus or EventBus()
        self.clock = clock
        self.poll_s = poll_s
        self.cache = ModelCache(self.bus)
        self._last: dict[int, datetime] | None = None
        self._deployed: list[tuple[int, int]] = []  # model and version
        self._zone_alerts: dict[int, int] = {}  # as they were when the above last changed
        self._kept: datetime | None = None
        self._rhythm: set[tuple[int, int]] = set()  # cycle and grace of the active versions
        self._swept: datetime | None = None
        self._retention_queued: datetime | None = None
        self._shadow_queued: datetime | None = None
        self._drift_looked: datetime | None = None

    def tick(self) -> list[CycleResult]:
        """Score every model whose latest due cycle has not been scored yet."""
        now = self.clock()
        with self.database.session() as session:
            active = list_active_versions(session)
            if self._last is None:
                self._last = last_cycles(session)
        last = self._last
        # With any grace at all: whether it is worth asking for the graces.
        may_be_due = any(
            (previous := last.get(v.version_id)) is None
            or latest_due_cycle(now, v.cycle_s, 0) != previous
            for v in active
        )
        mark_out_of_service(self.database, (v.model_id for v in active))
        self._alert_housekeeping(now, active, may_be_due)
        self._retention(now)
        self._shadow(now)
        self._drift(now)
        self._calculate(now)  # first: the models read these values at the same cycle

        graces = self._graces(active) if may_be_due else {}
        if may_be_due:
            self._rhythm = {
                (v.cycle_s, graces.get(v.version_id, self.grace_s))
                for v in active
                if v.status.value == "Deployed"
            }
        due: dict[datetime, list[ActiveVersion]] = defaultdict(list)
        ahead: list[int] = []
        for version in active if may_be_due else ():
            grace = graces.get(version.version_id, self.grace_s)
            cycle = latest_due_cycle(now, version.cycle_s, grace)
            previous = last.get(version.version_id)
            if previous and clock_was_ahead(previous, cycle, version.cycle_s):
                logger.warning(
                    "Version %s was last scored at %s, which is in the future: the clock of "
                    "this server was ahead. Scoring goes on with the present cycle.",
                    version.version_id,
                    previous,
                )
                ahead.append(version.version_id)
                previous = None
            if previous is None or cycle > previous:
                due[cycle].append(version)
        swept = latest_due_cycle(now, STATUS_CYCLE_S, self.grace_s)
        if self._swept is None or clock_was_ahead(self._swept, swept, STATUS_CYCLE_S):
            self._swept = None  # after a start, and when the clock is right again
        if ahead or self._swept is None:
            with self.database.session() as session:
                forget_last_cycle(session, ahead)
                forget_later_statuses(session, now)
        results: list[CycleResult] = []
        started = time.monotonic()
        for cycle in sorted(due):
            batch = score_models(
                self.database,
                cycle,
                due[cycle],
                self.cache,
                bus=self.bus,
                service=InService(active, self._zone_alerts),
            )
            for version in due[cycle]:
                last[version.version_id] = cycle
            results += batch
        if results:
            self._record_duration(now, time.monotonic() - started, active, len(results))
        self._sweep_statuses(now, active)
        return results

    def _record_duration(
        self, now: datetime, seconds: float, active: list[ActiveVersion], scored: int
    ) -> None:
        """ARC §10.3: the web role shows a cycle overrun (over half the shortest cycle) and
        serves the duration as a metric; only the scheduler can measure it."""
        cycle_s = min(v.cycle_s for v in active)
        try:
            with self.database.session() as session:
                data = {"duration_s": round(seconds, 3), "cycle_s": cycle_s, "models": scored}
                record_state(session, SCORING_STATE, data, now)
        except Exception:
            logger.exception("Recording the scoring duration failed")
        if seconds > OVERRUN_SHARE * cycle_s:
            logger.warning("Scoring took %.1f s, over half of the %s s cycle", seconds, cycle_s)

    def _graces(self, active: list[ActiveVersion]) -> dict[int, int]:
        """Each version's grace: the longest of its sensors' sources (ARC §5.1); a calculated
        sensor waits for those of its inputs."""
        try:
            with self.database.session() as session:
                per_source = source_graces(session)
                if not per_source:
                    return {}
                waits = calculated_graces(session)
                tags_of: dict[int, list[int]] = {}
                for version in active:
                    try:
                        model = self.cache.get(session, version.version_id)
                    except ModelError:
                        continue
                    tags_of[version.version_id] = list(model.tag_ids.values())
                sources = tag_sources(session, {t for ids in tags_of.values() for t in ids})
                return {
                    version_id: max(
                        (
                            waits.get(t, per_source.get(sources[t], self.grace_s))
                            for t in ids
                            if t in sources
                        ),
                        default=self.grace_s,
                    )
                    for version_id, ids in tags_of.items()
                }
        except Exception:
            logger.exception("Reading the sources' grace failed; using the default")
            return {}

    def _calculate(self, now: datetime) -> None:
        """The calculated values due by now. Without them the models are scored all the same:
        the last value holds for a few minutes, then the sensor is stale."""
        try:
            calculate_due(self.database, now, self.grace_s)
        except Exception:
            logger.exception("Calculating the calculated values failed; trying again next tick")

    def _sweep_statuses(self, now: datetime, active: list[ActiveVersion]) -> None:
        """FR-DQ-02: every registered sensor shows its current NE 107 status. Sensors of
        Deployed models are checked by their scoring cycle; every other sensor (paused or
        retired models, or none yet) is checked here once a minute, so no status goes
        stale (plan 6.7). Paused models' training statistics still apply to their sensors.
        A calculated value is no instrument: without a model it has no status.
        """
        cycle = latest_due_cycle(now, STATUS_CYCLE_S, self.grace_s)
        if self._swept is not None and cycle <= self._swept:
            return
        self._swept = cycle
        try:
            with self.database.session() as session:
                scored: set[int] = set()
                paused: list[LoadedModel] = []
                for version in active:
                    try:
                        model = self.cache.get(session, version.version_id)
                    except ModelError:
                        continue
                    if version.status.value == "Deployed":
                        scored |= {*model.tag_ids.values(), *model.filter_tag_ids.values()}
                    else:
                        paused.append(model)
                tags = list_tags(session)
                rest = [t.id for t in tags if t.id not in scored and not t.calculated]
                if rest:
                    read_sensors(
                        session, cycle, rest, references=references_for(paused), bus=self.bus
                    )
        except Exception:
            logger.exception("Sensor status check failed; trying again next minute")

    def _retention(self, now: datetime) -> None:
        """NFR-DATA-01: the leader queues the daily retention run as a job (ARC §6.3), so
        deleting old data never holds up a scoring cycle."""
        if self.retention_months is None:
            return
        if self._retention_queued and abs(now - self._retention_queued) < timedelta(hours=1):
            return
        try:
            with self.database.session() as session:
                if retention_due(session, now):
                    enqueue(session, RETENTION_JOB, {"default_raw_months": self.retention_months})
                    self._retention_queued = now
        except Exception:
            logger.exception("Queuing the retention run failed; trying again on a later tick")

    def _shadow(self, now: datetime) -> None:
        """Versions waiting to be deployed are scored in shadow by a job each, once an
        hour, so they never hold up a scoring cycle (pmp.scoring.shadow)."""
        if self._shadow_queued and abs(now - self._shadow_queued) < SHADOW_EVERY:
            return
        self._shadow_queued = now
        try:
            with self.database.session() as session:
                queue_shadow(session)
        except Exception:
            logger.exception("Queuing the shadow scores failed; trying again next hour")

    def _drift(self, now: datetime) -> None:
        """The daily check that each model still fits its machine (pmp.scoring.drift)."""
        if self._drift_looked and abs(now - self._drift_looked) < timedelta(hours=1):
            return
        self._drift_looked = now
        try:
            with self.database.session() as session:
                queue_drift_check(session, now)
        except Exception:
            logger.exception("Queuing the drift check failed; trying again next hour")

    def _alert_housekeeping(
        self, now: datetime, active: list[ActiveVersion], scoring: bool
    ) -> None:
        """Shelving that has run out ends, and alerts follow their model in and out of
        service (paused or retired models; UC-10). The latter at once when a model changed;
        otherwise, for what nobody announces, now and then between two cycles."""
        deployed = [(v.model_id, v.version_id) for v in active if v.status.value == "Deployed"]
        with self.database.session() as session:
            changes = expire_shelves(session, now)
        for change in changes:
            self.bus.publish(change)
        since = now - self._kept if self._kept is not None else None
        if (
            since is not None
            and deployed == self._deployed
            and timedelta() <= since < (KEEP_LATEST if scoring else KEEP_EVERY)
        ):
            return
        with self.database.session() as session:  # its own locks, in the order of the alerts
            changes = sync_out_of_service(session, [model_id for model_id, _ in deployed], now)
            changes += close_ruleless_alerts(session, now)
            if deployed != self._deployed:
                self._zone_alerts = zone_alert_models(session)
        self._kept, self._deployed = now, deployed
        for change in changes:
            self.bus.publish(change)

    def _pause(self) -> float:
        """Seconds to the next poll, or to the next cycle if one is due before it."""
        now = self.clock()
        due = [
            (latest_due_cycle(now, cycle_s, grace) - now).total_seconds()
            + max(MIN_CYCLE_S, cycle_s)
            + grace
            + WAKE_S
            for cycle_s, grace in self._rhythm
        ]
        return max(WAKE_S, min([self.poll_s, *due]))

    def run_forever(self, stop: threading.Event) -> None:
        """Lead while holding the lock, ticking until stopped. If the lock connection
        drops, PostgreSQL releases the lock: this worker stops leading (checked before
        every tick) and waits to take it again, so two workers never lead at once.
        Closing the connection on the way out releases the lock for another worker."""
        while not stop.is_set():
            try:
                self._lead(stop)
            except Exception:
                logger.exception("Scheduler connection failed; trying to lead again")
                stop.wait(5.0)
        logger.info("Scoring scheduler stopped")

    def _lead(self, stop: threading.Event) -> None:
        with self.database.engine.connect() as connection:
            while not stop.is_set() and not try_advisory_lock(connection, LockKey.SCHEDULER):
                self.alive()
                stop.wait(5.0)
            if stop.is_set():
                return
            logger.info("Scoring scheduler started as the leader")
            while not stop.is_set():
                if not holds_advisory_lock(connection, LockKey.SCHEDULER):
                    logger.warning("Scheduler lost its leader lock; stepping down")
                    self._last = None  # re-read the last cycles when leading again
                    return
                try:
                    self.tick()
                    self.alive()
                except Exception:
                    logger.exception("Scoring tick failed; trying again next tick")
                stop.wait(self._pause())


def make_retention_handler(
    database: Database,
    plan: RetentionPlan | None = None,
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The worker's handler for the daily retention job."""
    plan = plan or RetentionPlan(tables=(SAMPLES,), scores=SCORE_TABLES)

    def handle(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        with database.session() as session:
            summary = apply_retention(
                session,
                datetime.now(UTC),
                int(payload.get("default_raw_months", 24)),
                plan.tables,
                scores=plan.scores,
                records=plan.records,
                files=plan.files,
                folders=plan.folders,
                kept=plan.kept(session),
            )
        return {"summary": summary}

    return handle
