"""The message formats (docs/gateway-icd.md §6): loop results, and instrument health either as
the changes of an instrument or as its whole state.

The producers' field names are known only here, so a change of a payload is made only here.
Unknown fields are ignored, because both producers add fields without a new version. The block
`pmp_ext` is optional: what can be worked out from the message itself is worked out here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    Field,
    ValidationError,
)

from pmp.core import time_problem

MAX_BYTES = 256 * 1024
Flag = Literal["F", "C", "S", "M"]
Identifier = Annotated[str, Field(min_length=1, max_length=128)]


def _utc(moment: datetime) -> datetime:
    problem = time_problem(moment, "the time")
    if problem is not None:
        raise ValueError(problem)
    return moment.astimezone(UTC)


Utc = Annotated[AwareDatetime, AfterValidator(_utc)]
Fraction = Annotated[float, Field(ge=0, le=1)]


class MessageError(ValueError):
    """The message cannot be used; the text says why."""


def _read(text: str | bytes) -> Any:
    """JSON; NaN and Infinity, which some producers write for "no figure", are null."""
    return json.loads(text, parse_constant=lambda _: None)


# ------------------------------------------------------------------ instrument health


class Diagnostic(BaseModel):
    diagnostic_id: Identifier
    native_code: str = ""
    message: str = ""
    flags: list[Flag] = Field(min_length=1)
    measurement_impact: str = "UNKNOWN"
    first_observed_at: Utc
    cause: str = ""
    remedy: str = ""


class State(BaseModel):
    active_flags: list[Flag]
    native_status: str = ""
    collection_state: Literal["VERIFIED", "STALE", "UNKNOWN", "OFFLINE"]
    measurement_impact: str = "UNKNOWN"
    diagnostics: list[Diagnostic] = Field(max_length=64)


class LoopLink(BaseModel):
    loop_id: Identifier
    signal_role: str = ""
    link_kind: str = ""


class DiagnosticExtra(BaseModel):
    diagnostic_id: Identifier
    severity: int | None = Field(default=None, ge=1, le=5)
    confidence_pct: float | None = Field(default=None, ge=0, le=100)


class Cleared(BaseModel):
    diagnostic_id: Identifier
    ended_at: Utc
    close_reason: str = ""


class InstrumentExtra(BaseModel):
    tag_name: str | None = None
    loop_links: list[LoopLink] | None = None
    diagnostics: list[DiagnosticExtra] = []
    cleared: list[Cleared] = []


class InstrumentState(BaseModel):
    """STATE_SNAPSHOT or STATE_EVENT: both carry the full state after the change."""

    message_kind: Literal["STATE_SNAPSHOT", "STATE_EVENT"]
    site_id: Identifier
    device_id: Identifier
    source_id: Identifier
    producer_id: Identifier
    producer_epoch: int = Field(ge=0)
    sequence: int = Field(ge=0)
    observed_at: Utc
    verified_at: Utc
    state_complete: bool
    scan_interval_s: float | None = Field(default=None, gt=0, le=86400)
    state: State
    pmp_ext: InstrumentExtra = InstrumentExtra()


class SourceAvailability(BaseModel):
    message_kind: Literal["SOURCE_AVAILABILITY"]
    site_id: Identifier
    source_id: Identifier
    producer_epoch: int = Field(ge=0)
    published_at: Utc
    state: Literal["ONLINE", "OFFLINE", "DEGRADED"]
    since: Utc


Text = Annotated[str, BeforeValidator(lambda v: "" if v is None else str(v))]


class EpisodeOpened(BaseModel):
    """A condition of an instrument began."""

    episode_id: Identifier
    device_id: Identifier
    source_system: Text = ""
    ne107_category: Flag
    fault_code: Text = ""
    severity: int | None = Field(default=None, ge=1, le=5)
    started_at: Utc
    tag_name: str | None = None
    # To be added by the application (product owner, 31 December 2026); its database has them.
    fault_message: Text = ""
    fault_cause: Text = ""
    fault_remedy: Text = ""

    @property
    def at(self) -> datetime:
        return self.started_at


class EpisodeClosed(BaseModel):
    episode_id: Identifier
    device_id: Identifier
    source_system: Text = ""
    ended_at: Utc
    close_reason: Text = ""
    duration_seconds: float = Field(default=0, ge=0)
    tag_name: str | None = None

    @property
    def at(self) -> datetime:
        return self.ended_at


class HealthChanged(BaseModel):
    device_id: Identifier
    source_system: Text = ""
    new_health: Literal["GOOD", "FAILURE", "OUT_OF_SPEC", "MAINTENANCE_REQUIRED", "CHECK_FUNCTION"]
    last_diagnostic_ts: Utc
    tag_name: str | None = None

    @property
    def at(self) -> datetime:
        return self.last_diagnostic_ts

    @property
    def flags(self) -> list[str]:
        return [] if self.new_health == "GOOD" else [_HEALTH_FLAG[self.new_health]]


_HEALTH_FLAG = {
    "FAILURE": "F",
    "OUT_OF_SPEC": "S",
    "MAINTENANCE_REQUIRED": "M",
    "CHECK_FUNCTION": "C",
}
InstrumentChange = EpisodeOpened | EpisodeClosed | HealthChanged


# ------------------------------------------------------------------ loop results


class Hypothesis(BaseModel):
    score: Fraction
    state: str


class LoopExtra(BaseModel):
    site_id: Identifier | None = None
    valve_id: str | None = None


FINDINGS = ("SUSPECTED_", "CONFIRMED_")
SYMPTOMS = ("DETECTED_", "CLASSIFIED_")


class LoopResult(BaseModel):
    """One window of one loop. A number that is null was not evaluated; it is never 0."""

    loop_id: Identifier
    window_kind: str
    start_ms: int = Field(alias="windowStartMs")
    end_ms: int = Field(alias="windowEndMs")
    purpose: str
    calculation_version: str = Field(default="", alias="calculationVersion")
    diagnosis: str
    severity: str = ""
    confidence: Fraction = 0
    recommendation: str = ""
    observability_flags: list[str] = []
    hypotheses: dict[str, Hypothesis] = {}
    auto_pct: Fraction | None = None
    manual_pct: Fraction | None = None
    completeness: float | None = None
    bad_quality_pct: Fraction | None = None
    saturation_pct: Fraction | None = None
    rmse: float | None = None
    oce: float | None = None
    op_travel: float | None = None
    reversals_per_hour: float | None = None
    acf_regularity: float | None = None
    validated_period_s: float | None = None
    triangularity: float | None = None
    gate3_status: str = ""
    gate4_status: str = ""
    pmp_ext: LoopExtra = LoopExtra()

    @property
    def window_start(self) -> datetime:
        return datetime.fromtimestamp(self.start_ms / 1000, UTC)

    @property
    def window_end(self) -> datetime:
        return datetime.fromtimestamp(self.end_ms / 1000, UTC)

    @property
    def judged(self) -> bool:
        return self.diagnosis != "INSUFFICIENT_DATA" and not self.diagnosis.startswith("EXCLUDED_")

    @property
    def control_mode(self) -> str | None:
        if self.auto_pct is None:
            return None
        if self.manual_pct is not None and self.manual_pct >= 0.50:
            return "MANUAL"
        return "AUTO" if self.auto_pct >= 0.95 else "MIXED"

    @property
    def understood(self) -> bool:
        """The verdict is a word this version knows."""
        return not self.judged or self.diagnosis.startswith(("NO_CALL", *FINDINGS, *SYMPTOMS))

    @property
    def grade(self) -> str:
        """Acceptable is only said of the verdict "no call". Sticking is judged by its
        hypothesis, so a qualified one is at least a symptom; an unknown verdict is no fault
        found, with limits (gateway ICD, section 6)."""
        if not self.judged:
            return "NOT_ASSESSABLE"
        if self.diagnosis.startswith(FINDINGS):
            return "FINDING"
        stiction = self.hypotheses.get("STICTION")
        sticks = stiction is not None and stiction.state.upper() == "QUALIFIED"
        if sticks or self.diagnosis.startswith(SYMPTOMS):
            return "SYMPTOM_ONLY"
        if not self.understood:
            return "NO_FAULT_LIMITED"
        within = (
            (self.auto_pct or 0) >= 0.95
            and self.saturation_pct is not None
            and self.saturation_pct <= 0.10
            and self.gate3_status == "PASS"
            and self.gate4_status != "STRONG"
        )
        return "ACCEPTABLE" if within else "NO_FAULT_LIMITED"


Message = InstrumentState | SourceAvailability | InstrumentChange | LoopResult


def parse(topic: str, payload: bytes | str, site: str | None = None) -> tuple[str, Message]:
    """The message and its site: `site` if neither the message nor its topic names one. A topic
    of the layout traverse/<application>/v1/... must name the same site and object."""
    if len(payload) > MAX_BYTES:
        raise MessageError(f"larger than {MAX_BYTES // 1024} KiB")
    try:
        data = _read(payload)
    except (ValueError, UnicodeDecodeError) as error:
        raise MessageError(f"not JSON: {error}") from None
    if not isinstance(data, dict):
        raise MessageError("not a JSON object")
    kind = data.get("message_kind", data.get("eventType"))
    model = _MODELS.get(str(kind))
    if model is None:
        raise MessageError(f"unknown kind of message: {str(kind)[:60]}")
    try:
        body = data.get("data") if model in _CHANGES else data
        message: Message = model.model_validate(body)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise MessageError(f"{where}: {first['msg']}"[:500]) from None
    return _site(topic.split("/"), message, site), message


_CHANGES: tuple[type[BaseModel], ...] = (EpisodeOpened, EpisodeClosed, HealthChanged)
_MODELS: dict[str, type[Message]] = {
    "STATE_SNAPSHOT": InstrumentState,
    "STATE_EVENT": InstrumentState,
    "SOURCE_AVAILABILITY": SourceAvailability,
    "EPISODE_OPENED": EpisodeOpened,
    "EPISODE_CLOSED": EpisodeClosed,
    "DEVICE_HEALTH_CHANGED": HealthChanged,
    "CPLM_GATE_RESULT": LoopResult,
}


def _site(topic: list[str], message: Message, default: str | None) -> str:
    # traverse/<application>/v1/<tenant>/<site>/<devices|sources|loops>/<id>/...
    own_site: str | None
    site, named = (topic[4], topic[6]) if len(topic) >= 7 else (None, None)
    if isinstance(message, LoopResult):
        own, own_site = message.loop_id, message.pmp_ext.site_id
    elif isinstance(message, InstrumentState):
        own, own_site = message.device_id, message.site_id
    elif isinstance(message, InstrumentChange):
        own, own_site = message.device_id, None
    else:
        own, own_site = message.source_id, message.site_id
    if site and own_site and site != own_site:
        raise MessageError(f"the topic names site {site}, the message {own_site}"[:500])
    if named and named != own:
        raise MessageError(f"the topic names {named}, the message {own}"[:500])
    found = site or own_site or default
    if not found:
        raise MessageError("neither the topic nor the message names the site")
    return found


def as_lines(text: str) -> list[tuple[str, Any]]:
    """Messages in a file: one per line or one in all, bare or in a wrapper with the topic."""
    try:
        whole = _read(text)
        items = whole if isinstance(whole, list) else [whole]
    except ValueError:
        items = [_read(line) for line in text.splitlines() if line.strip()]
    return [_unwrapped(i) for i in items]


def _unwrapped(item: Any) -> tuple[str, Any]:
    if isinstance(item, dict):
        for name in ("payload", "value"):
            if "topic" in item and name in item:
                body = item[name]
                return str(item["topic"]), _read(body) if isinstance(body, str) else body
    return "", item
