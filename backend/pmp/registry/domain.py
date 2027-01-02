"""Registry domain rules (UC-03, FR-REG-01 to -04). No database or framework imports.

The asset hierarchy follows ISA-95 / IEC 62264: Enterprise > Site > Area > Unit >
Equipment. Depth is variable: a child must sit at a lower level than its parent, but
levels may be skipped (the wireframes go Site > Unit > Equipment).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from itertools import pairwise


class RegistryError(Exception):
    """A registry rule was broken. The message is written for the end user."""


class InUseError(RegistryError):
    """Something still uses the entry, so it cannot be removed; `uses` says what."""

    def __init__(self, message: str, uses: list[str]) -> None:
        super().__init__(message)
        self.uses = uses


class AssetLevel(IntEnum):
    ENTERPRISE = 1
    SITE = 2
    AREA = 3
    UNIT = 4
    EQUIPMENT = 5

    @property
    def label(self) -> str:
        return self.name.lower()

    @classmethod
    def parse(cls, value: str) -> AssetLevel:
        try:
            return cls[value.strip().upper()]
        except KeyError:
            allowed = ", ".join(level.label for level in cls)
            raise RegistryError(f"Unknown level {value!r}; use one of: {allowed}") from None


MAX_REASON = 200
MAX_DESCRIPTION = 2000
ROOT_LEVELS = frozenset({AssetLevel.ENTERPRISE, AssetLevel.SITE})


class Criticality(StrEnum):
    """Asset criticality class; drives alert priority from Phase 4 (UCS §6.6)."""

    A = "A"  # critical
    B = "B"  # important
    C = "C"  # other

    @classmethod
    def parse(cls, value: str) -> Criticality:
        try:
            return cls(value.strip().upper())
        except ValueError:
            raise RegistryError(f"Unknown criticality {value!r}; use A, B or C") from None


_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ROLE_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def check_code(code: str, what: str = "Code") -> str:
    """Asset and asset-type codes: letters, digits, '.', '_' and '-', up to 64 characters."""
    code = code.strip()
    if not _CODE.match(code):
        raise RegistryError(
            f"{what} {code!r} is invalid: use letters, digits, '.', '_' or '-' "
            "(up to 64 characters, starting with a letter or digit)"
        )
    return code


def check_role_code(code: str) -> str:
    """Role codes are snake_case, e.g. de_bearing_temp."""
    code = code.strip()
    if not _ROLE_CODE.match(code):
        raise RegistryError(
            f"Role code {code!r} is invalid: use lower-case letters, digits and '_', "
            "starting with a letter"
        )
    return code


def check_name(name: str, what: str = "Name") -> str:
    name = name.strip()
    if not name:
        raise RegistryError(f"{what} is required")
    if len(name) > 200:
        raise RegistryError(f"{what} is longer than 200 characters")
    return name


def check_description(text: str) -> str:
    """Each change keeps the text before and after it in the audit log, for years."""
    text = text.strip()
    if len(text) > MAX_DESCRIPTION:
        raise RegistryError(f"The description is longer than {MAX_DESCRIPTION} characters")
    return text


def check_parent_level(level: AssetLevel, parent_level: AssetLevel | None) -> None:
    """A child sits below its parent; a root must be an enterprise or a site."""
    if parent_level is None:
        if level not in ROOT_LEVELS:
            raise RegistryError(
                f"A {level.label} needs a parent; only an enterprise or a site can be at the top"
            )
        return
    if level <= parent_level:
        raise RegistryError(
            f"A {level.label} cannot sit under a {parent_level.label}; "
            "the child must be at a lower level (enterprise > site > area > unit > equipment)"
        )


def check_criticality(level: AssetLevel, criticality: Criticality | None) -> None:
    """Equipment must have a criticality class (FR-REG-01); higher levels may omit it."""
    if level is AssetLevel.EQUIPMENT and criticality is None:
        raise RegistryError("Equipment needs a criticality class (A, B or C)")


class Consequence(StrEnum):
    """How severe a failure would be in one respect (consequence classes as in NORSOK Z-008)."""

    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"

    @classmethod
    def parse(cls, value: str) -> Consequence:
        try:
            return cls(value.strip().capitalize())
        except ValueError:
            raise RegistryError(f"Unknown consequence {value!r}; use High, Medium or Low") from None


CONSEQUENCES = ("safety", "environment", "production", "repair_cost")


@dataclass(frozen=True)
class CriticalityBasis:
    """What a failure of the equipment would do: the reason for its class (ISO 17359 asks for
    a criticality assessment). None: not answered."""

    safety: Consequence | None = None
    environment: Consequence | None = None
    production: Consequence | None = None
    repair_cost: Consequence | None = None
    spare_installed: bool | None = None

    @property
    def consequences(self) -> dict[str, Consequence | None]:
        return {c: getattr(self, c) for c in CONSEQUENCES}


NO_BASIS = CriticalityBasis()


def proposed_criticality(basis: CriticalityBasis) -> Criticality | None:
    """The class the answers given so far lead to; None before the first consequence. A spare
    nobody has confirmed counts as none, so the class is never too low for want of an answer."""
    severe = {basis.safety, basis.environment}
    if not any(basis.consequences.values()):
        return None
    high, medium = Consequence.HIGH, Consequence.MEDIUM
    spare = bool(basis.spare_installed)
    if high in severe or (basis.production is high and not spare):
        return Criticality.A
    if (
        medium in severe
        or basis.repair_cost is high
        or basis.production is high
        or (basis.production is medium and not spare)
    ):
        return Criticality.B
    return Criticality.C


def check_criticality_reason(
    criticality: Criticality | None, basis: CriticalityBasis, reason: str | None
) -> str | None:
    """Whoever decides on another class than the proposed one says why, in one line. Returns
    the reason to keep: none while the class is the proposed one, so none outlives its cause."""
    proposed = proposed_criticality(basis)
    if proposed is None or criticality is None or criticality is proposed:
        return None
    text = " ".join((reason or "").split())
    if not text:
        raise RegistryError(
            f"The consequences lead to criticality {proposed}; give the reason for {criticality}"
        )
    if len(text) > MAX_REASON:
        raise RegistryError(f"The reason for the criticality has at most {MAX_REASON} characters")
    return text


@dataclass(frozen=True)
class VibrationZones:
    """The boundaries between the evaluation zones A to D of a vibration reading, in the tag's
    unit (ISO 20816: the magnitude is judged beside the change). Each may be missing."""

    ab: float | None = None
    bc: float | None = None
    cd: float | None = None

    def __bool__(self) -> bool:
        return (self.ab, self.bc, self.cd) != (None, None, None)

    def zone(self, value: float) -> str | None:
        """The zone of a value: "C", or "A/B" where the boundary between them is not given.
        None without any boundary."""
        if not self:
            return None
        limits = (self.ab, self.bc, self.cd)
        known = [i for i, limit in enumerate(limits) if limit is not None]
        below = [i for i in known if value >= (limits[i] or 0.0)]
        first = below[-1] + 1 if below else 0
        above = [i for i in known if i >= first]
        last = above[0] if above else 3
        return "/".join("ABCD"[first : last + 1])


NO_ZONES = VibrationZones()


@dataclass(frozen=True)
class TagSpec:
    """The editable fields of a tag (FR-REG-02)."""

    source: str
    source_name: str
    asset_code: str
    unit: str
    range_lo: float
    range_hi: float
    interval_s: int
    description: str = ""
    alarm_lo: float | None = None  # DCS alarm limits in the tag's unit (PHI-001 §5.3)
    alarm_hi: float | None = None
    trip_lo: float | None = None  # where the plant stops the equipment, beyond the alarm
    trip_hi: float | None = None
    zone_ab: float | None = None  # vibration zone boundaries (see VibrationZones)
    zone_bc: float | None = None
    zone_cd: float | None = None

    def validated(self) -> TagSpec:
        source = self.source.strip()
        source_name = self.source_name.strip()
        unit = self.unit.strip()
        if not source:
            raise RegistryError("Tag source is required")
        if not source_name:
            raise RegistryError("Tag source name is required")
        if len(source) > 100 or len(source_name) > 200:
            raise RegistryError("Tag source (100) or source name (200) is too long")
        if not unit:
            raise RegistryError("Tag unit is required")
        for name, value in (("range low", self.range_lo), ("range high", self.range_hi)):
            if not math.isfinite(value):
                raise RegistryError(f"Tag {name} must be a finite number")
        if self.range_lo >= self.range_hi:
            raise RegistryError(
                f"Tag range low ({self.range_lo:g}) must be below range high ({self.range_hi:g})"
            )
        if self.interval_s <= 0:
            raise RegistryError("Tag sampling interval must be a positive number of seconds")
        in_order = [
            ("trip low", self.trip_lo),
            ("alarm low", self.alarm_lo),
            ("alarm high", self.alarm_hi),
            ("trip high", self.trip_hi),
        ]
        zones = [
            ("zone limit A/B", self.zone_ab),
            ("zone limit B/C", self.zone_bc),
            ("zone limit C/D", self.zone_cd),
        ]
        limits = [(name, value) for name, value in in_order if value is not None]
        boundaries = [(name, value) for name, value in zones if value is not None]
        for name, limit in (*limits, *boundaries):
            if not math.isfinite(limit):
                raise RegistryError(f"Tag {name} must be a finite number")
            if not self.range_lo <= limit <= self.range_hi:
                raise RegistryError(
                    f"Tag {name} ({limit:g}) is outside the instrument range "
                    f"{self.range_lo:g} to {self.range_hi:g}"
                )
        if boundaries and boundaries[0][1] <= 0:
            raise RegistryError(f"Tag {boundaries[0][0]} must be above zero")
        for (name, limit), (next_name, next_limit) in (*pairwise(limits), *pairwise(boundaries)):
            if limit >= next_limit:
                raise RegistryError(
                    f"Tag {name} ({limit:g}) must be below {next_name} ({next_limit:g})"
                )
        return TagSpec(
            source=source,
            source_name=source_name,
            asset_code=self.asset_code.strip(),
            unit=unit,
            range_lo=self.range_lo,
            range_hi=self.range_hi,
            interval_s=self.interval_s,
            description=check_description(self.description),
            alarm_lo=self.alarm_lo,
            alarm_hi=self.alarm_hi,
            trip_lo=self.trip_lo,
            trip_hi=self.trip_hi,
            zone_ab=self.zone_ab,
            zone_bc=self.zone_bc,
            zone_cd=self.zone_cd,
        )


def is_descendant_path(candidate: str, ancestor: str) -> bool:
    """True if ltree path `candidate` equals `ancestor` or lies beneath it."""
    return candidate == ancestor or candidate.startswith(ancestor + ".")
