"""Alert evaluation and the alert state model (UCS §6.6 and Figure 6, FR-ALM-01, -02).

Pure logic, no database. Each cycle a rule's value (DI in %, or a sensor's |z|) is
classed as below the warning limit, at warning or at alert level, and kept in the rule's
memory for its last m evaluated cycles.

- Raise: the condition (warning level or above) holds in n of the last m evaluated cycles
  (default 3 of 5), now, and for at least the on-delay (default 0 s). The new alert's
  severity is Alert if the alert level itself holds in n of the last m, else Warning.
- Escalate: an active Warning alert becomes Alert when the alert level holds in n of m.
  It is the same alert (UCS §6.6). Severity never drops while the alert is active
  (implementation plan, decision for 4.2).
- Clear: the value stays below the warning limit x (1 - deadband) for k consecutive
  evaluated cycles (default 10 % for 5).

Cycles where the rule is not evaluated (insufficient data, not in the operating mode, an
excluded sensor) leave the memory unchanged: they neither count for nor against.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from pmp.alerting.domain import (
    DEFAULT_SENSOR_ALERT,
    DEFAULT_SENSOR_WARNING,
    AlertRuleSpec,
    LimitCheck,
    RuleKind,
)


class AlertError(ValueError):
    """An alert action that is not allowed in the alert's state."""


class AlertState(StrEnum):
    NORMAL = "Normal"
    ACTIVE_UNACK = "Active-Unacknowledged"
    ACTIVE_ACK = "Active-Acknowledged"
    RTN_UNACK = "RTN-Unacknowledged"
    SHELVED = "Shelved"
    OUT_OF_SERVICE = "Out of service"


class Severity(StrEnum):
    WARNING = "Warning"
    ALERT = "Alert"


class Trigger(StrEnum):
    RAISE = "raise"  # condition persistent (also re-activates an RTN-unacknowledged alert)
    ESCALATE = "escalate"  # Warning -> Alert on the same alert: to be acknowledged again
    CLEAR = "clear"  # condition returned to normal
    WARNING_OVER = "warning_over"  # the condition of a warning returned to normal
    ACK = "acknowledge"
    SHELVE = "shelve"
    EXPIRE_ACTIVE = "unshelve_active"  # shelf ended (expiry or unshelve), condition true
    EXPIRE_NORMAL = "unshelve_normal"  # shelf ended, condition false
    OUT_OF_SERVICE = "out_of_service"  # model paused or retired
    RETURN_TO_SERVICE = "return_to_service"  # model resumed or redeployed
    RULE_REMOVED = "rule_removed"  # the rule was removed or switched off (plan 6.7)


S = AlertState
_ANY_OPEN = (S.ACTIVE_UNACK, S.ACTIVE_ACK, S.RTN_UNACK, S.SHELVED)
TRANSITIONS: dict[tuple[AlertState, Trigger], AlertState] = {
    (S.NORMAL, Trigger.RAISE): S.ACTIVE_UNACK,
    (S.RTN_UNACK, Trigger.RAISE): S.ACTIVE_UNACK,
    # Not in Figure 6: an acknowledged alert whose condition had ended without closing it
    (S.ACTIVE_ACK, Trigger.RAISE): S.ACTIVE_UNACK,
    (S.ACTIVE_UNACK, Trigger.ACK): S.ACTIVE_ACK,
    (S.ACTIVE_UNACK, Trigger.CLEAR): S.RTN_UNACK,
    (S.RTN_UNACK, Trigger.ACK): S.NORMAL,
    (S.ACTIVE_ACK, Trigger.CLEAR): S.NORMAL,
    # Not in Figure 6: a warning needs no acknowledgement (watch list, ISA-18.2)
    **{(state, Trigger.WARNING_OVER): S.NORMAL for state in (S.ACTIVE_UNACK, S.ACTIVE_ACK)},
    (S.ACTIVE_UNACK, Trigger.SHELVE): S.SHELVED,
    (S.ACTIVE_ACK, Trigger.SHELVE): S.SHELVED,
    (S.SHELVED, Trigger.EXPIRE_ACTIVE): S.ACTIVE_UNACK,
    (S.SHELVED, Trigger.EXPIRE_NORMAL): S.NORMAL,
    (S.ACTIVE_UNACK, Trigger.ESCALATE): S.ACTIVE_UNACK,
    (S.ACTIVE_ACK, Trigger.ESCALATE): S.ACTIVE_UNACK,
    (S.SHELVED, Trigger.ESCALATE): S.SHELVED,
    # Figure 6: "Normal --> OutOfService: model paused"; any state moves there
    **{(state, Trigger.OUT_OF_SERVICE): S.OUT_OF_SERVICE for state in (S.NORMAL, *_ANY_OPEN)},
    (S.OUT_OF_SERVICE, Trigger.RETURN_TO_SERVICE): S.NORMAL,
    # Not in Figure 6, which assumes rules last: an alert whose rule is removed or switched
    # off can never clear, so it closes (to Normal) with the reason recorded (plan 6.7).
    **{(state, Trigger.RULE_REMOVED): S.NORMAL for state in (*_ANY_OPEN, S.OUT_OF_SERVICE)},
}


def transition(state: AlertState, trigger: Trigger) -> AlertState:
    """The next state, or AlertError naming the state the alert is in."""
    target = TRANSITIONS.get((state, trigger))
    if target is None:
        raise AlertError(f"Cannot {trigger.value.replace('_', ' ')} an alert that is {state.value}")
    return target


# ------------------------------------------------------------------ evaluation


@dataclass(frozen=True)
class RuleMemory:
    """What a rule remembers between cycles (stored per rule, survives restarts)."""

    levels: tuple[int, ...] = ()  # last m evaluated cycles: 0 normal, 1 warning, 2 alert
    clear_count: int = 0  # consecutive evaluated cycles below the clearing threshold
    condition_since: datetime | None = None  # start of the current run at warning or above


@dataclass(frozen=True)
class StepResult:
    memory: RuleMemory
    level: int  # this cycle: 0, 1 or 2
    raise_to: Severity | None  # raise (if inactive) or escalate (if active) to this severity
    cleared: bool  # an active condition returned to normal


def level_of(spec: AlertRuleSpec, value: float) -> int:
    if value >= spec.alert:
        return 2
    if value >= spec.warning:
        return 1
    return 0


def step(
    spec: AlertRuleSpec,
    memory: RuleMemory,
    value: float,
    ts: datetime,
    active: Severity | None,
) -> StepResult:
    """One evaluated cycle. `active` is the severity of the rule's alert while its
    condition is active (also while shelved), or None."""
    below = value < spec.warning * (1 - spec.deadband)
    return step_level(spec, memory, level_of(spec, value), below, ts, active)


def step_level(
    spec: AlertRuleSpec,
    memory: RuleMemory,
    level: int,
    below: bool,
    ts: datetime,
    active: Severity | None,
) -> StepResult:
    """`step` for a cycle already judged: its level, and whether it counts for clearing. Of
    the spec only the persistence, on-delay and clearing are used."""
    levels = (*memory.levels, level)[-spec.persistence_m :]
    since = (memory.condition_since or ts) if level > 0 else None

    def persistent(at_least: int) -> bool:
        return sum(1 for x in levels if x >= at_least) >= spec.persistence_n

    delay_ok = since is not None and ts - since >= timedelta(seconds=spec.on_delay_s)

    if active is None:
        raise_to = None
        if level > 0 and delay_ok and persistent(1):
            raise_to = Severity.ALERT if persistent(2) else Severity.WARNING
        return StepResult(RuleMemory(levels, 0, since), level, raise_to, False)

    escalate = Severity.ALERT if active is Severity.WARNING and persistent(2) and delay_ok else None
    clear_count = memory.clear_count + 1 if below else 0
    if clear_count >= spec.clear_cycles:
        return StepResult(RuleMemory(), level, None, True)
    return StepResult(RuleMemory(levels, clear_count, since), level, escalate, False)


def limit_spec(rule: AlertRuleSpec | None, check: LimitCheck) -> AlertRuleSpec:
    """How long a limit beside the model must be passed: as the sensor's own rule says, or the
    usual for a sensor without one."""
    spec = rule or AlertRuleSpec(
        RuleKind.SENSOR, DEFAULT_SENSOR_WARNING, DEFAULT_SENSOR_ALERT, tag_id=check.tag_id
    )
    return replace(spec, on_delay_s=max(spec.on_delay_s, check.on_delay_s))


class PastLimits:
    """What the limits beside a model hold in cycles that are over, each after the one before
    it. They count as in live cycles, but there is no alert: nothing is stored or sent."""

    def __init__(self, rules: Mapping[int, AlertRuleSpec]) -> None:
        """`rules`: the enabled rules of the model's sensors, by tag."""
        self._rules = rules
        self._memory: dict[int, tuple[datetime, RuleMemory]] = {}
        self._active: dict[int, Severity] = {}

    def judge(
        self, ts: datetime, checks: Iterable[LimitCheck], outage_ended: datetime | None = None
    ) -> dict[int, Severity]:
        """The severity of each tag whose limit holds at `ts`; one check of each tag."""
        for check in checks:
            if check.level is None:
                continue
            tag_id, active = check.tag_id, self._active.get(check.tag_id)
            last, memory = self._memory.get(tag_id, (ts, RuleMemory()))
            if any(t is not None and last < t for t in (check.since, outage_ended)):
                memory = RuleMemory()
            spec = limit_spec(self._rules.get(tag_id), check)
            result = step_level(spec, memory, check.level, check.clear, ts, active)
            self._memory[tag_id] = ts, result.memory
            if result.raise_to is not None:
                self._active[tag_id] = result.raise_to
            elif result.cleared:
                del self._active[tag_id]
        return dict(self._active)


# ------------------------------------------------------------------ replay (tests, 9.2)


@dataclass(frozen=True)
class ReplayStep:
    state: AlertState
    severity: Severity | None


def clearing(severity: Severity | str | None) -> Trigger:
    """What the end of the condition does to an open alert. A warning is on the watch list and
    asks nobody to respond (ISA-18.2), so it closes without an acknowledgement."""
    return Trigger.WARNING_OVER if severity == Severity.WARNING else Trigger.CLEAR


def replay(
    spec: AlertRuleSpec,
    values: Sequence[float | None],
    start: datetime,
    cycle_s: int = 60,
    acknowledge_at: Sequence[int] = (),
) -> list[ReplayStep]:
    """Run one rule over a value sequence (None: not evaluated that cycle) with no shelving
    or out-of-service, acknowledging after the cycles listed. Returns the alert's state and
    severity after each cycle."""
    memory = RuleMemory()
    state, severity, condition_active = AlertState.NORMAL, None, False
    out: list[ReplayStep] = []
    for i, value in enumerate(values):
        ts = start + timedelta(seconds=cycle_s * i)
        if value is not None:
            result = step(spec, memory, value, ts, severity if condition_active else None)
            memory = result.memory
            if result.raise_to is not None:
                if not condition_active:
                    state = transition(state, Trigger.RAISE)
                    condition_active = True
                elif result.raise_to is not severity:
                    state = transition(state, Trigger.ESCALATE)
                severity = result.raise_to
            elif result.cleared:
                state = transition(state, clearing(severity))
                condition_active = False
        if i in acknowledge_at and state in (AlertState.ACTIVE_UNACK, AlertState.RTN_UNACK):
            state = transition(state, Trigger.ACK)
        if state is AlertState.NORMAL:
            severity = None
        out.append(ReplayStep(state, severity))
    return out
