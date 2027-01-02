"""Failure-mode signature matching (UCS §6.7.2, FR-DIA-02, -03): pure functions.

A failure mode has symptoms (role, expected direction d in up / down / any, weight w > 0).
For each symptom whose sensor is usable:

    g(z, d) = min(1, max(0, d·z / z_ref))   for d = up (+1) or down (-1)
    g(z, any) = min(1, |z| / z_ref)
    Match = 100 x Σ w·g / Σ w   over the symptoms with usable sensors

z_ref is the sensor's warning limit (default 3). Symptoms without a usable sensor are
"not evaluated" and left out of both sums; below half of the mode's total weight the
score is "insufficient evidence". It is not a probability.

The score stops at the warning limit, so late in a fault every mode that shares a symptom
with it reaches 100. Ranking therefore also asks what a mode leaves unexplained:

    Explained = Σ |z| / z_ref over the mode's agreeing symptoms / the same over all sensors

and orders by score x explained. Deviations below half a warning limit are not counted.

A symptom may say what its absence means (`Need`). A *key* symptom carries the mode: without
any of them the mode is not judged, because the rest would fit other modes as well. An *extra*
one counts only where it is measured, so a plant without that sensor is judged as if the mode
did not name it: a 2x amplitude sharpens misalignment, and its absence does not weaken it.

A mode is *supported* when at least one of its symptoms is past 3 sigma in the expected
direction; only a supported mode is named as a likely cause (`likely_cause`). Otherwise the
order would still name one when nothing matches. A supported mode with insufficient evidence
comes behind those with enough, as long as one of them has a score x explained of 50 or more.
When none has, it is ranked with them and named as unconfirmed: leaving it out would name a
weaker one.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

DEFAULT_Z_REF = 3.0
NAMED_FROM = 3.0  # |z| in sigma from which one symptom supports naming its mode
COUNTS_FROM = 0.5  # |z| / z_ref from which a sensor's deviation needs explaining
MATCH_AT, MAX_TASKS, MAX_SYMPTOMS = 0.5, 20, 30
MAX_PARTS, MAX_HOURS = 200, 1000
MAX_NAME, MAX_TEXT = 200, 2000
_CODE = re.compile(r"[a-z0-9][a-z0-9_]{0,63}")


class LibraryError(ValueError):
    """A failure mode cannot be saved or used; the message is shown to the engineer."""


class ModeExistsError(LibraryError):
    """The equipment type has another failure mode of that name or code."""


class Direction(StrEnum):
    UP = "up"
    DOWN = "down"
    ANY = "any"


class SymptomResult(StrEnum):
    MATCH = "match"  # g at least 0.5: the sensor moved as the mode expects
    PARTIAL = "partial"  # 0 < g < 0.5
    NO_MATCH = "no match"  # g = 0: no deviation, or the opposite direction
    NOT_EVALUATED = "not evaluated"  # no usable sensor for the role


class Need(StrEnum):
    """What it means for the mode when the symptom is not measured."""

    USUAL = "usual"  # the mode is less certain
    KEY = "key"  # without any key symptom the mode is not judged
    EXTRA = "extra"  # nothing: it counts only where it is measured


@dataclass(frozen=True)
class Symptom:
    role: str
    direction: Direction
    weight: float
    need: Need = Need.USUAL


class Doer(StrEnum):
    OPERATOR = "Operator"
    MAINTENANCE = "Maintenance"
    ENGINEERING = "Engineering"


class MachineState(StrEnum):
    """What the equipment must be doing while the work is done."""

    RUNNING = "Running"
    STOPPED = "Stopped"
    EITHER = "Either"


@dataclass(frozen=True)
class WorkDetails:
    """What a planner needs to place a task or an action; each part may be unknown."""

    by: Doer | None = None
    needs: MachineState | None = None
    parts: str = ""
    hours: float | None = None

    def filled(self) -> dict[str, Any]:
        """Only what is known, as it is kept and written to files."""
        values = {
            "by": self.by.value if self.by else None,
            "needs": self.needs.value if self.needs else None,
            "parts": self.parts or None,
            "hours": self.hours,
        }
        return {k: v for k, v in values.items() if v is not None}


NO_DETAILS = WorkDetails()


@dataclass(frozen=True)
class Task:
    """A recommended task of a failure mode (FR-ADV-01)."""

    description: str
    details: WorkDetails = NO_DETAILS


def _one_of[E: StrEnum](options: type[E], value: object, what: str) -> E | None:
    if value is None or value == "":
        return None
    try:
        return options(str(value))
    except ValueError:
        raise LibraryError(f"{what} is {', '.join(options)} or empty, not {value!r}") from None


def details_from(raw: Mapping[str, Any]) -> WorkDetails:
    """The details in a file, a request or a kept action; other keys are not looked at."""
    parts, hours = raw.get("parts"), raw.get("hours")
    parts = "" if parts is None else str(parts).strip()
    if len(parts) > MAX_PARTS:
        raise LibraryError(f"The parts have at most {MAX_PARTS} characters")
    if hours is not None:
        if isinstance(hours, bool) or not isinstance(hours, int | float):
            raise LibraryError(f"The hours are a number or empty, not {hours!r}")
        if not 0 < hours <= MAX_HOURS:
            raise LibraryError(f"The hours are above 0 and at most {MAX_HOURS}")
    return WorkDetails(
        _one_of(Doer, raw.get("by"), "Who does the work"),
        _one_of(MachineState, raw.get("needs"), "What the equipment must be"),
        parts,
        hours,
    )


def task_from(raw: object) -> Task:
    """A task as it is kept or written in a file: an object, or the text alone, as older
    versions of a mode and older files have it."""
    if isinstance(raw, str):
        return Task(raw.strip())
    if not isinstance(raw, Mapping) or not isinstance(raw.get("description"), str):
        raise LibraryError("A task is a text, or an object with a description")
    return Task(raw["description"].strip(), details_from(raw))


def task_to_dict(task: Task) -> dict[str, Any]:
    return {"description": task.description.strip(), **task.details.filled()}


@dataclass(frozen=True)
class ModeSpec:
    """One version of a failure mode, as an engineer defines it (UC-16)."""

    code: str
    name: str
    symptoms: tuple[Symptom, ...]
    tasks: tuple[Task, ...] = ()
    iso_code: str | None = None  # ISO 14224 failure mode, where one applies
    description: str = ""


def check_mode(spec: ModeSpec, roles: Sequence[str]) -> None:
    """Every problem at once (as the model definition checks do)."""
    problems: list[str] = []
    if not _CODE.fullmatch(spec.code):
        problems.append(
            "The code is lower-case letters, digits and underscores (at most 64), "
            "e.g. thrust_bearing_wear"
        )
    if not spec.name.strip():
        problems.append("The name is required")
    texts = [("name", spec.name, MAX_NAME), ("description", spec.description, MAX_TEXT)]
    texts += [(f"task {i}", t.description, MAX_TEXT) for i, t in enumerate(spec.tasks, start=1)]
    problems += [
        f"The {what} has at most {most} characters"
        for what, text, most in texts
        if len(text.strip()) > most
    ]
    if not spec.symptoms:
        problems.append("Give at least one symptom")
    elif all(s.need is Need.EXTRA for s in spec.symptoms):
        problems.append("Give at least one symptom that is not extra")
    if len(spec.symptoms) > MAX_SYMPTOMS:
        problems.append(f"At most {MAX_SYMPTOMS} symptoms")
    seen: set[str] = set()
    for i, s in enumerate(spec.symptoms, start=1):
        if s.role not in roles:
            problems.append(f"Symptom {i}: the asset type has no role {s.role!r}")
        if s.role in seen:
            problems.append(f"Symptom {i}: role {s.role!r} is used twice")
        seen.add(s.role)
        if not s.weight > 0:
            problems.append(f"Symptom {i}: the weight must be above 0")
    if len(spec.tasks) > MAX_TASKS:
        problems.append(f"At most {MAX_TASKS} tasks")
    if any(not t.description.strip() for t in spec.tasks):
        problems.append("A task cannot be empty")
    if spec.iso_code is not None and len(spec.iso_code) > 32:
        problems.append("The ISO 14224 code has at most 32 characters")
    if problems:
        raise LibraryError("; ".join(problems))


def agreement(z: float, direction: Direction, z_ref: float = DEFAULT_Z_REF) -> float:
    """g(z, d) of UCS §6.7.2."""
    if direction is Direction.ANY:
        return min(1.0, abs(z) / z_ref)
    sign = 1.0 if direction is Direction.UP else -1.0
    return min(1.0, max(0.0, sign * z / z_ref))


@dataclass(frozen=True)
class Reading:
    """What a role's sensor shows at a cycle: z, whether it was usable, its z_ref."""

    z: float | None
    usable: bool
    z_ref: float = DEFAULT_Z_REF
    tag_id: int | None = None
    source_name: str | None = None


@dataclass(frozen=True)
class SymptomMatch:
    symptom: Symptom
    reading: Reading | None
    g: float | None
    result: SymptomResult


@dataclass(frozen=True)
class ModeMatch:
    spec: ModeSpec
    score: float | None  # 0 to 100; None when nothing could be evaluated
    insufficient: bool  # less than half the total weight evaluated
    evaluated_weight: float
    total_weight: float
    symptoms: tuple[SymptomMatch, ...]  # without the extra ones that are not measured
    explained: float = 1.0  # share of the equipment's deviation the mode accounts for

    @property
    def supported(self) -> bool:
        """At least one symptom deviates clearly, in the direction the mode expects."""
        return any(
            m.g and m.reading is not None and abs(m.reading.z or 0.0) >= NAMED_FROM
            for m in self.symptoms
        )

    @property
    def not_measured(self) -> tuple[str, ...]:
        """The roles of the symptoms that could not be evaluated."""
        return tuple(m.symptom.role for m in self.symptoms if m.g is None)


def _explained(results: Sequence[SymptomMatch], readings: Mapping[str, Reading]) -> float:
    deviating = {
        role: size
        for role, r in readings.items()
        if r.usable and r.z is not None and (size := abs(r.z) / r.z_ref) >= COUNTS_FROM
    }
    if not deviating:
        return 1.0
    agreeing = (m.symptom.role for m in results if m.g)
    return sum(deviating.get(role, 0.0) for role in agreeing) / sum(deviating.values())


def _judged(spec: ModeSpec, measured: Collection[str]) -> bool:
    """Whether a key symptom is measured, if the mode has any."""
    keys = [s.role for s in spec.symptoms if s.need is Need.KEY]
    return not keys or any(role in measured for role in keys)


def _counted(spec: ModeSpec, measured: Collection[str]) -> list[Symptom]:
    """The mode's symptoms without the extra ones that are not measured."""
    return [s for s in spec.symptoms if s.need is not Need.EXTRA or s.role in measured]


def match_mode(spec: ModeSpec, readings: Mapping[str, Reading]) -> ModeMatch:
    """Match(f) of UCS §6.7.2 over the role readings of one cycle."""
    measured = {role for role, r in readings.items() if r.usable and r.z is not None}
    judged = _judged(spec, measured)
    symptoms = _counted(spec, measured)
    results = []
    weighted = evaluated = 0.0
    for s in symptoms:
        reading = readings.get(s.role)
        if not judged or reading is None or not reading.usable or reading.z is None:
            results.append(SymptomMatch(s, reading, None, SymptomResult.NOT_EVALUATED))
            continue
        g = agreement(reading.z, s.direction, reading.z_ref)
        weighted += s.weight * g
        evaluated += s.weight
        result = (
            SymptomResult.MATCH
            if g >= MATCH_AT
            else SymptomResult.PARTIAL
            if g > 0
            else SymptomResult.NO_MATCH
        )
        results.append(SymptomMatch(s, reading, g, result))
    total = sum(s.weight for s in symptoms)
    score = 100.0 * weighted / evaluated if evaluated > 0 else None
    return ModeMatch(
        spec,
        score,
        evaluated < total / 2,
        evaluated,
        total,
        tuple(results),
        _explained(results, readings),
    )


def _fit(match: ModeMatch) -> float:
    return round((match.score or 0.0) * match.explained, 6)


def rank(matches: Sequence[ModeMatch]) -> list[ModeMatch]:
    """Supported modes first, then the others that could be evaluated, then insufficient
    evidence; within each the highest score x explained. Of the supported ones, those with
    insufficient evidence follow once another matches well: a few symptoms match easily. On an
    equal result the mode with more matched evidence (Σ w·g) comes first: all of a mode with
    four symptoms matching says more than all of a mode with two."""
    known = any(m.supported and not m.insufficient and _fit(m) >= 100 * MATCH_AT for m in matches)

    def place(m: ModeMatch) -> int:
        if m.supported:
            return 1 if m.insufficient and known else 0
        return 3 if m.insufficient or m.score is None else 2

    return sorted(
        matches,
        key=lambda m: (
            place(m),
            -_fit(m),
            -(m.score or 0.0) * m.evaluated_weight,
            m.spec.name,
        ),
    )


@dataclass(frozen=True)
class LikelyCause:
    """The one failure mode a page may name, by the same rule everywhere."""

    match: ModeMatch
    explains_largest: bool  # whether the largest deviation is one of its agreeing symptoms
    equal: tuple[ModeMatch, ...] = ()  # other modes the same readings support just as well

    @property
    def confirmed(self) -> bool:
        """False: too few of its symptoms are measured to tell it from other causes."""
        return not self.match.insufficient


def largest_deviation(readings: Mapping[str, Reading]) -> tuple[str, Reading] | None:
    """The usable sensor furthest from its expected value, if any is past 3 sigma."""
    usable = [(role, r) for role, r in readings.items() if r.usable and r.z is not None]
    if not usable:
        return None
    role, reading = max(usable, key=lambda item: abs(item[1].z or 0.0))
    return (role, reading) if abs(reading.z or 0.0) >= NAMED_FROM else None


def likely_cause(
    ranked: Sequence[ModeMatch], largest: tuple[str, Reading] | None
) -> LikelyCause | None:
    """The first ranked mode if a clear symptom supports it; None: no clear match."""
    if not ranked or not ranked[0].supported:
        return None
    first = ranked[0]
    agreeing = {m.symptom.role for m in first.symptoms if m.g}
    equal = tuple(
        m
        for m in ranked[1:]
        if m.supported and m.insufficient == first.insufficient and _fit(m) == _fit(first)
    )
    return LikelyCause(first, largest is None or largest[0] in agreeing, equal)


class Detection(StrEnum):
    """What a model's sensors allow for one failure mode (ISO 13379-1 rates the same)."""

    CONFIRMED = "confirmed"  # half the symptoms' weight or more is measured
    POSSIBLE = "possible"  # less than half: named as unconfirmed at most
    NONE = "none"  # no symptom, or no key symptom, is measured: the model cannot see this mode


@dataclass(frozen=True)
class ModeCoverage:
    spec: ModeSpec
    detection: Detection
    measured: float  # 0 to 1: share of the symptoms' weight with a sensor in the model
    not_measured: tuple[str, ...]  # roles: the key ones first, then the heaviest
    extras: tuple[str, ...]  # extra symptoms without a sensor: they would sharpen the mode
    same_as: tuple[str, ...]  # names of modes with the same measured symptoms


def coverage(specs: Sequence[ModeSpec], roles: Collection[str]) -> list[ModeCoverage]:
    """Which failure modes a model with sensors in these roles can detect, by the rule that
    `match_mode` applies to every cycle; best covered first."""
    seen = {
        s.code: frozenset(
            (y.role, y.direction) for y in s.symptoms if y.role in roles and _judged(s, roles)
        )
        for s in specs
    }
    result = []
    for spec in specs:
        total = sum(s.weight for s in _counted(spec, roles))
        measured = sum(s.weight for s in spec.symptoms if s.role in roles)
        missing = sorted(
            (s for s in spec.symptoms if s.role not in roles),
            key=lambda s: (s.need is not Need.KEY, -s.weight, s.role),
        )
        result.append(
            ModeCoverage(
                spec,
                Detection.NONE
                if not seen[spec.code]
                else Detection.POSSIBLE
                if measured < total / 2
                else Detection.CONFIRMED,
                measured / total,
                tuple(s.role for s in missing if s.need is not Need.EXTRA),
                tuple(s.role for s in missing if s.need is Need.EXTRA),
                tuple(
                    other.name
                    for other in specs
                    if other.code != spec.code
                    and seen[spec.code]
                    and seen[other.code] == seen[spec.code]
                ),
            )
        )
    return sorted(
        result, key=lambda c: (list(Detection).index(c.detection), -c.measured, c.spec.name)
    )
