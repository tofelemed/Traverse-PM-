"""Alert rule definitions (UCS §6.6, FR-ALM-01). Pure logic; evaluation arrives in 4.2.

A model has one Deviation Index rule and optional sensor rules on |z|. Each has a warning
and an alert limit (DI in %, sensor rules in |z|), persistence (raise when the condition
holds in n of the last m cycles, default 3 of 5), an on-delay (default 0 s) and a deadband
(clear when below limit x (1 - deadband) for k cycles, default 10 % for 5 cycles).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class AlertRuleError(ValueError):
    """An alert rule that cannot be accepted."""


class RuleKind(StrEnum):
    DI = "di"
    SENSOR = "sensor"


class Source(StrEnum):
    """What can hold a sensor's alert. All but the model compare the reading with a limit that
    does not depend on the training; the alert lasts while any of them holds."""

    MODEL = "model"  # the sensor's rule on |z|
    ZONE = "zone"  # a vibration zone boundary of the tag (ISO 20816)
    ALARM = "alarm"  # the tag's DCS alarm limit, while the equipment settles after a start
    STARTUP = "startup"  # the range of the earlier starts, while it settles


class Judgement(StrEnum):
    """What an alert turned out to be, given once its condition has ended."""

    REAL = "real"
    FALSE = "false"
    SENSOR_ISSUE = "sensor_issue"
    KNOWN_CONDITION = "known_condition"
    OUTAGE = "outage"  # the equipment was being stopped, started or worked on


JUDGEMENT_TEXT = {  # as the alert's history says it
    Judgement.REAL: "Real problem",
    Judgement.FALSE: "False alert",
    Judgement.SENSOR_ISSUE: "Sensor issue",
    Judgement.KNOWN_CONDITION: "Known condition",
    Judgement.OUTAGE: "Stop, start or maintenance",
}


DEFAULT_SENSOR_WARNING = 3.0  # |z|, UCS §6.4
DEFAULT_SENSOR_ALERT = 5.0


@dataclass(frozen=True)
class LimitCheck:
    """One reading against one limit beside the model, in one cycle.

    Without a `level` the limit applies but could not be judged, as when the reading is not
    usable: the cycle counts neither for nor against. A limit that holds an alert and is not
    given at all no longer applies, and the alert clears."""

    tag_id: int
    source: Source
    level: int | None = None  # 0 within, 1 warning, 2 alert
    clear: bool = False  # far enough within to count for clearing
    value: float | None = None  # the reading, in the tag's unit
    text: str = ""  # what a warning says: "Zone C, above 4.5 mm/s"
    alert_text: str = ""  # what an alert says
    on_delay_s: int = 0  # how long it must last beside the persistence
    raises: bool = True  # False: it only keeps and clears an alert that it holds already
    since: datetime | None = None  # the start under way: what came before it does not count


@dataclass(frozen=True)
class Condition:
    """One reason for a sensor's alert, with the worst severity it had."""

    source: Source
    severity: str  # Warning or Alert
    text: str = ""  # of the model: empty, its rule is in the trace


@dataclass(frozen=True)
class AlertRuleSpec:
    kind: RuleKind
    warning: float
    alert: float
    tag_id: int | None = None  # sensor rules only
    persistence_n: int = 3
    persistence_m: int = 5
    on_delay_s: int = 0
    deadband: float = 0.10
    clear_cycles: int = 5
    enabled: bool = True

    def __post_init__(self) -> None:
        what = "DI rule" if self.kind is RuleKind.DI else f"Sensor rule on tag {self.tag_id}"
        if (self.kind is RuleKind.DI) != (self.tag_id is None):
            raise AlertRuleError("A DI rule has no tag; a sensor rule needs one")
        if not (math.isfinite(self.warning) and math.isfinite(self.alert)):
            raise AlertRuleError(f"{what}: limits must be numbers")
        if not 0 < self.warning < self.alert:
            raise AlertRuleError(f"{what}: limits need 0 < warning < alert")
        # PHI-001 §1, §15: one reading never raises an alert.
        if not 2 <= self.persistence_n <= self.persistence_m:
            raise AlertRuleError(f"{what}: persistence needs 2 <= n <= m")
        if self.on_delay_s < 0:
            raise AlertRuleError(f"{what}: on-delay cannot be negative")
        if not 0 <= self.deadband < 1:
            raise AlertRuleError(f"{what}: deadband must be from 0 up to (not including) 100 %")
        if self.clear_cycles < 1:
            raise AlertRuleError(f"{what}: clearing needs at least 1 cycle")

    @property
    def key(self) -> tuple[RuleKind, int | None]:
        return (self.kind, self.tag_id)


@dataclass(frozen=True)
class AlertRuleView:
    id: int
    model_id: int
    spec: AlertRuleSpec
