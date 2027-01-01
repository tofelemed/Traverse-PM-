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
   is not scored, as long as the equipment runs.
6. Write the score, the sensor outputs, the runtime status and the alert changes in one
   transaction, with a NOTIFY for the live stream (5.3).

A completed cycle is never scored again, so a cycle run twice after a crash creates no
duplicates, and late data never changes a past score. With IoTDB the score and outputs are
written before that transaction, which then marks the cycle as completed (pmp.scoring.series).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pmp.alerting import (
    AlertChanged,
    RuleKind,
    Source,
    active_sensor_alerts,
    evaluate_cycle,
    list_alert_rules,
)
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
    Settling,
    list_active_versions,
    outside_duty,
    parse_expression,
    read_start,
    start_value,
)
from pmp.registry import OutagePlan, outage_plan, tag_limits
from pmp.scoring.fixed_limits import Watched, limit_checks, watched, zone_health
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
from pmp.scoring.series import score_store
from pmp.scoring.store import LatestScore, OutputRecord, ScoreRecord

logger = logging.getLogger(__name__)
SENSORS_AT_ONCE = 500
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
    names = {tag_id: name for name, tag_id in model.tag_ids.items()}
    di = None
    sensors: dict[str, SensorLimits] = {}
    for rule in list_alert_rules(session, model.model_id):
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


def _settling(
    session: Session, model: LoadedModel, cycle: datetime, outage: OutageAt
) -> Settling | None:
    """The settling time the cycle is in, after a start or after a planned outage, in which
    the equipment may have been started: whichever ends later."""
    found = model.settling_at(session, cycle)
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

    scaled = pd.DataFrame([[scaled_value(n) for n in model.sensors]], columns=list(model.sensors))
    predicted = model.detector.predict(scaled)
    inputs = [
        SensorInput(
            n,
            _value(by_name[n]),
            float(predicted[n].iloc[0]) * model.scales[n].range + model.medians[n],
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


def _notify(session: Session, result: CycleResult) -> None:
    output = result.output
    payload = {
        "type": "score.updated",
        "model_id": result.model_id,
        "ts": result.ts.isoformat(),
        "status": result.status.value,
        "band": result.band.value,
        "health": output.health if output else None,
        "di": output.di if output else None,
    }
    notify(session, payload)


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


def _write_result(
    session: Session,
    model: LoadedModel | None,
    result: CycleResult,
    cycle_s: int,
    readings: Mapping[int, SensorReading] | None = None,
    left_over: Set[int] | None = None,
) -> bool:
    """Write one model's live cycle, with its runtime status in the caller's transaction.
    The cycles an outage left out before it are queued with it. False if already written."""
    if not score_store(session).add(score_record(model, result, readings), left_over):
        return False
    queue_recovery(session, result.model_id, result.version_id, result.ts, cycle_s)
    _set_runtime_status(
        session,
        result.model_id,
        result.version_id,
        result.status,
        result.reason,
        result.ts,
        result.output,
        result.settling_until,
    )
    _notify(session, result)
    return True


# ------------------------------------------------------------------ one cycle


def score_models(
    database: Database,
    cycle: datetime,
    active: Sequence[ActiveVersion],
    cache: ModelCache,
    *,
    bus: EventBus | None = None,
) -> list[CycleResult]:
    """Score every Deployed version in `active` at `cycle`; record Paused ones. The most
    critical equipment comes first, a few models at a time, so its result does not wait for
    the sensors of the whole plant (NFR-PERF-02)."""
    results: list[CycleResult] = []
    loaded: list[LoadedModel] = []
    for version in sorted(active, key=lambda v: (v.criticality.value, v.version_id)):
        if version.status.value == "Paused":
            with database.session() as session:
                _set_runtime_status(
                    session, version.model_id, version.version_id, RuntimeStatus.PAUSED, None, None
                )
            continue
        try:
            with database.session() as session:
                loaded.append(cache.get(session, version.version_id))
        except ModelError as error:
            results.append(_record_error(database, version, cycle, f"Cannot load model: {error}"))

    if loaded:
        references = references_for(loaded)
        asset_of = {v.version_id: v.asset_id for v in active}
        with database.session() as session:
            left_over = score_store(session).left_over(cycle)
            limited = tag_limits(session, set(asset_of.values()))
            outages = outage_plan(session, cycle - OUTAGE_REMEMBERED)
        limits = watched(loaded, asset_of, limited)
    readings: dict[int, SensorReading] = {}
    for group in _groups(loaded):
        tag_ids = {t for m in group for t in _tags_of(m)} - readings.keys()
        tag_ids |= {t for m in group for t in limits[m.version_id].tag_ids} - readings.keys()
        with database.session() as session:
            readings |= read_sensors(session, cycle, tag_ids, references=references, bus=bus)
        results += [
            _score_one(database, m, readings, cycle, left_over, limits[m.version_id], outages)
            for m in group
        ]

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
        if sensors >= SENSORS_AT_ONCE:
            yield group
            group, sensors = [], 0
    if group:
        yield group


def _score_one(
    database: Database,
    model: LoadedModel,
    readings: Mapping[int, SensorReading],
    cycle: datetime,
    left_over: Set[int],
    tags: Watched,
    outages: OutagePlan,
) -> CycleResult:
    with log_context(model_id=str(model.model_id)):  # ARC §10.3
        return _score_one_logged(database, model, readings, cycle, left_over, tags, outages)


def _score_one_logged(
    database: Database,
    model: LoadedModel,
    readings: Mapping[int, SensorReading],
    cycle: datetime,
    left_over: Set[int],
    tags: Watched,
    outages: OutagePlan,
) -> CycleResult:
    try:
        with database.session() as session:
            limits = limits_for(session, model)
            outage = outage_at(session, outages, model, cycle)
            settling = _settling(session, model, cycle, outage)
            status, reason, output = evaluate(
                model, readings, limits, settling=settling is not None, outage=outage.reason
            )
            settles = settling is not None and (reason or "").startswith(SETTLING)
            result = CycleResult(
                model.model_id,
                model.version_id,
                cycle,
                status,
                reason,
                output,
                False,
                settling_until=settling.until if settling is not None and settles else None,
            )
            lock_for_transaction(session, LockKey.SCORE_CYCLE, model.version_id)
            # Held here, or the session would read the row again at each use below.
            row = session.get(RuntimeStatusRow, model.model_id)
            # Checked under the lock: alerts must never count a cycle twice.
            if not score_store(session).is_new(model.model_id, model.version_id, cycle):
                return result
            changes: list[AlertChanged] = []
            stands = output.band is Band.NOT_RUNNING or (
                settling is not None and settling.began > cycle
            )
            if not stands:
                changes, output = _alerts(
                    session, model, readings, limits, output, cycle, tags, settling, outage.ended
                )
                result = replace(result, output=output)
            written = _write_result(session, model, result, model.cycle_s, readings, left_over)
            del row
        return replace(result, written=written, alerts=tuple(changes))
    except TimeSeriesError:
        raise  # nothing can be stored now: the scheduler tries the cycle again
    except Exception as error:  # one model failing never stops the others
        logger.exception("Scoring model %s at %s failed", model.model_id, cycle)
        return _record_error_ids(
            database,
            model.model_id,
            model.version_id,
            cycle,
            model.cycle_s,
            f"{type(error).__name__}: {error}",
        )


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


def _alerts(
    session: Session,
    model: LoadedModel,
    readings: Mapping[int, SensorReading],
    limits: Limits,
    output: ModelOutput,
    cycle: datetime,
    tags: Watched,
    settling: Settling | None,
    outage_ended: datetime | None,
) -> tuple[list[AlertChanged], ModelOutput]:
    """Run the alert engine for a cycle in which the equipment runs, then set the band from
    the DI limits and the active sensor alerts (not the raw |z|, UCS §6.5). In a cycle that is
    not scored only the limits beside the model count."""
    told = _usable_value if settling is None else start_value
    values = {t: told(readings.get(t)) for t in {*tags.tag_ids, *model.tag_ids.values()}}
    checks = limit_checks(model, tags, values, cycle, settling, _at_start(session, model, settling))
    z = {
        model.tag_ids[s.tag]: s.z
        for s in output.sensors
        if s.usable and s.z is not None and math.isfinite(s.z)
    }
    changes = evaluate_cycle(
        session,
        model_id=model.model_id,
        version_id=model.version_id,
        ts=cycle,
        di=output.di,
        z=z,
        trace=_trace(model, readings, output),
        checks=checks,
        outage_ended=outage_ended,
    )
    scored = output.di is not None
    active = {
        tag_id: Severity(severity.value)
        for tag_id, severity in active_sensor_alerts(
            session, model.model_id, limits_only=not scored
        ).items()
        if values.get(tag_id) is not None
    }
    if output.di is None:
        worst = Band.ALERT if Severity.ALERT in active.values() else Band.WATCH
        return changes, replace(output, band=worst) if active else output
    beyond = {
        s.tag: s.z for s in output.sensors if model.tag_ids[s.tag] in active and s.z is not None
    }
    zoned = {c.tag_id for c in checks if c.source is Source.ZONE and not c.clear}
    return changes, replace(
        output,
        band=band_for(output.di, limits, list(active.values())),
        health=min(
            health_of(output.di, limits, beyond),
            zone_health(tags, values, zoned & active.keys()),
        ),
    )


def _at_start(session: Session, model: LoadedModel, settling: Settling | None) -> dict[int, float]:
    """The sensors' values at the start under way, if they are to be compared with earlier
    starts."""
    if settling is None or not settling.from_standstill or model.startup is None:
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
        written = _write_result(session, None, result, cycle_s)
    return CycleResult(model_id, version_id, cycle, RuntimeStatus.ERROR, reason, None, written)


def mark_out_of_service(database: Database, active_model_ids: Iterable[int]) -> list[int]:
    """Models that have a runtime status but no version in service any more (retired)."""
    active = set(active_model_ids)
    changed = []
    with database.session() as session:
        for row in session.scalars(select(RuntimeStatusRow)).all():
            if row.model_id not in active and row.status != RuntimeStatus.OUT_OF_SERVICE.value:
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
