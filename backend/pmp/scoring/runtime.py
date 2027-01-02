"""One scoring cycle (FR-RUN-01 to -04, UCS §6.2 and Figure 5, ARC §5.1).

For every deployed model at cycle time T (during a planned outage only step 1 and 6, with the
status "Not in operating mode" and the outage as its reason):

1. Read each sensor's latest sample at or before T (sample-and-hold) and run the
   data-quality rules with the model's training statistics (pmp.dataquality).
2. Coverage below 70 % or a required sensor unusable -> "Insufficient data", Unknown
   (checked first, as in UCS Figure 5: if the data stops, the status says so).
3. Not in the operating mode -> status "Not in operating mode", Health Unknown.
4. Otherwise scale, predict every sensor from the usable ones, and compute residual, q, z,
   DI, contributions, Health and band (pmp.scoring.outputs).
5. Evaluate the model's alert rules (pmp.alerting) on DI and each usable sensor's |z|; the
   band then follows the DI limits and the active sensor alerts (UCS §6.5). The limits
   beside the model (pmp.scoring.fixed_limits) are judged with them, and also in a cycle that
   is not scored, unless the equipment is known to stand.
6. Write the score, the sensor outputs, the runtime status and the alert changes in one
   transaction, with a NOTIFY for the live stream (5.3).

A completed cycle is never scored again, so a cycle run twice after a crash creates no
duplicates, and late data never changes a past score. With IoTDB the score and outputs are
written before that transaction, which then marks the cycle as completed (pmp.scoring.series).
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from itertools import islice
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from pmp.alerting import (
    AlertChanged,
    AlertRuleView,
    CycleInput,
    LimitCheck,
    RuleKind,
    Source,
    evaluate_cycles,
    list_alert_rules,
    list_rules_of_models,
    zone_alert_models,
)
from pmp.alerting import Severity as AlertSeverity
from pmp.core import (
    Database,
    Event,
    EventBus,
    LockKey,
    TimeSeriesError,
    lock_for_transaction,
    log_context,
    notify,
    plant_zone,
)
from pmp.dataquality import MIN_COVERAGE, Reference, Rule, SensorReading, read_sensors
from pmp.modelling import (
    ActiveVersion,
    LoadedModel,
    ModelCache,
    ModelError,
    RunningSignal,
    Settling,
    list_active_versions,
    outside_duty,
    parse_expression,
    read_start,
    settling_at,
    start_value,
)
from pmp.registry import OutagePlan, outage_plan, tag_limits
from pmp.scoring.fixed_limits import (
    Watched,
    limit_checks,
    stands,
    watched,
    zone_health,
    zone_value,
)
from pmp.scoring.models import RuntimeStatusRow
from pmp.scoring.outputs import (
    Band,
    Limits,
    ModelOutput,
    RuntimeStatus,
    ScoringError,
    SensorInput,
    SensorLimits,
    Severity,
    band_for,
    compute_outputs,
    health_of,
)
from pmp.scoring.recovery import queue_recovery
from pmp.scoring.series import is_new, score_store
from pmp.scoring.store import LatestScore, OutputRecord, ScoreRecord

logger = logging.getLogger(__name__)
# A fault of a database, not of a model. Nothing may be stored of it: the scheduler tries the
# cycle again, and a stored "Error" would stay for good.
TRY_AGAIN = (TimeSeriesError, OperationalError, InterfaceError, PoolTimeoutError)
SENSORS_AT_ONCE = 500
READ_AHEAD = 2  # groups whose sensors are read at the same time
MODELS_AT_ONCE = 50  # a group's alerts stay locked until it is written: keep that short
OUTSIDE_DUTY = "Outside the trained duty"  # how the reason of such a cycle begins
OUTSIDE_MODE = "Outside the operating-mode filter"
SETTLING = "Settling after a start"
PLANNED_OUTAGE = "Planned outage"  # how the reason of a cycle during one begins
# How long an outage that is over is still read: its equipment may stay stopped after the
# planned end, and then settles and has its alerts judged again. Longer than any settling time.
OUTAGE_REMEMBERED = timedelta(days=30)


@dataclass(frozen=True, kw_only=True)
class ScoreComputed(Event):
    model_id: int
    version_id: int
    ts: datetime
    status: RuntimeStatus
    band: Band
    di: float | None
    health: float | None
    coverage: float


@dataclass(frozen=True)
class CycleResult:
    model_id: int
    version_id: int
    ts: datetime
    status: RuntimeStatus
    reason: str | None
    output: ModelOutput | None
    written: bool  # False when this cycle had already been scored
    alerts: tuple[AlertChanged, ...] = ()
    settling_until: datetime | None = None  # while it is not scored because it settles

    @property
    def band(self) -> Band:
        return self.output.band if self.output else Band.UNKNOWN

    def event(self) -> ScoreComputed:
        output = self.output
        return ScoreComputed(
            model_id=self.model_id,
            version_id=self.version_id,
            ts=self.ts,
            status=self.status,
            band=self.band,
            di=output.di if output else None,
            health=output.health if output else None,
            coverage=output.coverage if output else 0.0,
        )


# ------------------------------------------------------------------ pure evaluation


def limits_for(session: Session, model: LoadedModel) -> Limits:
    """The model's active limits: its DI rule and sensor |z| rules (pmp.alerting)."""
    return _limits_from(model, list_alert_rules(session, model.model_id))


def _limits_from(model: LoadedModel, rules: Iterable[AlertRuleView]) -> Limits:
    names = {tag_id: name for name, tag_id in model.tag_ids.items()}
    di = None
    sensors: dict[str, SensorLimits] = {}
    for rule in rules:
        spec = rule.spec
        if not spec.enabled:
            continue
        if spec.kind is RuleKind.DI:
            di = (spec.warning, spec.alert)
        elif spec.tag_id in names:
            sensors[names[spec.tag_id]] = SensorLimits(spec.warning, spec.alert)
    if di is None:
        raise ScoringError("The model has no enabled DI alert rule")
    return Limits(di_warning=di[0], di_alert=di[1], sensors=sensors)


STEADY = Reference(range=None, std=0.0)


def references_for(models: Iterable[LoadedModel]) -> dict[int, Reference]:
    """Training statistics per tag for the data-quality rules. Pass models oldest
    deployment first: a tag in several models takes the latest one's statistics.

    A tag that only an operating-mode filter reads, such as a controller's mode, is steady
    by nature: it gets a spread of zero, so the flatline rule does not apply to it. Training
    judges it the same way, over the cycles in operating mode."""
    models = list(models)
    refs = {t: STEADY for model in models for t in model.filter_tag_ids.values()}
    for model in models:
        for name in model.sensors:
            refs[model.tag_ids[name]] = Reference(
                range=model.scales[name].range,
                std=model.training_std.get(name),
                scatter=model.training_scatter.get(name),
            )
    return refs


def deployed_references(session: Session, cache: ModelCache) -> dict[int, Reference]:
    """Training statistics of every Deployed model's sensors, so data-quality previews and
    status checks judge spikes and flatlines exactly as the scoring cycle does."""
    loaded = []
    for version in sorted(list_active_versions(session), key=lambda v: v.version_id):
        if version.status.value != "Deployed":
            continue
        try:
            loaded.append(cache.get(session, version.version_id))
        except ModelError:
            logger.warning(
                "Model version %s cannot load; its sensors use the instrument range",
                version.version_id,
            )
    return references_for(loaded)


def _usable_value(reading: SensorReading | None) -> float | None:
    if reading is None or reading.value is None or not math.isfinite(reading.value):
        return None
    return reading.value if reading.state.usable else None


def _stopped(model: LoadedModel, readings: Mapping[int, SensorReading]) -> str | None:
    """The operating-mode filter that says the equipment is not in its mode; None: it is, or
    its tags do not tell. A flatlined value tells too: the current of a stopped motor does not
    move, which the flatline rule would reject."""
    values = {}
    for name, tag_id in model.filter_tag_ids.items():
        reading = readings.get(tag_id)
        tells = reading is not None and (
            reading.state.usable or reading.state.rule is Rule.FLATLINE
        )
        values[name] = _value(reading) if tells else None
    for text in model.mode_filters:
        expression = parse_expression(text)
        known = all(values.get(name) is not None for name in expression.names)
        if known and not expression.evaluate(values):
            return text
    return None


def outage_reason(session: Session, until: datetime) -> str:
    return f"{PLANNED_OUTAGE} until {until.astimezone(plant_zone(session)):%d %b %H:%M}"


@dataclass(frozen=True)
class OutageAt:
    """What the planned outages make of one cycle of a model."""

    reason: str | None  # None: no outage covers the cycle
    settling: bool  # an outage ended less than the model's settling time ago
    ended: datetime | None = None  # when the last one that is over ended


def outage_at(session: Session, plan: OutagePlan, model: LoadedModel, cycle: datetime) -> OutageAt:
    until = plan.until(model.asset_id, cycle)
    ended = plan.last_end(model.asset_id, cycle)
    return OutageAt(
        outage_reason(session, until) if until else None,
        ended is not None and cycle - ended < timedelta(seconds=model.settle_s),
        ended,
    )


def settling_of(
    model: LoadedModel, found: Settling | None, cycle: datetime, outage: OutageAt
) -> Settling | None:
    """The settling time the cycle is in, after a start (`found`) or after a planned outage,
    in which the equipment may have been started: whichever ends later."""
    if not outage.settling or outage.ended is None:
        return found
    until = outage.ended + timedelta(seconds=model.settle_s)
    if found is None:
        return Settling(outage.ended, until)
    return replace(found, until=max(found.until, until))


def evaluate(
    model: LoadedModel,
    readings: Mapping[int, SensorReading],
    limits: Limits,
    *,
    settling: bool = False,
    sensor_alerts: Mapping[str, Severity] | None = None,
    outage: str | None = None,
) -> tuple[RuntimeStatus, str | None, ModelOutput]:
    """Steps 2 to 4 for one model. Pure: no database. `settling`: the cycle is within the
    settling time after a start and is not scored (pmp.modelling.settling). `sensor_alerts`:
    see compute_outputs. `outage`: the reason of the planned outage that covers the cycle."""
    by_name = {name: readings.get(tag_id) for name, tag_id in model.tag_ids.items()}
    usable = {name: _usable_value(r) for name, r in by_name.items()}

    filter_values = {n: _usable_value(readings.get(t)) for n, t in model.filter_tag_ids.items()}
    in_mode = all(parse_expression(f).evaluate(filter_values) for f in model.mode_filters)
    stopped = _stopped(model, readings)

    share = sum(usable[n] is not None for n in model.sensors) / len(model.sensors)
    missing = sorted(n for n in model.required if usable[n] is None)

    def plain(status: RuntimeStatus) -> ModelOutput:
        inputs = [
            SensorInput(n, _value(by_name[n]), None, usable[n] is not None) for n in model.sensors
        ]
        return compute_outputs(inputs, model.scales, limits, status)

    if outage or stopped:
        # Before the data is judged: the sensors of a stopped machine do not move.
        return (
            RuntimeStatus.NOT_IN_OPERATING_MODE,
            outage or f"{OUTSIDE_MODE}: {stopped}",
            replace(plain(RuntimeStatus.NOT_IN_OPERATING_MODE), band=Band.NOT_RUNNING),
        )
    if missing or share < MIN_COVERAGE:
        unusable = [n for n in model.sensors if usable[n] is None]
        reason = (
            f"Required sensor not usable: {', '.join(missing)}"
            if missing
            else f"Coverage {share:.0%} (needs {MIN_COVERAGE:.0%}); "
            f"not usable: {', '.join(unusable)}"
        )
        return RuntimeStatus.INSUFFICIENT_DATA, reason, plain(RuntimeStatus.INSUFFICIENT_DATA)

    if not in_mode or settling:
        return (
            RuntimeStatus.NOT_IN_OPERATING_MODE,
            f"{SETTLING} ({model.settle_s / 60:g} min)"
            if in_mode
            else f"{OUTSIDE_MODE}: no usable value",
            plain(RuntimeStatus.NOT_IN_OPERATING_MODE),
        )
    for name, limits_of_duty in model.duty.items():
        if outside_duty(usable[name], limits_of_duty):
            low, high = limits_of_duty
            return (
                RuntimeStatus.NOT_IN_OPERATING_MODE,
                f"{OUTSIDE_DUTY}: {name} is not within {low:.4g} to {high:.4g}",
                plain(RuntimeStatus.NOT_IN_OPERATING_MODE),
            )

    def scaled_value(name: str) -> float:
        value = usable[name]
        if value is None:
            return float("nan")
        return (value - model.medians[name]) / model.scales[name].range

    values = np.array([[scaled_value(n) for n in model.sensors]])
    scaled = pd.DataFrame(values, columns=list(model.sensors))
    estimate = model.detector.predict(scaled)
    predicted = dict(zip(estimate.columns, estimate.to_numpy()[0], strict=True))
    inputs = [
        SensorInput(
            n,
            _value(by_name[n]),
            float(predicted[n]) * model.scales[n].range + model.medians[n],
            usable[n] is not None,
        )
        for n in model.sensors
    ]
    envelope = getattr(model.detector, "out_of_envelope", None)
    outside = bool(envelope(scaled).iloc[0]) if callable(envelope) else None
    output = compute_outputs(inputs, model.scales, limits, sensor_alerts=sensor_alerts)
    return RuntimeStatus.RUNNING, None, replace(output, outside_envelope=outside)


def _value(reading: SensorReading | None) -> float | None:
    if reading is None or reading.value is None or not math.isfinite(reading.value):
        return None
    return reading.value


# ------------------------------------------------------------------ persistence


def _set_runtime_status(
    session: Session,
    model_id: int,
    version_id: int | None,
    status: RuntimeStatus,
    reason: str | None,
    cycle: datetime | None,
    output: ModelOutput | None = None,
    settling_until: datetime | None = None,
) -> None:
    row = session.get(RuntimeStatusRow, model_id)
    if row is None:
        row = RuntimeStatusRow(
            model_id=model_id,
            version_id=version_id,
            status=status.value,
            reason=reason,
            since=cycle or func.now(),
        )
        session.add(row)
    if row.status != status.value or row.version_id != version_id:
        row.since = cycle or func.now()
    row.status, row.reason, row.version_id = status.value, reason, version_id
    row.settling_until = settling_until
    if cycle is not None:
        row.last_cycle = cycle
        row.band = (output.band if output else Band.UNKNOWN).value
        row.di, row.health = (output.di, output.health) if output else (None, None)


def _announcement(result: CycleResult) -> dict[str, Any]:
    output = result.output
    return {
        "type": "score.updated",
        "model_id": result.model_id,
        "ts": result.ts.isoformat(),
        "status": result.status.value,
        "band": result.band.value,
        "health": output.health if output else None,
        "di": output.di if output else None,
    }


def score_record(
    model: LoadedModel | None,
    result: CycleResult,
    readings: Mapping[int, SensorReading] | None = None,
) -> ScoreRecord:
    """What is stored of a cycle. Sensor outputs are kept for every cycle that reached the
    data-quality step, so an Insufficient-data cycle still shows which sensors were
    unusable and why (PDS SCR-03)."""
    output, readings = result.output, readings or {}
    outputs = []
    if output is not None and model is not None:
        for s in output.sensors:
            tag_id = model.tag_ids[s.tag]
            state = readings[tag_id].state if tag_id in readings else None
            outputs.append(
                OutputRecord(
                    tag_id=tag_id,
                    actual=s.actual,
                    predicted=s.predicted,
                    residual=s.residual,
                    q=s.q,
                    z=s.z,
                    contribution=s.contribution,
                    dq_status=state.status.value if state else "Failure",
                    dq_rule=state.rule.value if state else "stale",
                    used=state.usable if state else False,
                )
            )
    return ScoreRecord(
        model_id=result.model_id,
        version_id=result.version_id,
        ts=result.ts,
        status=result.status.value,
        band=result.band.value,
        di=output.di if output else None,
        health=output.health if output else None,
        coverage=output.coverage if output else 0.0,
        envelope_flag=output.outside_envelope if output else None,
        reason=result.reason,
        outputs=tuple(outputs),
    )


def _write_results(
    session: Session,
    results: Sequence[CycleResult],
    records: Sequence[ScoreRecord],
    cycle_s: Mapping[int, int],
    left_over: Set[int] | None = None,
) -> None:
    """Write live cycles that are new, with their runtime statuses in the caller's
    transaction. The cycles an outage left out before them are queued with them."""
    score_store(session).add(records, left_over)
    for r in results:
        queue_recovery(session, r.model_id, r.version_id, r.ts, cycle_s[r.version_id])
        _set_runtime_status(
            session,
            r.model_id,
            r.version_id,
            r.status,
            r.reason,
            r.ts,
            r.output,
            r.settling_until,
        )
    notify(session, *(_announcement(r) for r in results))


# ------------------------------------------------------------------ one cycle


@dataclass(frozen=True)
class InService:
    """What is in service beside the models of one cycle: a limit of an equipment is judged with
    one of its models, whether or not the others are due at the same moment."""

    versions: Sequence[ActiveVersion]
    zone_alerts: Mapping[int, int]  # zone_alert_models


def in_service(session: Session) -> InService:
    return InService(list_active_versions(session), zone_alert_models(session))


@dataclass(frozen=True)
class Beside:
    """The limits beside the models of some equipment, and what tells that it stands."""

    limits: Mapping[int, Watched]  # by version
    running: Mapping[int, Sequence[RunningSignal]]  # by equipment

    def tags_of(self, model: LoadedModel) -> set[int]:
        """What is read beside the model's own sensors."""
        signals = self.running.get(model.asset_id, ())
        return self.limits[model.version_id].tag_ids | {s.tag_id for s in signals}


def beside(
    session: Session, models: Sequence[LoadedModel], zone_alerts: Mapping[int, int]
) -> Beside:
    """`models`: all in service of their equipment."""
    running: dict[int, list[RunningSignal]] = defaultdict(list)
    for model in models:
        running[model.asset_id] += model.running
    return Beside(watched(models, tag_limits(session, set(running)), zone_alerts), running)


@dataclass(frozen=True)
class _Cycle:
    """What all models of one cycle share."""

    database: Database
    at: datetime
    left_over: Set[int]  # versions with a score from an attempt that failed
    beside: Beside
    outages: OutagePlan


def score_models(
    database: Database,
    cycle: datetime,
    active: Sequence[ActiveVersion],
    cache: ModelCache,
    *,
    bus: EventBus | None = None,
    service: InService | None = None,
) -> list[CycleResult]:
    """Score every Deployed version in `active` at `cycle`; record Paused ones. `service`: as
    `in_service` gives it, if the caller knows it already.

    The models are taken in groups, the most critical equipment first, so its result does not
    wait for the sensors of the whole plant (NFR-PERF-02). A group is read, scored and written
    together: nearly all the time of a cycle used to be spent asking for each model what one
    statement answers for twenty. While a group is scored, the sensors of the next ones are
    read: reading is mostly waiting for the databases, and takes longer than scoring.
    """
    results: list[CycleResult] = []
    loaded: list[LoadedModel] = []
    unloadable: list[tuple[ActiveVersion, str]] = []
    with database.session() as session:
        for version in sorted(active, key=lambda v: (v.criticality.value, v.version_id)):
            if version.status.value == "Paused":
                _set_runtime_status(
                    session, version.model_id, version.version_id, RuntimeStatus.PAUSED, None, None
                )
                continue
            try:
                loaded.append(cache.get(session, version.version_id))
            except ModelError as error:
                unloadable.append((version, f"Cannot load model: {error}"))
    results += [_record_error(database, v, cycle, reason) for v, reason in unloadable]
    if not loaded:
        return _published(results, bus)

    with database.session() as session:
        service = service or in_service(session)
        together = with_siblings(session, loaded, service.versions, cache)
        left_over = score_store(session).left_over(cycle)
        outages = outage_plan(session, cycle - OUTAGE_REMEMBERED)
        limits = beside(session, together, service.zone_alerts)
    references = references_for(together)
    shared = _Cycle(database, cycle, left_over, limits, outages)

    def read(tag_ids: Set[int]) -> dict[int, SensorReading]:
        with database.session() as session:
            return read_sensors(session, cycle, tag_ids, references=references, bus=bus)

    def needed(model: LoadedModel) -> set[int]:
        return {*_tags_of(model), *limits.tags_of(model)}

    groups = list(_groups(loaded))
    wanted: list[Set[int]] = []
    seen: set[int] = set()
    for group in groups:
        tag_ids = set().union(*(needed(m) for m in group))
        wanted.append(tag_ids - seen)
        seen |= tag_ids
    readings: dict[int, SensorReading] = {}
    unread = False
    with ThreadPoolExecutor(READ_AHEAD, thread_name_prefix="sensors") as reader:
        waiting = iter(wanted)
        reading = deque(reader.submit(read, tags) for tags in islice(waiting, READ_AHEAD))
        for group in groups:
            failed: dict[int, Exception] = {}
            try:
                readings |= reading.popleft().result()
            except TRY_AGAIN:
                raise
            except Exception:
                logger.exception("Reading %s models together failed; one by one", len(group))
                unread = True
            reading.extend(reader.submit(read, tags) for tags in islice(waiting, 1))
            for model in group if unread else ():
                try:
                    if missing := needed(model) - readings.keys():
                        readings |= read(missing)
                except TRY_AGAIN:
                    raise
                except Exception as error:
                    failed[model.version_id] = error
            results += [_failed(shared, m, e) for m in group if (e := failed.get(m.version_id))]
            whole = [m for m in group if m.version_id not in failed]
            results += _score_group(shared, whole, readings) if whole else []
    return _published(results, bus)


def with_siblings(
    session: Session,
    loaded: Sequence[LoadedModel],
    versions: Iterable[ActiveVersion],
    cache: ModelCache,
) -> list[LoadedModel]:
    """These models and the others in service of their equipment, oldest deployment first."""
    found = {m.version_id: m for m in loaded}
    equipment = {m.asset_id for m in loaded}
    for version in versions:
        if (
            version.asset_id in equipment
            and version.version_id not in found
            and version.status.value == "Deployed"
        ):
            try:
                found[version.version_id] = cache.get(session, version.version_id)
            except ModelError:
                continue  # its own cycle says so
    return [found[v] for v in sorted(found)]


def _published(results: list[CycleResult], bus: EventBus | None) -> list[CycleResult]:
    if bus is not None:
        for result in results:
            if result.written:
                bus.publish(result.event())
                for change in result.alerts:
                    bus.publish(change)
    return results


def _tags_of(model: LoadedModel) -> list[int]:
    return [*model.tag_ids.values(), *model.filter_tag_ids.values()]


def _groups(models: Iterable[LoadedModel]) -> Iterator[list[LoadedModel]]:
    """In the order given, each group with about as many sensors as one query reads."""
    group: list[LoadedModel] = []
    sensors = 0
    for model in models:
        group.append(model)
        sensors += len(_tags_of(model))
        if sensors >= SENSORS_AT_ONCE or len(group) >= MODELS_AT_ONCE:
            yield group
            group, sensors = [], 0
    if group:
        yield group


def _score_group(
    shared: _Cycle, models: Sequence[LoadedModel], readings: Mapping[int, SensorReading]
) -> list[CycleResult]:
    """Score some models and write them in one transaction. If that fails they are scored one
    by one, so that the model at fault stops no other (ARC §5.1)."""
    try:
        return _score_together(shared, models, readings)
    except TRY_AGAIN:
        raise
    except Exception as error:
        if len(models) > 1:
            logger.warning(
                "Scoring %s models together failed (%s: %s); scoring them one by one",
                len(models),
                type(error).__name__,
                error,
            )
            return [r for m in models for r in _score_group(shared, [m], readings)]
        with log_context(model_id=str(models[0].model_id)):  # ARC §10.3
            return [_failed(shared, models[0], error)]


def _failed(shared: _Cycle, model: LoadedModel, error: Exception) -> CycleResult:
    logger.error("Scoring model %s at %s failed", model.model_id, shared.at, exc_info=error)
    return _record_error_ids(
        shared.database,
        model.model_id,
        model.version_id,
        shared.at,
        model.cycle_s,
        f"{type(error).__name__}: {error}",
    )


@dataclass(frozen=True)
class _Scored:
    """One model's cycle before its alerts are judged."""

    model: LoadedModel
    limits: Limits
    result: CycleResult
    output: ModelOutput
    outage: OutageAt
    settling: Settling | None
    stands: bool  # the equipment is known to stand

    @property
    def at_rest(self) -> bool:
        """No alert is judged: of a planned outage, or of a model outside its operating mode
        because the equipment stands. At part load it is outside the mode as well, and runs."""
        return self.outage.reason is not None or (self.stands and self.output.di is None)


def _score_together(
    shared: _Cycle, models: Sequence[LoadedModel], readings: Mapping[int, SensorReading]
) -> list[CycleResult]:
    results: dict[int, CycleResult] = {}
    failed: list[tuple[LoadedModel, Exception]] = []
    with shared.database.session() as session:
        rules = list_rules_of_models(session, [m.model_id for m in models])
        settling = settling_at(session, models, shared.at)
        scored = []
        for model in models:
            with log_context(model_id=str(model.model_id)):  # ARC §10.3
                try:
                    found = settling.get(model.version_id)
                    scored.append(
                        _evaluated(session, shared, model, rules[model.model_id], readings, found)
                    )
                except (TimeSeriesError, SQLAlchemyError):
                    raise
                except Exception as error:  # one model failing never stops the others
                    failed.append((model, error))
        # Checked under the locks: alerts must never count a cycle twice.
        new = _not_yet_written(session, [s.result for s in scored])
        alerts = _judge_alerts(
            session, shared, [s for s in scored if s.model.model_id in new], rules, readings
        )
        records = []
        for s in scored:
            result = s.result
            if s.model.model_id in new:
                changes, output = alerts.get(s.model.model_id, ((), s.output))
                result = replace(result, output=output, written=True, alerts=changes)
                records.append(score_record(s.model, result, readings))
            results[s.model.version_id] = result
        if records:
            _write_results(
                session,
                [r for r in results.values() if r.written],
                records,
                {m.version_id: m.cycle_s for m in models},
                shared.left_over,
            )
    for model, why in failed:
        with log_context(model_id=str(model.model_id)):
            results[model.version_id] = _failed(shared, model, why)
    return [results[m.version_id] for m in models]


def _evaluated(
    session: Session,
    shared: _Cycle,
    model: LoadedModel,
    rules: Sequence[AlertRuleView],
    readings: Mapping[int, SensorReading],
    settles: Settling | None,
) -> _Scored:
    limits = _limits_from(model, rules)
    outage = outage_at(session, shared.outages, model, shared.at)
    settling = settling_of(model, settles, shared.at, outage)
    status, reason, output = evaluate(
        model, readings, limits, settling=settling is not None, outage=outage.reason
    )
    is_settling = settling is not None and (reason or "").startswith(SETTLING)
    result = CycleResult(
        model.model_id,
        model.version_id,
        shared.at,
        status,
        reason,
        output,
        False,
        settling_until=settling.until if settling is not None and is_settling else None,
    )
    still = stands(shared.beside.running.get(model.asset_id, ()), readings)
    return _Scored(model, limits, result, output, outage, settling, still)


def _not_yet_written(session: Session, results: Sequence[CycleResult]) -> dict[int, object]:
    """Lock these versions and return the models whose cycle has not been completed, with
    their status rows: held by the caller, or the session would read each again later."""
    lock_for_transaction(session, LockKey.SCORE_CYCLE, *(r.version_id for r in results))
    rows = {
        row.model_id: row
        for row in session.scalars(
            select(RuntimeStatusRow)
            .where(RuntimeStatusRow.model_id.in_([r.model_id for r in results]))
            .execution_options(populate_existing=True)
        )
    }
    return {
        r.model_id: rows.get(r.model_id)
        for r in results
        if is_new(rows.get(r.model_id), r.version_id, r.ts)
    }


def _trace(
    model: LoadedModel, readings: Mapping[int, SensorReading], output: ModelOutput
) -> dict[str, Any]:
    """What an alert stores to be traced back (NFR-ACC-01): inputs with their sample
    times and data-quality states, and the top contributors."""
    inputs = {}
    for name, tag_id in model.tag_ids.items():
        reading = readings.get(tag_id)
        inputs[name] = {
            "tag_id": tag_id,
            "value": reading.value if reading else None,
            "sample_ts": reading.sample_ts.isoformat() if reading and reading.sample_ts else None,
            "dq": reading.state.status.value if reading else None,
            "usable": bool(reading and reading.state.usable),
        }
    return {
        "di": output.di,
        "health": output.health,
        "coverage": output.coverage,
        "contributions": [
            {"tag": s.tag, "share": s.contribution, "z": s.z} for s in output.top_contributors()
        ],
        "inputs": inputs,
    }


type _Alerts = tuple[tuple[AlertChanged, ...], ModelOutput]


@dataclass(frozen=True)
class LimitsNow:
    """The limits beside a model in one cycle, with what they were judged by."""

    tags: Watched
    checks: Sequence[LimitCheck]
    known: Set[int]  # the tags with a value that counts
    zoned: Mapping[int, float | None]  # the values of the tags with zones


def limits_now(
    model: LoadedModel,
    tags: Watched,
    readings: Mapping[int, SensorReading],
    at: datetime,
    settling: Settling | None,
    at_start: Mapping[int, float],
    *,
    still: bool,
) -> LimitsNow:
    """`at_start`: see limit_checks. `still`: the equipment is known to stand, and its zones
    rest."""
    if settling is not None and settling.began > at:
        settling = None  # not started yet: it is outside the operating mode
    told = _usable_value if settling is None else start_value
    values = {t: told(readings.get(t)) for t in model.tag_ids.values()}
    zoned: dict[int, float | None] = dict.fromkeys(t.tag_id for t in tags.zones)
    for tag in () if still else tags.zones:
        if r := readings.get(tag.tag_id):
            zoned[tag.tag_id] = zone_value(
                tag, r.value, r.state.rule, r.state.usable, starting=settling is not None
            )
    checks = limit_checks(model, tags, values, zoned, at, settling, at_start)
    known = {t for some in (values, zoned) for t, value in some.items() if value is not None}
    return LimitsNow(tags, checks, known, zoned)


def _judge_alerts(
    session: Session,
    shared: _Cycle,
    scored: Iterable[_Scored],
    rules: Mapping[int, Sequence[AlertRuleView]],
    readings: Mapping[int, SensorReading],
) -> dict[int, _Alerts]:
    """Run the alert engine for the models whose equipment runs, then set each band from the DI
    limits and the active sensor alerts (not the raw |z|, UCS §6.5). In a cycle that is not
    scored only the limits beside the model count."""
    judged = [s for s in scored if not s.at_rest]
    if not judged:
        return {}
    inputs, limits = [], []
    for s in judged:
        model = s.model
        tags = shared.beside.limits[model.version_id]
        start = _at_start(session, model, s.settling, shared.at)
        now = limits_now(model, tags, readings, shared.at, s.settling, start, still=s.stands)
        limits.append(now)
        inputs.append(
            CycleInput(
                model_id=model.model_id,
                version_id=model.version_id,
                di=s.output.di,
                z={
                    model.tag_ids[o.tag]: o.z
                    for o in s.output.sensors
                    if o.usable and o.z is not None and math.isfinite(o.z)
                },
                trace=partial(_trace, model, readings, s.output),
                checks=now.checks,
                outage_ended=s.outage.ended,
            )
        )
    found = evaluate_cycles(session, shared.at, inputs, rules)
    out = {}
    for s, now in zip(judged, limits, strict=True):
        alerts = found[s.model.model_id]
        active = alerts.active if s.output.di is not None else alerts.by_limits
        out[s.model.model_id] = (
            alerts.changes,
            with_limits(s.model, s.limits, s.output, now, active),
        )
    return out


def with_limits(
    model: LoadedModel,
    limits: Limits,
    output: ModelOutput,
    now: LimitsNow,
    active: Mapping[int, AlertSeverity],
) -> ModelOutput:
    """The band and the Health of a cycle, now that it is known which sensors have an active
    alert or warning (`active`; in a cycle that is not scored, of the limits alone)."""
    severities = {t: Severity(a.value) for t, a in active.items() if t in now.known}
    if output.di is None:
        worst = Band.ALERT if Severity.ALERT in severities.values() else Band.WATCH
        return replace(output, band=worst) if severities else output
    beyond = {
        o.tag: o.z
        for o in output.sensors
        if o.usable and model.tag_ids[o.tag] in severities and o.z is not None
    }
    held = {c.tag_id for c in now.checks if c.source is Source.ZONE and not c.clear}
    return replace(
        output,
        band=band_for(output.di, limits, list(severities.values())),
        health=min(
            health_of(output.di, limits, beyond),
            zone_health(now.tags, now.zoned, held & severities.keys()),
        ),
    )


def _at_start(
    session: Session, model: LoadedModel, settling: Settling | None, at: datetime
) -> dict[int, float]:
    """The sensors' values at the start under way, if they are to be compared with earlier
    starts."""
    if settling is None or settling.began > at or not settling.from_standstill:
        return {}
    if model.startup is None:
        return {}
    ids = [model.tag_ids[name] for name in model.startup.sensors if name in model.tag_ids]
    first = read_start(
        session, settling.began, 0, model.startup.step_s, ids, references_for([model])
    )
    return {t: float(v) for t, v in zip(ids, first[:, 0], strict=True) if math.isfinite(v)}


def _record_error(
    database: Database, version: ActiveVersion, cycle: datetime, reason: str
) -> CycleResult:
    return _record_error_ids(
        database, version.model_id, version.version_id, cycle, version.cycle_s, reason
    )


def _record_error_ids(
    database: Database, model_id: int, version_id: int, cycle: datetime, cycle_s: int, reason: str
) -> CycleResult:
    result = CycleResult(model_id, version_id, cycle, RuntimeStatus.ERROR, reason, None, False)
    with database.session() as session:
        new = _not_yet_written(session, [result])
        if new:
            _write_results(session, [result], [score_record(None, result)], {version_id: cycle_s})
    return replace(result, written=bool(new))


def mark_out_of_service(database: Database, active_model_ids: Iterable[int]) -> list[int]:
    """Models that have a runtime status but no version in service any more (retired)."""
    gone = select(RuntimeStatusRow).where(
        RuntimeStatusRow.model_id != func.all(list(active_model_ids)),
        RuntimeStatusRow.status != RuntimeStatus.OUT_OF_SERVICE.value,
    )
    changed = []
    with database.session() as session:
        for row in session.scalars(gone).all():
            _set_runtime_status(
                session, row.model_id, row.version_id, RuntimeStatus.OUT_OF_SERVICE, None, None
            )
            changed.append(row.model_id)
    return changed


def last_cycles(session: Session) -> dict[int, datetime]:
    """The latest scored cycle per version (so a restarted scheduler does not repeat it)."""
    return score_store(session).last_cycles()


@dataclass(frozen=True)
class RuntimeStatusView:
    model_id: int
    version_id: int | None
    status: RuntimeStatus
    reason: str | None
    last_cycle: datetime | None
    since: datetime
    band: Band
    di: float | None
    health: float | None
    settling_until: datetime | None = None


def get_runtime_statuses(session: Session) -> list[RuntimeStatusView]:
    """Each model's current runtime status with its latest score (FR-RUN-04)."""
    rows = session.scalars(select(RuntimeStatusRow).order_by(RuntimeStatusRow.model_id)).all()
    # A status from before 0043 has no score yet.
    bare = [
        (r.model_id, r.version_id, r.last_cycle)
        for r in rows
        if r.band is None and r.version_id is not None and r.last_cycle is not None
    ]
    scores = score_store(session).scores_at(bare) if bare else {}
    views = []
    for row in rows:
        score = (
            scores.get((row.version_id, row.last_cycle))
            if row.band is None and row.version_id is not None and row.last_cycle is not None
            else LatestScore(row.band or Band.UNKNOWN.value, row.di, row.health)
        )
        views.append(
            RuntimeStatusView(
                model_id=row.model_id,
                version_id=row.version_id,
                status=RuntimeStatus(row.status),
                reason=row.reason,
                last_cycle=row.last_cycle,
                since=row.since,
                band=Band(score.band) if score else Band.UNKNOWN,
                di=score.di if score else None,
                health=score.health if score else None,
                settling_until=row.settling_until,
            )
        )
    return views
