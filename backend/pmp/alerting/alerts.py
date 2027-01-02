"""Alert services: evaluation each cycle, operator actions, shelving, out of service and the
priority matrix (UC-10, FR-ALM-01, -02, -04, NFR-ACC-01, UCS §6.6).

`evaluate_cycle` runs inside the scoring cycle's transaction, so a score and the alert
changes it causes are stored together or not at all. Every change writes an alert_event
row (the ISA-18.2 log), an audit entry and a NOTIFY; the functions return AlertChanged
events for the caller to publish after commit.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    Integer,
    and_,
    case,
    cast,
    delete,
    func,
    insert,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from pmp.alerting.domain import (
    JUDGEMENT_TEXT,
    AlertRuleSpec,
    AlertRuleView,
    Condition,
    Judgement,
    LimitCheck,
    RuleKind,
    Source,
)
from pmp.alerting.engine import (
    AlertError,
    AlertState,
    RuleMemory,
    Severity,
    StepResult,
    Trigger,
    clearing,
    limit_spec,
    step,
    step_level,
    transition,
)
from pmp.alerting.models import (
    Alert,
    AlertEvent,
    AlertLimitState,
    AlertRule,
    AlertRuleState,
    PriorityEntry,
)
from pmp.core import Actor, Event, Permission, audit_change, authorize, notify
from pmp.modelling import model_assets
from pmp.registry import asset_criticalities, asset_places, outage_plan

MAX_SHELVE = timedelta(days=7)  # UCS §6.6: up to 7 days (configurable maximum)
_OPEN = [s.value for s in AlertState if s is not AlertState.NORMAL]


@dataclass(frozen=True, kw_only=True)
class AlertChanged(Event):
    alert_id: int
    model_id: int
    kind: RuleKind
    tag_id: int | None
    action: str
    previous: AlertState | None
    state: AlertState
    severity: Severity
    priority: str


@dataclass(frozen=True)
class AlertView:
    id: int
    model_id: int
    kind: RuleKind
    tag_id: int | None
    state: AlertState
    severity: Severity
    priority: str | None  # None while out of service (shown as "—", wireframe 02)
    raised_at: datetime
    version_id: int
    condition_active: bool
    ack_at: datetime | None
    shelved_until: datetime | None
    shelve_reason: str | None
    closed_at: datetime | None
    trace: dict[str, Any]
    judgement: Judgement | None = None
    # What holds it, or last held it, when that is not (only) its rule, the worst first.
    conditions: tuple[Condition, ...] = ()

    @property
    def limit_text(self) -> str:
        """The worst limit beside the model that raised it: "Zone D, above 7.1 mm/s"."""
        return next((c.text for c in self.conditions if c.text), "")


def _view(row: Alert) -> AlertView:
    return AlertView(
        id=row.id,
        model_id=row.model_id,
        kind=RuleKind(row.kind),
        tag_id=row.tag_id,
        state=AlertState(row.state),
        severity=Severity(row.severity),
        priority=None if row.state == AlertState.OUT_OF_SERVICE else row.priority,
        raised_at=row.raised_at,
        version_id=row.version_id,
        condition_active=row.condition_active,
        ack_at=row.ack_at,
        shelved_until=row.shelved_until,
        shelve_reason=row.shelve_reason,
        closed_at=row.closed_at,
        trace=dict(row.trace),
        judgement=Judgement(row.judgement) if row.judgement else None,
        conditions=tuple(
            sorted(
                (Condition(Source(s), c["severity"], c["text"]) for s, c in _reasons(row).items()),
                key=lambda c: (c.severity != Severity.ALERT, c.source is Source.MODEL),
            )
        ),
    )


def _reasons(row: Alert) -> dict[str, dict[str, str]]:
    return dict(row.conditions or {})


def _held(row: Alert | None) -> dict[Source, Severity]:
    """What holds the alert now, each with the worst severity it had."""
    if row is None or not row.condition_active:
        return {}
    if row.conditions is None:
        return {Source.MODEL: Severity(row.severity)}
    return {Source(s): Severity(c["severity"]) for s, c in row.conditions.items()}


def _hold(row: Alert, source: Source, severity: Severity, text: str) -> None:
    """Add a reason to those that hold the alert."""
    reasons = {}
    if row.condition_active:
        reasons = _reasons(row) or {
            Source.MODEL.value: {"severity": row.severity, "text": ""},
        }
    reasons[source.value] = {"severity": severity.value, "text": text}
    row.conditions = None if set(reasons) == {Source.MODEL.value} else reasons


def _release(row: Alert, source: Source) -> bool:
    """Take a reason away. False if it was the last one: the alert keeps it, to tell what it
    was about."""
    reasons = {s: c for s, c in _reasons(row).items() if s != source.value}
    if not reasons:
        return False
    row.conditions = None if set(reasons) == {Source.MODEL.value} else reasons
    return True


_DEFAULT_M = AlertRuleSpec.persistence_m


def rule_spec(row: AlertRule) -> AlertRuleSpec:
    return AlertRuleSpec(
        kind=RuleKind(row.kind),
        warning=row.warning,
        alert=row.alert,
        tag_id=row.tag_id,
        persistence_n=row.persistence_n,
        persistence_m=row.persistence_m,
        on_delay_s=row.on_delay_s,
        deadband=row.deadband,
        clear_cycles=row.clear_cycles,
        enabled=row.enabled,
    )


def list_rules_of_models(
    session: Session, model_ids: Collection[int]
) -> dict[int, list[AlertRuleView]]:
    """Every model's rules from one query: the DI rule first, then sensor rules by tag."""
    found: dict[int, list[AlertRuleView]] = {m: [] for m in model_ids}
    rows = session.execute(
        select(
            AlertRule.id,
            AlertRule.model_id,
            AlertRule.kind,
            AlertRule.warning,
            AlertRule.alert,
            AlertRule.tag_id,
            AlertRule.persistence_n,
            AlertRule.persistence_m,
            AlertRule.on_delay_s,
            AlertRule.deadband,
            AlertRule.clear_cycles,
            AlertRule.enabled,
        )
        .where(AlertRule.model_id == func.any(list(found)))
        .order_by(AlertRule.kind, AlertRule.tag_id)
    ).tuples()
    for rule_id, model_id, kind, *spec in rows:
        rule = AlertRuleView(rule_id, model_id, AlertRuleSpec(RuleKind(kind), *spec))
        found[model_id].append(rule)
    return found


# ------------------------------------------------------------------ priority (FR-ALM-04)


def get_priority_matrix(session: Session) -> dict[tuple[str, Severity], str]:
    return {
        (r.criticality, Severity(r.severity)): r.priority
        for r in session.scalars(select(PriorityEntry)).all()
    }


def _criticalities(session: Session) -> dict[int, str]:
    """The criticality of every model's asset; one without a class counts as C (decision 4.2)."""
    assets = {m: asset for m, (asset, _) in model_assets(session).items()}
    classes = asset_criticalities(session, assets.values())
    return {m: classes[asset].value for m, asset in assets.items()}


class _Priorities:
    """The priorities of new alerts. Nothing is read until the first one is raised, and then
    for all models at once: in an upset many of them raise alerts in the same cycle."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._read: tuple[dict[tuple[str, Severity], str], dict[int, str]] | None = None

    def of(self, model_id: int, severity: Severity) -> str:
        if self._read is None:
            self._read = get_priority_matrix(self._session), _criticalities(self._session)
        matrix, class_of = self._read
        return matrix.get((class_of[model_id], severity), "P4")


# ------------------------------------------------------------------ recording changes


@dataclass(frozen=True)
class _Change:
    """A change of an alert, as it was when it happened, still to be recorded."""

    row: Alert
    action: str
    previous: AlertState | None
    state: str
    severity: str
    priority: str
    ts: datetime
    actor: Actor
    comment: str | None


def _changed(
    row: Alert,
    action: str,
    previous: AlertState | None,
    ts: datetime,
    actor: Actor,
    comment: str | None = None,
) -> _Change:
    return _Change(row, action, previous, row.state, row.severity, row.priority, ts, actor, comment)


def _record_all(session: Session, changes: Sequence[_Change]) -> list[AlertChanged]:
    """Write the log, the audit entries and the notifications of changes together, in their
    order: a few statements, however many alerts a plant upset raises in one cycle."""
    if not changes:
        return []
    session.flush()  # new alerts get their IDs
    for c in changes:
        session.add(
            AlertEvent(
                alert_id=c.row.id,
                ts=c.ts,
                action=c.action,
                from_state=c.previous.value if c.previous else None,
                to_state=c.state,
                severity=c.severity,
                priority=c.priority,
                user_id=c.actor.user_id,
                comment=c.comment,
            )
        )
        audit_change(
            session,
            c.actor,
            entity="alert",
            entity_id=c.row.id,
            action=c.action,
            before={"state": c.previous.value} if c.previous else None,
            after={"state": c.state, "severity": c.severity, "priority": c.priority},
        )
    notify(
        session,
        *(
            {
                "type": "alert.changed",
                "alert_id": c.row.id,
                "model_id": c.row.model_id,
                "state": c.state,
                "severity": c.severity,
                "priority": c.priority,
            }
            for c in changes
        ),
    )
    return [
        AlertChanged(
            alert_id=c.row.id,
            model_id=c.row.model_id,
            kind=RuleKind(c.row.kind),
            tag_id=c.row.tag_id,
            action=c.action,
            previous=c.previous,
            state=AlertState(c.state),
            severity=Severity(c.severity),
            priority=c.priority,
        )
        for c in changes
    ]


def _move(
    row: Alert, trigger: Trigger, ts: datetime, actor: Actor, comment: str | None = None
) -> _Change:
    previous = AlertState(row.state)
    row.state = transition(previous, trigger).value
    if row.state == AlertState.NORMAL.value:
        row.closed_at = ts
    return _changed(row, trigger.value, previous, ts, actor, comment)


# ------------------------------------------------------------------ evaluation per cycle


type _Key = tuple[RuleKind, int | None]


@dataclass(frozen=True)
class _Step:
    """What one reason for an alert came to in this cycle."""

    key: _Key
    rule: AlertRuleView | None
    source: Source
    result: StepResult
    value: float
    text: str = ""


@dataclass(frozen=True)
class CycleInput:
    """What one model's cycle gives the alert engine (see evaluate_cycle)."""

    model_id: int
    version_id: int
    di: float | None
    z: Mapping[int, float]
    trace: Callable[[], Mapping[str, Any]]  # only asked for when an alert is raised
    checks: Sequence[LimitCheck] = ()
    outage_ended: datetime | None = None


@dataclass(frozen=True)
class CycleAlerts:
    """What a cycle made of one model's alerts."""

    changes: tuple[AlertChanged, ...]
    active: Mapping[int, Severity]  # the sensor alerts whose condition is active, by tag
    by_limits: Mapping[int, Severity]  # of these, those a limit beside the model holds


def evaluate_cycle(
    session: Session,
    *,
    model_id: int,
    version_id: int,
    ts: datetime,
    di: float | None,
    z: Mapping[int, float],
    trace: Mapping[str, Any],
    checks: Iterable[LimitCheck] = (),
    outage_ended: datetime | None = None,
) -> list[AlertChanged]:
    """Evaluate the model's enabled rules for one cycle, and the limits beside the model.

    `di` is None in a cycle that was not scored: its rules are then not evaluated. `z` holds
    the standardised residual of each usable sensor (tag ID); sensor rules on sensors not in
    `z` (excluded) are not evaluated this cycle (UCS §6.6). `trace` is stored with any alert
    raised: model version, cycle, inputs, contributions and data-quality states (NFR-ACC-01).

    A sensor has one alert, whatever raises it: it takes the highest severity of its reasons
    and lasts until none of them holds (see Source).

    `outage_ended`: when the last planned outage of the equipment ended. What was counted
    before it says nothing of the equipment after the work, so it counts afresh. An alert that
    was active before the outage and is gone after it ended with the outage: the system judges
    it so, and nobody is asked. The outcome of a case still replaces that.
    """
    given = CycleInput(model_id, version_id, di, z, lambda: trace, tuple(checks), outage_ended)
    return list(evaluate_cycles(session, ts, [given])[model_id].changes)


def evaluate_cycles(
    session: Session,
    ts: datetime,
    inputs: Sequence[CycleInput],
    rules: Mapping[int, Sequence[AlertRuleView]] | None = None,
) -> dict[int, CycleAlerts]:
    """`evaluate_cycle` for the same cycle of several models, in a number of statements that
    does not depend on how many models, sensors and alerts there are. `rules`: every model's,
    if the caller has read them in this transaction."""
    models = [i.model_id for i in inputs]
    if rules is None:
        rules = list_rules_of_models(session, models)
    enabled = {m: [r for r in rules[m] if r.spec.enabled] for m in models}
    opened: dict[int, dict[_Key, Alert]] = {m: {} for m in models}
    for alert in session.scalars(
        select(Alert)
        .where(Alert.model_id == func.any(models), Alert.state.in_(_OPEN))
        .order_by(Alert.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ):
        opened[alert.model_id][(RuleKind(alert.kind), alert.tag_id)] = alert
    memories = _RuleMemories(
        session, ts, [r.id for i in inputs if i.di is not None for r in enabled[i.model_id]]
    )
    checks = {i.model_id: _checks_that_count(opened[i.model_id], i.checks) for i in inputs}
    limits = _limit_memories(session, [m for m in models if checks[m]])
    priorities = _Priorities(session)
    changes: list[_Change] = []
    parts: list[tuple[int, int]] = []  # each model's own of `changes`
    for given in inputs:
        own_rules, own_alerts = enabled[given.model_id], opened[given.model_id]
        steps = _rule_steps(memories, own_rules, own_alerts, ts, given)
        steps += _limit_steps(
            session, limits, own_rules, own_alerts, ts, checks[given.model_id], given
        )
        found = _act(session, steps, own_rules, own_alerts, memories, ts, given, priorities)
        parts.append((len(changes), len(changes) + len(found)))
        changes += found
    memories.save()
    recorded = _record_all(session, changes)
    out = {}
    for given, (first, last) in zip(inputs, parts, strict=True):
        active = [
            (a.tag_id, Severity(a.severity), a.conditions is not None)
            for a in opened[given.model_id].values()
            if a.condition_active and a.state in _OPEN and a.tag_id is not None
        ]
        out[given.model_id] = CycleAlerts(
            tuple(recorded[first:last]),
            {tag_id: severity for tag_id, severity, _ in active},
            {tag_id: severity for tag_id, severity, limited in active if limited},
        )
    return out


def _act(
    session: Session,
    steps: Iterable[_Step],
    rules: Sequence[AlertRuleView],
    open_alerts: dict[_Key, Alert],
    memories: _RuleMemories,
    ts: datetime,
    given: CycleInput,
    priorities: _Priorities,
) -> list[_Change]:
    """Raise, escalate and clear the model's alerts as its steps say."""
    system = Actor.system()
    changes: list[_Change] = []
    ended = given.outage_ended
    # What rises goes before what ends: an alert that passes from one reason to another stays.
    for s in sorted(steps, key=lambda s: s.result.cleared):
        alert = open_alerts.get(s.key)
        if s.result.raise_to is not None:
            alert, change = _raise(session, s, alert, ts, given, priorities)
            open_alerts[s.key] = alert
            changes += change
        elif s.result.cleared and alert is not None and not _release(alert, s.source):
            alert.condition_active = False
            if alert.state in (AlertState.ACTIVE_UNACK, AlertState.ACTIVE_ACK):
                changes.append(_move(alert, clearing(alert.severity), ts, system))
            if ended and alert.severity == Severity.ALERT.value and not alert.judgement:
                last = _last_above(session, given.model_id, s.key, rules, memories)
                if last is not None and last < ended:
                    note = "Ended with the planned outage"
                    changes.append(_judged(alert, system, Judgement.OUTAGE, ts, note))
    return changes


def _last_above(
    session: Session,
    model_id: int,
    key: _Key,
    rules: Sequence[AlertRuleView],
    memories: _RuleMemories,
) -> datetime | None:
    """When any reason for the alert was last at or above its limit."""
    of_limits = select(AlertLimitState.last_above).where(
        AlertLimitState.model_id == model_id, AlertLimitState.tag_id == key[1]
    )
    found = [memories.last_above(r.id) for r in rules if r.spec.key == key]
    found += session.scalars(of_limits)
    return max((at for at in found if at is not None), default=None)


@dataclass(frozen=True)
class _Remembered:
    """A row of alert_rule_state."""

    levels: tuple[int, ...]
    clear_count: int
    condition_since: datetime | None
    last_cycle: datetime
    last_above: datetime | None
    out_of_service: bool = False


class _RuleMemories:
    """What the rules remember, read and written for all of them together. In an ordinary
    cycle nothing but the time of the cycle changes: one statement for thousands of rules."""

    def __init__(self, session: Session, ts: datetime, rule_ids: Sequence[int]) -> None:
        self._session, self._ts = session, ts
        self._stored: dict[int, _Remembered] = {}
        self._new: dict[int, _Remembered] = {}
        if not rule_ids:
            return
        rows = session.execute(
            select(
                AlertRuleState.rule_id,
                AlertRuleState.levels,
                AlertRuleState.clear_count,
                AlertRuleState.condition_since,
                AlertRuleState.last_cycle,
                AlertRuleState.last_above,
                AlertRuleState.out_of_service,
            ).where(AlertRuleState.rule_id == func.any(list(rule_ids)))
        ).tuples()
        for rule_id, levels, clear_count, since, last_cycle, last_above, out in rows:
            self._stored[rule_id] = _Remembered(
                tuple(levels), clear_count, since, last_cycle, last_above, out
            )

    def get(self, rule_id: int) -> _Remembered | None:
        return self._stored.get(rule_id)

    def put(self, rule_id: int, memory: RuleMemory, above: bool) -> None:
        before = self._stored.get(rule_id)
        self._new[rule_id] = _Remembered(
            memory.levels,
            memory.clear_count,
            memory.condition_since,
            self._ts,
            self._ts if above else before.last_above if before is not None else None,
        )

    def last_above(self, rule_id: int) -> datetime | None:
        memory = self._new.get(rule_id) or self._stored.get(rule_id)
        if memory is None:  # the rule was not evaluated in this cycle
            return self._session.scalar(
                select(AlertRuleState.last_above).where(AlertRuleState.rule_id == rule_id)
            )
        return memory.last_above

    def save(self) -> None:
        same: list[int] = []
        added: list[dict[str, Any]] = []
        changed: list[dict[str, Any]] = []
        for rule_id, memory in self._new.items():
            before = self._stored.get(rule_id)
            if before is not None and replace(before, last_cycle=self._ts) == memory:
                same.append(rule_id)
                continue
            row = {
                "rule_id": rule_id,
                "levels": list(memory.levels),
                "clear_count": memory.clear_count,
                "condition_since": memory.condition_since,
                "last_cycle": memory.last_cycle,
                "last_above": memory.last_above,
            }
            (added if before is None else changed).append(row)
        if same:
            self._session.execute(
                update(AlertRuleState)
                .where(AlertRuleState.rule_id == func.any(same))
                .values(last_cycle=self._ts)
                .execution_options(synchronize_session=False)
            )
        if changed:
            self._session.execute(update(AlertRuleState), changed)
        if added:
            self._session.execute(insert(AlertRuleState), added)


def _rule_steps(
    memories: _RuleMemories,
    rules: Sequence[AlertRuleView],
    open_alerts: Mapping[_Key, Alert],
    ts: datetime,
    given: CycleInput,
) -> list[_Step]:
    steps: list[_Step] = []
    if given.di is None:
        return steps
    for rule in rules:
        spec = rule.spec
        if spec.kind is RuleKind.DI:
            value: float | None = given.di
        else:
            sensor = given.z.get(spec.tag_id) if spec.tag_id is not None else None
            value = abs(sensor) if sensor is not None else None
        alert = open_alerts.get(spec.key)
        stored = memories.get(rule.id)
        if value is None or (alert is not None and alert.state == AlertState.OUT_OF_SERVICE):
            continue
        if stored is not None and stored.out_of_service:
            continue  # the model's return to service is handled by sync_out_of_service
        memory, ended = RuleMemory(), given.outage_ended
        if stored is not None and not (ended and stored.last_cycle < ended):
            memory = RuleMemory(stored.levels, stored.clear_count, stored.condition_since)
        result = step(spec, memory, value, ts, _held(alert).get(Source.MODEL))
        memories.put(rule.id, result.memory, result.level > 0)
        steps.append(_Step(spec.key, rule, Source.MODEL, result, value))
    return steps


type _Checks = dict[tuple[int, Source], LimitCheck]


def _checks_that_count(open_alerts: Mapping[_Key, Alert], checks: Iterable[LimitCheck]) -> _Checks:
    """The limits beside the model that may raise an alert, keep one or end one."""
    given = {(c.tag_id, c.source): c for c in checks}
    held = {
        (tag_id, source)
        for (_, tag_id), alert in open_alerts.items()
        if tag_id is not None
        for source in _held(alert)
        if source is not Source.MODEL
    }
    given = {key: check for key, check in given.items() if check.raises or key in held}
    for tag_id, source in held - given.keys():  # a limit that no longer applies
        given[(tag_id, source)] = LimitCheck(tag_id, source, 0, clear=True)
    return given


type _LimitMemories = dict[tuple[int, int, Source], AlertLimitState]


def _limit_memories(session: Session, model_ids: Sequence[int]) -> _LimitMemories:
    if not model_ids:
        return {}
    return {
        (m.model_id, m.tag_id, Source(m.source)): m
        for m in session.scalars(
            select(AlertLimitState).where(AlertLimitState.model_id == func.any(list(model_ids)))
        ).all()
    }


def _limit_steps(
    session: Session,
    memories: _LimitMemories,
    rules: Sequence[AlertRuleView],
    open_alerts: Mapping[_Key, Alert],
    ts: datetime,
    checks: _Checks,
    given: CycleInput,
) -> list[_Step]:
    """The limits beside the model, with the persistence and clearing of the sensor's rule, or
    the usual ones for a sensor without a rule."""
    if not checks:
        return []
    model_id, outage_ended = given.model_id, given.outage_ended
    rule_of = {r.spec.tag_id: r for r in rules if r.spec.kind is RuleKind.SENSOR}
    steps = []
    for (tag_id, source), check in checks.items():
        key = (RuleKind.SENSOR, tag_id)
        alert_row = open_alerts.get(key)
        if check.level is None or (
            alert_row is not None and alert_row.state == AlertState.OUT_OF_SERVICE
        ):
            continue
        rule = rule_of.get(tag_id)
        spec = limit_spec(rule.spec if rule is not None else None, check)
        stored = memories.get((model_id, tag_id, source))
        anew = [t for t in (check.since, outage_ended) if t is not None]
        known = stored is not None and all(stored.last_cycle >= t for t in anew)
        memory = (
            RuleMemory(tuple(stored.levels), stored.clear_count, stored.condition_since)
            if stored is not None and known
            else RuleMemory()
        )
        active = _held(alert_row).get(source)
        result = step_level(spec, memory, check.level, check.clear, ts, active)
        after = result.memory
        last_above = ts if result.level else stored.last_above if stored is not None else None
        if alert_row is None and not any(after.levels):
            if stored is not None:  # nothing to remember
                session.delete(stored)
        elif stored is None:
            session.add(
                AlertLimitState(
                    model_id=model_id,
                    tag_id=tag_id,
                    source=source.value,
                    levels=list(after.levels),
                    clear_count=after.clear_count,
                    condition_since=after.condition_since,
                    last_cycle=ts,
                    last_above=last_above,
                )
            )
        else:
            stored.levels, stored.clear_count = list(after.levels), after.clear_count
            stored.condition_since, stored.last_cycle = after.condition_since, ts
            stored.last_above = last_above
        text = check.alert_text if result.raise_to is Severity.ALERT else check.text
        steps.append(_Step(key, rule, source, result, check.value or 0.0, text))
    return steps


def _raise(
    session: Session,
    step: _Step,
    alert: Alert | None,
    ts: datetime,
    given: CycleInput,
    priorities: _Priorities,
) -> tuple[Alert, list[_Change]]:
    """Raise or escalate the alert, or add the reason to the one there is."""
    system = Actor.system()
    severity = step.result.raise_to
    assert severity is not None
    if (
        alert is not None
        and alert.condition_active
        and (severity is Severity.WARNING or alert.severity == Severity.ALERT.value)
    ):
        _hold(alert, step.source, severity, step.text)  # one more reason, nothing worse
        alert.rule_id = alert.rule_id or (step.rule.id if step.rule is not None else None)
        return alert, []
    priority = priorities.of(given.model_id, severity)
    rule = step.rule
    full_trace = {
        **given.trace(),
        "value": step.value,
        "version_id": given.version_id,
        "cycle": ts.isoformat(),
    }
    if step.source is not Source.MODEL:
        full_trace["limit"] = {"source": step.source.value, "text": step.text}
    elif rule is not None:
        full_trace["rule"] = {
            "id": rule.id,
            "kind": rule.spec.kind.value,
            "tag_id": rule.spec.tag_id,
            "warning": rule.spec.warning,
            "alert": rule.spec.alert,
        }
    if alert is None:
        kind, tag_id = step.key
        row = Alert(
            rule_id=rule.id if rule is not None else None,
            model_id=given.model_id,
            kind=kind.value,
            tag_id=tag_id,
            state=AlertState.ACTIVE_UNACK.value,
            severity=severity.value,
            priority=priority,
            condition_active=False,
            raised_at=ts,
            version_id=given.version_id,
            trace=full_trace,
        )
        _hold(row, step.source, severity, step.text)
        row.condition_active = True
        session.add(row)
        return row, [_changed(row, Trigger.RAISE.value, AlertState.NORMAL, ts, system)]
    _hold(alert, step.source, severity, step.text)
    if not alert.condition_active:  # RTN-unacknowledged comes back, or a shelved one
        alert.condition_active = True
        alert.judgement = alert.judged_at = alert.judged_by = None  # it has not ended after all
        if severity is Severity.ALERT or alert.severity != Severity.ALERT.value:
            alert.severity, alert.priority = severity.value, priority
        # else nobody has acknowledged the alert yet: coming back as a warning, it would move
        # to the watch list and close by itself
        alert.trace = full_trace
        if alert.state != AlertState.SHELVED:
            return alert, [_move(alert, Trigger.RAISE, ts, system)]
        return alert, []
    alert.severity, alert.priority = severity.value, priority  # escalation to Alert
    if alert.state == AlertState.ACTIVE_ACK:  # the new severity is acknowledged afresh
        alert.ack_by = alert.ack_at = None
    return alert, [_move(alert, Trigger.ESCALATE, ts, system)]


# ------------------------------------------------------------------ operator actions (UC-10)


def _load(session: Session, alert_ids: Iterable[int], *, lock: bool = True) -> list[Alert]:
    """The alerts by ID. For an action they are locked until the transaction ends, so that it
    and the scoring cycle cannot overwrite each other's state (always in the order of the
    IDs, so that two never wait for each other)."""
    ids = sorted(set(alert_ids))
    query = select(Alert).where(Alert.id.in_(ids)).order_by(Alert.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    rows = session.scalars(query).all()
    missing = sorted(set(ids) - {r.id for r in rows})
    if missing:
        raise AlertError(f"No alert with ID {', '.join(map(str, missing))}")
    return list(rows)


def _authorize_rows(
    session: Session,
    actor: Actor,
    rows: Sequence[Alert],
    permission: Permission = Permission.ALERT_ACTIONS,
) -> None:
    """An action on alerts needs the right on every alert's asset (ARC §9.2), checked
    before any change: bulk actions are all or nothing."""
    assets = model_assets(session)
    for place in asset_places(session, {assets[r.model_id][0] for r in rows}).values():
        authorize(actor, permission, place.path, what=place.code)


def _check_all(rows: Sequence[Alert], trigger: Trigger) -> None:
    """Bulk actions are all or nothing: refuse if any alert cannot take the action."""
    problems = []
    for row in rows:
        try:
            transition(AlertState(row.state), trigger)
        except AlertError as error:
            problems.append(f"alert {row.id}: {error}")
    if problems:
        raise AlertError("; ".join(problems))


def acknowledge(
    session: Session,
    actor: Actor,
    alert_ids: Iterable[int],
    now: datetime,
    comment: str | None = None,
) -> list[AlertChanged]:
    rows = _load(session, alert_ids)
    _authorize_rows(session, actor, rows)
    _check_all(rows, Trigger.ACK)
    changes = []
    for row in rows:
        row.ack_by, row.ack_at = actor.user_id, now
        changes.append(_move(row, Trigger.ACK, now, actor, comment))
    return _record_all(session, changes)


def _judged(row: Alert, actor: Actor, judgement: Judgement, now: datetime, note: str) -> _Change:
    row.judgement, row.judged_at, row.judged_by = judgement.value, now, actor.user_id
    text = f"{JUDGEMENT_TEXT[judgement]}. {note}".strip()
    return _changed(row, "judge", AlertState(row.state), now, actor, text)


def judge(
    session: Session,
    actor: Actor,
    alert_ids: Iterable[int],
    now: datetime,
    judgement: Judgement,
    comment: str | None = None,
) -> list[AlertChanged]:
    """Say what alerts that have ended turned out to be: the false-alert rate counts only
    alerts someone judged. A later judgement replaces the earlier one. The caller has seen to
    it that no case holds them, whose outcome would judge them."""
    rows = _load(session, alert_ids)
    _authorize_rows(session, actor, rows)
    for row in rows:
        if row.severity != Severity.ALERT.value:
            raise AlertError(f"Alert {row.id} is a warning, which needs no judgement")
        if row.condition_active:
            raise AlertError(f"Alert {row.id} is still active: judge it when it has ended")
    note = (comment or "").strip()
    return _record_all(session, [_judged(r, actor, judgement, now, note) for r in rows])


def judge_with_case(
    session: Session,
    actor: Actor,
    alert_ids: Iterable[int],
    now: datetime,
    judgement: Judgement,
    case: str,
) -> list[AlertChanged]:
    """The outcome of a case judges its alerts, the active ones too. The caller has
    authorised the case action."""
    rows = _load(session, alert_ids)
    note = f"Case {case} closed"
    return _record_all(session, [_judged(r, actor, judgement, now, note) for r in rows])


def observe(
    session: Session, actor: Actor, alert_id: int, now: datetime, text: str
) -> list[AlertChanged]:
    """Keep what someone saw or heard at the equipment in the alert's history. Its state does
    not change: an observation is not an acknowledgement (ISA-18.2)."""
    rows = _load(session, [alert_id])
    _authorize_rows(session, actor, rows, Permission.OBSERVE)
    if not text.strip():
        raise AlertError("Describe the observation")
    return _record_all(
        session,
        [_changed(r, "observation", AlertState(r.state), now, actor, text.strip()) for r in rows],
    )


def acknowledge_with_case(
    session: Session,
    actor: Actor,
    alert_ids: Iterable[int],
    now: datetime,
    case: str,
) -> list[AlertChanged]:
    """PHI-001 §13.1: taking an alert into a case acknowledges it. An alert in a state that
    takes no acknowledgement is left as it is. The caller has authorised the case action."""
    changes = []
    for row in _load(session, alert_ids):
        try:
            transition(AlertState(row.state), Trigger.ACK)
        except AlertError:
            continue
        row.ack_by, row.ack_at = actor.user_id, now
        changes.append(_move(row, Trigger.ACK, now, actor, f"Taken into case {case}"))
    return _record_all(session, changes)


def shelve(
    session: Session,
    actor: Actor,
    alert_ids: Iterable[int],
    now: datetime,
    *,
    reason: str,
    duration: timedelta,
    max_duration: timedelta = MAX_SHELVE,
) -> list[AlertChanged]:
    """Shelve with a reason, for a limited time (never indefinitely, UC-10)."""
    if not reason.strip():
        raise AlertError("Shelving needs a reason")
    if not timedelta(0) < duration <= max_duration:
        raise AlertError(f"Shelving lasts more than 0 and at most {max_duration}")
    rows = _load(session, alert_ids)
    _authorize_rows(session, actor, rows)
    _check_all(rows, Trigger.SHELVE)
    changes = []
    for row in rows:
        row.shelved_until, row.shelve_reason = now + duration, reason.strip()
        changes.append(_move(row, Trigger.SHELVE, now, actor, reason.strip()))
    return _record_all(session, changes)


def _end_shelf(row: Alert, now: datetime, actor: Actor, why: str) -> _Change:
    trigger = Trigger.EXPIRE_ACTIVE if row.condition_active else Trigger.EXPIRE_NORMAL
    row.shelved_until = row.shelve_reason = None
    if trigger is Trigger.EXPIRE_ACTIVE:
        row.ack_by = row.ack_at = None  # back to Active-Unacknowledged
    return _move(row, trigger, now, actor, why)


def unshelve(
    session: Session, actor: Actor, alert_ids: Iterable[int], now: datetime
) -> list[AlertChanged]:
    """End shelving early: re-evaluated as at expiry (implementation plan, conflict 4.2)."""
    rows = _load(session, alert_ids)
    _authorize_rows(session, actor, rows)
    not_shelved = [r.id for r in rows if r.state != AlertState.SHELVED]
    if not_shelved:
        raise AlertError(f"Not shelved: alert {', '.join(map(str, not_shelved))}")
    return _record_all(session, [_end_shelf(r, now, actor, "unshelved") for r in rows])


def expire_shelves(session: Session, now: datetime) -> list[AlertChanged]:
    rows = session.scalars(
        select(Alert)
        .where(Alert.state == AlertState.SHELVED, Alert.shelved_until <= now)
        .order_by(Alert.id)
        .with_for_update()
    ).all()
    system = Actor.system()
    return _record_all(session, [_end_shelf(r, now, system, "shelving expired") for r in rows])


def sync_out_of_service(
    session: Session, in_service: Iterable[int], now: datetime
) -> list[AlertChanged]:
    """Out of service follows the model (UC-10: set by model state, not by users; UCS
    Figure 6: any state, Normal included, moves to Out of service when the model is
    paused or retired). Rules are taken out of service with their alerts, and their
    persistence memory is cleared, so when the model is deployed again every rule starts
    counting afresh and its alerts return to Normal.

    Only rules that have run at least once are affected: a draft model's rules never
    were in service.
    """
    deployed = set(in_service)
    system = Actor.system()
    changes = []
    out = AlertState.OUT_OF_SERVICE.value
    differs = or_(
        and_(Alert.state == out, Alert.model_id.in_(deployed)),
        and_(Alert.state != out, Alert.model_id.not_in(deployed)),
    )
    for row in session.scalars(
        select(Alert).where(Alert.state.in_(_OPEN), differs).order_by(Alert.id).with_for_update()
    ).all():
        row.condition_active = False
        if row.state == AlertState.OUT_OF_SERVICE:
            changes.append(_move(row, Trigger.RETURN_TO_SERVICE, now, system))
        else:
            row.shelved_until = row.shelve_reason = None
            changes.append(_move(row, Trigger.OUT_OF_SERVICE, now, system))

    absent = AlertRule.model_id.not_in(deployed)
    for memory, model_id in session.execute(
        select(AlertRuleState, AlertRule.model_id)
        .join(AlertRule, AlertRule.id == AlertRuleState.rule_id)
        .where(AlertRuleState.out_of_service != absent)
    ).all():
        memory.out_of_service = model_id not in deployed
        memory.levels, memory.clear_count, memory.condition_since = [], 0, None
    session.execute(delete(AlertLimitState).where(AlertLimitState.model_id.not_in(deployed)))
    return _record_all(session, changes)


def _lose_rule(row: Alert, now: datetime, actor: Actor, why: str) -> list[_Change]:
    """Close an alert whose rule is off or gone. One with a limit beside the model as a reason
    only loses the model as another: it ends by itself."""
    if row.conditions is not None:
        _release(row, Source.MODEL)
        return []
    row.condition_active = False
    row.shelved_until = row.shelve_reason = None
    return [_move(row, Trigger.RULE_REMOVED, now, actor, why)]


def close_rule_alerts(
    session: Session, rule_ids: Iterable[int], actor: Actor, now: datetime, why: str
) -> list[AlertChanged]:
    """Close the open alerts of rules that are being removed or switched off: they could
    never clear otherwise, and a sensor alert would hold the band (plan 6.7). The rules'
    persistence memory is cleared, so a rule switched on again counts afresh."""
    ids = list(rule_ids)
    if not ids:
        return []
    rows = session.scalars(
        select(Alert)
        .where(Alert.rule_id.in_(ids), Alert.state.in_(_OPEN))
        .order_by(Alert.id)
        .with_for_update()
    ).all()
    changes: list[_Change] = []
    for row in rows:
        changes += _lose_rule(row, now, actor, why)
    for memory in session.scalars(
        select(AlertRuleState).where(AlertRuleState.rule_id.in_(ids))
    ).all():
        memory.levels, memory.clear_count, memory.condition_since = [], 0, None
    return _record_all(session, changes)


def close_ruleless_alerts(session: Session, now: datetime) -> list[AlertChanged]:
    """Close open alerts whose rule is off or gone. A cycle that is being scored while a rule
    is switched off can raise one that `close_rule_alerts` does not see yet, and nothing else
    would ever clear it."""
    on = select(AlertRule.id).where(AlertRule.enabled)
    rows = session.scalars(
        select(Alert)
        .where(Alert.state.in_(_OPEN), or_(Alert.rule_id.is_(None), Alert.rule_id.not_in(on)))
        .order_by(Alert.id)
        .with_for_update()
    ).all()
    changes: list[_Change] = []
    for row in rows:
        changes += _lose_rule(row, now, Actor.system(), "alert rule is off")
    return _record_all(session, changes)


def rule_states(session: Session, model_id: int) -> dict[int, AlertState]:
    """Each of a model's rules in Figure 6 terms: its open alert's state, Out of service
    while the model is not in service, otherwise Normal."""
    rules = session.scalars(select(AlertRule.id).where(AlertRule.model_id == model_id)).all()
    states = dict.fromkeys(rules, AlertState.NORMAL)
    for memory in session.scalars(
        select(AlertRuleState).where(AlertRuleState.rule_id.in_(rules))
    ).all():
        if memory.out_of_service:
            states[memory.rule_id] = AlertState.OUT_OF_SERVICE
    for alert in session.scalars(
        select(Alert).where(Alert.rule_id.in_(rules), Alert.state.in_(_OPEN))
    ).all():
        if alert.rule_id is not None:
            states[alert.rule_id] = AlertState(alert.state)
    return states


def set_priority(
    session: Session,
    actor: Actor,
    criticality: str,
    severity: Severity,
    priority: str,
    now: datetime,
) -> list[AlertChanged]:
    """Change one matrix cell (FR-ALM-04): audited, and open alerts it covers are
    re-prioritised."""
    authorize(actor, Permission.MODELS, what="the priority matrix")  # decision 5.1
    if criticality not in ("A", "B", "C") or priority not in ("P1", "P2", "P3", "P4"):
        raise AlertError("Criticality is A, B or C and priority P1 to P4")
    entry = session.get(PriorityEntry, (criticality, severity.value))
    before = entry.priority if entry else None
    if entry is None:
        session.add(
            PriorityEntry(criticality=criticality, severity=severity.value, priority=priority)
        )
    else:
        entry.priority = priority
    audit_change(
        session,
        actor,
        entity="priority_matrix",
        entity_id=f"{criticality}:{severity.value}",
        action="update",
        before={"priority": before},
        after={"priority": priority},
    )
    class_of = _criticalities(session)
    changes = []
    for row in session.scalars(
        select(Alert).where(Alert.state.in_(_OPEN), Alert.severity == severity.value)
    ).all():
        if class_of[row.model_id] == criticality and row.priority != priority:
            row.priority = priority
            changes.append(_changed(row, "reprioritise", AlertState(row.state), now, actor))
    return _record_all(session, changes)


# ------------------------------------------------------------------ queries


class AlertColumns:
    """What a caller's part of an AlertQuery may be written over."""

    id = Alert.id
    severity = Alert.severity
    is_open = Alert.state.in_(_OPEN)


@dataclass(frozen=True)
class AlertQuery:
    """Filters for the alert list (FR-ALM-03, ARC §7.3). Empty tuples mean "any"."""

    open_only: bool = True
    model_ids: tuple[int, ...] | None = None  # None: all models (scope already applied)
    states: tuple[AlertState, ...] = ()
    priorities: tuple[str, ...] = ()
    severities: tuple[Severity, ...] = ()
    kind: RuleKind | None = None
    raised_after: datetime | None = None  # age filters (FR-ALM-03)
    raised_before: datetime | None = None
    to_judge: bool = False  # ended and not judged yet; warnings need no judgement
    sort: str = "default"
    # From callers that know more about alerts than this module (plan 9.4), in SQL over
    # AlertColumns: conditions, and the rank for the sorts in RANKED (lowest first, those
    # without one last). The database then reads a page, not every alert there ever was.
    conditions: tuple[ColumnElement[bool], ...] = ()
    rank: ColumnElement[Any] | None = None


_UNACK = (AlertState.ACTIVE_UNACK.value, AlertState.RTN_UNACK.value)
SORTS = ("default", "newest", "oldest", "priority", "severity", "urgency", "persistence", "case")
RANKED = ("urgency", "case")  # ranked by the caller: AlertQuery.rank
UNRANKED = 1_000_000_000


def _sort_columns(
    sort: str = "default", rank: ColumnElement[Any] | None = None
) -> tuple[tuple[Any, str], ...]:
    """The list order as (expression, kind) pairs. All go the same way, up or, for the newest
    first, down, so keyset paging is one row comparison. PDS §4.2 default: unacknowledged
    first, then priority, then age, out of service last; the others let the user sort by age,
    priority or severity."""
    out_of_service = case((Alert.state == AlertState.OUT_OF_SERVICE.value, 1), else_=0)
    acknowledged = case((Alert.state.in_(_UNACK), 0), else_=1)
    severity = case((Alert.severity == Severity.ALERT.value, 0), else_=1)
    raised = (Alert.raised_at, "time")
    orders: dict[str, tuple[tuple[Any, str], ...]] = {
        "default": (
            (out_of_service, "int"),
            (acknowledged, "int"),
            (Alert.priority, "str"),
            raised,
        ),
        "newest": (raised,),
        "oldest": (raised,),
        "priority": ((Alert.priority, "str"), raised),
        "severity": ((severity, "int"), (Alert.priority, "str"), raised),
    }
    by = orders.get(sort)
    if by is None:  # a ranked sort: the rank, then the default order
        if sort == "persistence":
            rank = _persistence_rank()
        ranked = func.coalesce(rank, UNRANKED)
        by = ((ranked, "int"), *_sort_columns("default")[:-1])
    return (*by, (Alert.id, "int"))


def _persistence_rank() -> ColumnElement[Any]:
    """`persistence` in SQL, the most persistent first. Of open alerts only: what a rule meets
    now says nothing of an alert that is closed."""

    def rank(levels: Any, m: Any) -> ColumnElement[Any]:
        each = func.jsonb_array_elements_text(levels)
        level = each.table_valued("value", with_ordinality="n", name="level").render_derived()
        least = case((Alert.severity == Severity.ALERT.value, 2), else_=1)
        met = (
            select(func.count())
            .select_from(level)
            .where(
                level.c.n > func.jsonb_array_length(levels) - m,
                cast(level.c.value, Integer) >= least,
            )
            .correlate_except(level)
            .scalar_subquery()
        )
        share: ColumnElement[Any] = 1000 * met // m
        return 1000 - share

    of_rule = (
        select(rank(AlertRuleState.levels, AlertRule.persistence_m))
        .select_from(AlertRuleState)
        .join(AlertRule, AlertRule.id == AlertRuleState.rule_id)
        .where(AlertRuleState.rule_id == Alert.rule_id)
        .correlate(Alert)
        .scalar_subquery()
    )
    m = func.coalesce(AlertRule.persistence_m, _DEFAULT_M)
    of_limits = (
        select(func.min(rank(AlertLimitState.levels, m)))
        .select_from(AlertLimitState)
        .outerjoin(AlertRule, AlertRule.id == Alert.rule_id)
        .where(
            AlertLimitState.model_id == Alert.model_id,
            AlertLimitState.tag_id == Alert.tag_id,
            Alert.conditions.is_not(None),
        )
        .correlate(Alert)
        .scalar_subquery()
    )
    return case((AlertColumns.is_open, func.least(of_rule, of_limits)))


def _time(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


_CAST: dict[str, Callable[[Any], Any]] = {"int": int, "str": str, "time": _time}


def search_alerts(
    session: Session,
    query: AlertQuery = AlertQuery(),  # noqa: B008  (frozen)
    *,
    after: Sequence[Any] | None = None,
    limit: int = 100,
) -> tuple[list[AlertView], list[Any] | None]:
    """One page of alerts in list order, and the sort key to continue after (keyset
    paging, done in the database: FR-ALM-03 asks for 1,000 alerts filtered in under 1 s)."""
    if query.sort not in SORTS:
        raise AlertError(f"Sort by one of {', '.join(SORTS)}")
    columns = _sort_columns(query.sort, query.rank)
    exprs = [e for e, _ in columns]
    keys = [e.label(f"sort_{i}") for i, e in enumerate(exprs)]
    down = query.sort == "newest"
    stmt = select(Alert, *keys)
    if query.open_only:
        stmt = stmt.where(Alert.state.in_(_OPEN))
    if query.model_ids is not None:
        stmt = stmt.where(Alert.model_id == func.any(list(query.model_ids)))
    if query.states:
        stmt = stmt.where(Alert.state.in_([s.value for s in query.states]))
    if query.priorities:
        stmt = stmt.where(Alert.priority.in_(query.priorities))
    if query.severities:
        stmt = stmt.where(Alert.severity.in_([s.value for s in query.severities]))
    if query.kind is not None:
        stmt = stmt.where(Alert.kind == query.kind.value)
    if query.to_judge:
        stmt = stmt.where(
            Alert.judgement.is_(None),
            Alert.severity == Severity.ALERT.value,
            Alert.condition_active.is_(False),
        )
    stmt = stmt.where(*query.conditions)
    if query.raised_after is not None:
        stmt = stmt.where(Alert.raised_at >= query.raised_after)
    if query.raised_before is not None:
        stmt = stmt.where(Alert.raised_at < query.raised_before)
    if after is not None:
        try:
            values = [literal(_CAST[kind](v)) for (_, kind), v in zip(columns, after, strict=True)]
        except (TypeError, ValueError):
            raise AlertError("The cursor belongs to another sort order") from None
        here, there = tuple_(*exprs), tuple_(*values)
        stmt = stmt.where(here < there if down else here > there)
    order = [key.desc() for key in keys] if down else keys
    rows = session.execute(stmt.order_by(*order).limit(limit + 1)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    views = [_view(row[0]) for row in rows]
    if not more or not rows:
        return views, None
    return views, [
        value.isoformat() if kind == "time" else value
        for (_, kind), value in zip(columns, rows[-1][1:], strict=True)
    ]


def list_alerts(
    session: Session, *, open_only: bool = True, model_id: int | None = None
) -> list[AlertView]:
    """Every alert in list order (for the command line)."""
    query = AlertQuery(open_only=open_only, model_ids=(model_id,) if model_id else None)
    views, _ = search_alerts(session, query, limit=1_000_000)
    return views


def alert_counts(
    session: Session, model_ids: Sequence[int] | None = None
) -> dict[str, dict[str, int]]:
    """Open alerts by priority, split into unacknowledged and all (fleet KPIs, SCR-01).
    Out-of-service alerts are not counted: they have no priority. Warnings, which are on the
    watch list, are counted apart."""
    alert = Alert.severity == Severity.ALERT.value
    unacknowledged = Alert.state.in_(_UNACK)
    stmt = select(
        Alert.priority,
        func.count().filter(alert),
        func.count().filter(alert, unacknowledged),
        func.count().filter(~alert),
    ).where(Alert.state.in_(_OPEN), Alert.state != AlertState.OUT_OF_SERVICE.value)
    if model_ids is not None:
        stmt = stmt.where(Alert.model_id.in_(model_ids))
    rows = session.execute(stmt.group_by(Alert.priority)).all()
    return {
        "open": {p: int(n) for p, n, _, _ in rows if n},
        "unacknowledged": {p: int(u) for p, _, u, _ in rows if u},
        "warnings": {p: int(w) for p, _, _, w in rows if w},
    }


def persistence(session: Session, alert_ids: Iterable[int]) -> dict[int, tuple[int, int]]:
    """For each alert, how many of its rule's last m cycles met its severity, and m
    ("5 of 5", SCR-02); of an alert with more reasons than one, of the one that met it most.
    Alerts whose rule is gone or has no memory yet are left out."""
    ids = sorted(set(alert_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(Alert.id, Alert.severity, AlertRule.persistence_m, AlertRuleState.levels)
        .join(AlertRule, AlertRule.id == Alert.rule_id)
        .join(AlertRuleState, AlertRuleState.rule_id == Alert.rule_id)
        .where(Alert.id.in_(ids))
    ).all()
    limits = session.execute(
        select(
            Alert.id,
            Alert.severity,
            func.coalesce(AlertRule.persistence_m, _DEFAULT_M),
            AlertLimitState.levels,
        )
        .join(
            AlertLimitState,
            and_(
                AlertLimitState.model_id == Alert.model_id, AlertLimitState.tag_id == Alert.tag_id
            ),
        )
        .outerjoin(AlertRule, AlertRule.id == Alert.rule_id)
        .where(Alert.id.in_(ids), Alert.conditions.is_not(None))
    ).all()
    out: dict[int, tuple[int, int]] = {}
    for alert_id, severity, m, levels in (*rows, *limits):
        at_least = 2 if severity == Severity.ALERT.value else 1
        recent = list(levels or [])[-m:]
        met = sum(1 for x in recent if x >= at_least)
        out[int(alert_id)] = (max(met, out.get(int(alert_id), (0, 0))[0]), int(m))
    return out


_RETURNED = (Trigger.CLEAR.value, Trigger.WARNING_OVER.value)


def cleared_times(session: Session, alert_ids: Iterable[int]) -> dict[int, datetime]:
    """When each alert's condition last returned to normal (the end of its bar on a trend,
    SCR-03). Only meaningful while the condition is inactive."""
    ids = sorted(set(alert_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(AlertEvent.alert_id, func.max(AlertEvent.ts))
        .where(AlertEvent.alert_id.in_(ids), AlertEvent.action.in_(_RETURNED))
        .group_by(AlertEvent.alert_id)
    ).all()
    return {int(a): t for a, t in rows}


def alerts_raised_since(session: Session, since: datetime) -> dict[int, int]:
    """Alerts raised per model since a time, warnings left out (the alert rate on the model
    list, SCR-10)."""
    query = select(Alert.model_id, func.count()).where(
        Alert.raised_at >= since, Alert.severity == Severity.ALERT.value
    )
    rows = session.execute(query.group_by(Alert.model_id)).all()
    return {int(m): int(n) for m, n in rows}


@dataclass(frozen=True)
class RaisedAlerts:
    """How many alerts of one model, severity and judgement were raised in a period."""

    model_id: int
    severity: Severity
    judgement: Judgement | None
    count: int


def alerts_raised(session: Session, start: datetime, end: datetime) -> list[RaisedAlerts]:
    """The alerts raised in [start, end), for the performance figures."""
    rows = session.execute(
        select(Alert.model_id, Alert.severity, Alert.judgement, func.count())
        .where(Alert.raised_at >= start, Alert.raised_at < end)
        .group_by(Alert.model_id, Alert.severity, Alert.judgement)
    ).all()
    return [RaisedAlerts(m, Severity(s), Judgement(j) if j else None, n) for m, s, j, n in rows]


def alert_reached(session: Session, alert_ids: Iterable[int]) -> dict[int, datetime]:
    """When each alert first had the severity Alert: until then it was a warning, which
    tells nobody. Alerts that stayed warnings are left out."""
    rows = session.execute(
        select(AlertEvent.alert_id, func.min(AlertEvent.ts))
        .where(
            AlertEvent.alert_id.in_(sorted(set(alert_ids))),
            AlertEvent.severity == Severity.ALERT.value,
            AlertEvent.action.in_((Trigger.RAISE.value, Trigger.ESCALATE.value)),
        )
        .group_by(AlertEvent.alert_id)
    ).all()
    return {int(a): t for a, t in rows}


# Alerts that the model's own rules raised or hold. The others say that a fixed limit is passed,
# whatever the model finds.
_OF_THE_MODEL = or_(
    Alert.conditions.is_(None),
    Alert.conditions.has_key(Source.MODEL.value),
    Alert.trace.has_key("rule"),
)


def alerts_raised_between(session: Session, model_id: int, start: datetime, end: datetime) -> int:
    """How many alerts a model itself raised in [start, end), not a limit beside it."""
    count = session.scalar(
        select(func.count())
        .select_from(Alert)
        .where(
            Alert.model_id == model_id,
            Alert.raised_at >= start,
            Alert.raised_at < end,
            _OF_THE_MODEL,
        )
    )
    return int(count or 0)


def zone_alert_models(session: Session) -> dict[int, int]:
    """For each tag whose vibration zone holds an open alert, the model that has the alert."""
    rows = session.execute(
        select(Alert.tag_id, Alert.model_id)
        .where(
            Alert.state.in_(_OPEN),
            Alert.state != AlertState.OUT_OF_SERVICE.value,
            Alert.condition_active,
            Alert.conditions.has_key(Source.ZONE.value),
        )
        .order_by(Alert.id.desc())  # of two, the older one stays
    )
    return {int(tag_id): model_id for tag_id, model_id in rows if tag_id is not None}


def open_alerts_by_model(
    session: Session, *, warnings: bool = False, of_the_model: bool = False
) -> dict[int, int]:
    """Open alerts per model, out of service left out (active-alert counts, SCR-01); with
    `warnings` those on the watch list too, with `of_the_model` without those that only a
    limit beside it holds."""
    query = select(Alert.model_id, func.count()).where(
        Alert.state.in_(_OPEN), Alert.state != AlertState.OUT_OF_SERVICE.value
    )
    if of_the_model:
        query = query.where(_OF_THE_MODEL)
    if not warnings:
        query = query.where(Alert.severity == Severity.ALERT.value)
    rows = session.execute(query.group_by(Alert.model_id)).all()
    return {int(m): int(n) for m, n in rows}


def get_alerts(session: Session, alert_ids: Iterable[int]) -> list[AlertView]:
    """Alerts by ID, in ID order; AlertError names any that do not exist."""
    return [_view(r) for r in _load(session, alert_ids, lock=False)]


def get_alert(session: Session, alert_id: int) -> AlertView:
    return _view(_load(session, [alert_id], lock=False)[0])


def held_by_outage(session: Session, now: datetime) -> ColumnElement[bool]:
    """`held_alerts` for a query over alerts."""
    plan = outage_plan(session, now)
    assets = model_assets(session) if plan.by_asset else {}
    held = [m for m, (asset_id, _) in assets.items() if plan.until(asset_id, now) is not None]
    return and_(Alert.condition_active, Alert.model_id == func.any(held))


def held_alerts(
    session: Session, alerts: Iterable[AlertView], now: datetime
) -> dict[int, datetime]:
    """The active alerts among these that a planned outage of their equipment holds (ISA-18.2,
    suppressed by design), and when it ends. They stay listed, but ask nothing of anybody: the
    forecasts behind them are of a machine that was running."""
    active = [a for a in alerts if a.condition_active]
    plan = outage_plan(session, now) if active else None
    if plan is None or not plan.by_asset:
        return {}
    assets = model_assets(session)
    until = {a.id: plan.until(assets[a.model_id][0], now) for a in active}
    return {alert_id: end for alert_id, end in until.items() if end is not None}


def alert_severities(session: Session, alert_ids: Iterable[int]) -> dict[int, Severity]:
    """The severity of each of these alerts that exists."""
    found = session.execute(
        select(Alert.id, Alert.severity).where(Alert.id.in_(sorted(set(alert_ids))))
    )
    return {i: Severity(severity) for i, severity in found}


def alert_history(session: Session, alert_id: int) -> list[AlertEvent]:
    return list(
        session.scalars(
            select(AlertEvent).where(AlertEvent.alert_id == alert_id).order_by(AlertEvent.id)
        ).all()
    )


@dataclass(frozen=True)
class AlertEventView:
    """One entry of the alert event log (ISA-18.2), for readers that follow it."""

    id: int
    alert_id: int
    ts: datetime  # the cycle (raise, escalate) or the moment of the action
    action: str
    to_state: str
    severity: str
    priority: str
    recorded_at: datetime  # when it was written


def alert_events_since(
    session: Session, after_id: int, actions: Iterable[str], limit: int = 1000
) -> list[AlertEventView]:
    """Events after `after_id`, oldest first (the notifier's cursor, plan 8.5)."""
    rows = session.scalars(
        select(AlertEvent)
        .where(AlertEvent.id > after_id, AlertEvent.action.in_(list(actions)))
        .order_by(AlertEvent.id)
        .limit(limit)
    ).all()
    return [
        AlertEventView(
            r.id, r.alert_id, r.ts, r.action, r.to_state, r.severity, r.priority, r.recorded_at
        )
        for r in rows
    ]


def last_alert_event_id(session: Session) -> int:
    return int(session.scalar(select(func.max(AlertEvent.id))) or 0)
