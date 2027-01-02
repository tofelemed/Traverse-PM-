"""Import profiles: how to read the history files of one data source (UC-02).

Exports from different systems differ: column names, the time format and time zone, the
field separator and decimal mark, the names tags carry and the units values are in. A
profile records these once, per data source, and every upload from that source uses it:

- columns, layout, separator and decimal mark, read as with a plain upload;
- the time format (strftime, or ISO 8601 when empty) and the time zone of times written
  without an offset;
- aliases: the file's name for a tag mapped to the tag's registry name;
- units: per registry tag, the unit the file uses (converted to the tag's registry unit),
  or a custom scale and offset.

A profile is checked against the registry when it is saved, and again when an upload uses
it, so a tag removed since is reported rather than loaded wrongly.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import DateTime, Identity, Integer, String, Text, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from pmp.core import Actor, Base, Permission, audit_change, authorize
from pmp.ingestion.units import UnitError, check_scale, conversion
from pmp.registry import get_tags, resolve_tag_ids

NAME = re.compile(r"[A-Za-z0-9 _.()-]{1,64}")
DELIMITERS = (",", ";", "\t", "|")
DECIMALS = (".", ",")
LAYOUTS = ("long", "wide")
MAX_NAME, MAX_DESCRIPTION = 200, 2000


class ProfileError(ValueError):
    """The profile cannot be saved or used; `problems` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class ImportProfileRow(Base):
    __tablename__ = "import_profile"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(100))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB)
    aliases: Mapped[dict[str, str]] = mapped_column(JSONB)
    units: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[int | None] = mapped_column(Integer)


@dataclass(frozen=True)
class ProfileSettings:
    """How the file is read. Column names as in a plain upload."""

    layout: str | None = None  # None: detect from the columns
    ts_column: str = "ts"
    tag_column: str = "tag"
    value_column: str = "value"
    quality_column: str = "quality"
    delimiter: str = ","
    decimal: str = "."
    ts_format: str | None = None  # strftime; None: ISO 8601
    timezone: str | None = None  # IANA zone of times without an offset; None: offset required

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ProfileSettings:
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        return cls(**known)


@dataclass(frozen=True)
class UnitRule:
    """The file's unit for one registry tag, or a custom scale and offset."""

    from_unit: str | None = None
    scale: float | None = None
    offset: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        if self.from_unit is not None:
            return {"from_unit": self.from_unit}
        return {"scale": self.scale, "offset": self.offset}


@dataclass(frozen=True)
class ProfileView:
    id: int
    name: str
    description: str
    source: str
    settings: ProfileSettings
    aliases: dict[str, str]  # name in the file -> registry name
    units: dict[str, UnitRule]  # registry name -> rule
    updated_at: datetime
    updated_by: int | None


@dataclass(frozen=True)
class ResolvedProfile:
    """What an upload needs from a profile: aliases and conversions ready to apply."""

    aliases: dict[str, str]
    conversions: dict[str, tuple[float, float]]  # registry name -> (scale, offset)
    problems: list[str] = field(default_factory=list)


def _rule(raw: Any) -> UnitRule:
    if not isinstance(raw, Mapping):
        raise UnitError("A unit rule is {from_unit} or {scale, offset}")
    if raw.get("from_unit"):
        return UnitRule(from_unit=str(raw["from_unit"]).strip())
    try:
        scale = float(raw["scale"])
        offset = float(raw.get("offset", 0.0))
    except (KeyError, TypeError, ValueError):
        raise UnitError("A custom conversion needs a numeric scale and offset") from None
    check_scale(scale, offset)
    return UnitRule(scale=scale, offset=offset)


def _view(row: ImportProfileRow) -> ProfileView:
    return ProfileView(
        row.id,
        row.name,
        row.description,
        row.source,
        ProfileSettings.from_dict(row.settings),
        dict(row.aliases),
        {name: _rule(rule) for name, rule in row.units.items()},
        row.updated_at,
        row.updated_by,
    )


def _check_settings(s: ProfileSettings, problems: list[str]) -> None:
    if s.layout is not None and s.layout not in LAYOUTS:
        problems.append("Layout is long, wide or empty (detect from the columns)")
    for label, column in (
        ("time", s.ts_column),
        ("tag", s.tag_column),
        ("value", s.value_column),
    ):  # the quality column may be empty: every sample is then good
        if not column.strip():
            problems.append(f"Name the {label} column")
    texts = (s.ts_column, s.tag_column, s.value_column, s.quality_column, s.ts_format or "")
    if any(len(text) > MAX_NAME for text in texts):
        problems.append(f"A column name or a time format has at most {MAX_NAME} characters")
    if s.delimiter not in DELIMITERS:
        problems.append("The separator is a comma, a semicolon, a tab or a bar")
    if s.decimal not in DECIMALS:
        problems.append("The decimal mark is a point or a comma")
    if s.decimal == s.delimiter:
        problems.append("The decimal mark and the separator must differ")
    if s.ts_format is not None:
        try:
            moment = datetime(2026, 1, 31, 13, 45, 30, tzinfo=UTC)
            written = moment.strftime(s.ts_format)
            datetime.strptime(written, s.ts_format)
        except ValueError:
            problems.append(f"Time format {s.ts_format!r} is not a valid strftime format")
        else:
            if "%" not in s.ts_format:
                problems.append("A time format uses strftime codes such as %d/%m/%Y %H:%M")
    if s.timezone is not None:
        try:
            ZoneInfo(s.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            problems.append(f"Unknown time zone {s.timezone!r}; use a name such as Asia/Dubai")


def resolve_profile(session: Session, source: str, view: ProfileView) -> ResolvedProfile:
    """Check the aliases and unit rules against the source's registered tags; return the
    conversions as (scale, offset) per registry name, and every problem found."""
    problems: list[str] = []
    targets = set(view.aliases.values()) | set(view.units)
    ids = resolve_tag_ids(session, source, targets)
    for alias, target in sorted(view.aliases.items()):
        if target not in ids:
            problems.append(f"Alias {alias!r}: {target} is not a registered tag of {source}")
    units = {t.source_name: t.unit for t in get_tags(session, ids.values())}
    conversions: dict[str, tuple[float, float]] = {}
    for name, rule in sorted(view.units.items()):
        if name not in ids:
            problems.append(f"Units: {name} is not a registered tag of {source}")
            continue
        if rule.from_unit is None:
            conversions[name] = (float(rule.scale or 1.0), rule.offset)
            continue
        try:
            conversions[name] = conversion(rule.from_unit, units[name])
        except UnitError as error:
            problems.append(f"Units for {name}: {error}")
    return ResolvedProfile(dict(view.aliases), conversions, problems)


def list_profiles(session: Session) -> list[ProfileView]:
    rows = session.scalars(select(ImportProfileRow).order_by(ImportProfileRow.name))
    return [_view(r) for r in rows]


def get_profile(session: Session, profile_id: int) -> ProfileView:
    row = session.get(ImportProfileRow, profile_id)
    if row is None:
        raise ProfileError([f"Import profile {profile_id} does not exist"])
    return _view(row)


def save_profile(
    session: Session,
    actor: Actor,
    *,
    name: str,
    source: str,
    settings: Mapping[str, Any],
    aliases: Mapping[str, str],
    units: Mapping[str, Any],
    description: str = "",
    profile_id: int | None = None,
    now: datetime,
) -> ProfileView:
    """Create a profile, or change the one with `profile_id` (audited). Every problem is
    reported at once."""
    authorize(actor, Permission.REGISTRY, None, what="import profiles")
    problems: list[str] = []
    name = name.strip()
    source = source.strip()
    if not NAME.fullmatch(name):
        problems.append("A profile name has 1 to 64 letters, digits, spaces or . _ - ( )")
    if not source:
        problems.append("Choose the data source the files come from")
    try:
        parsed = ProfileSettings.from_dict(settings)
    except TypeError:
        problems.append("The read settings are malformed")
        parsed = ProfileSettings()
    _check_settings(parsed, problems)
    if len(description) > MAX_DESCRIPTION:
        problems.append(f"The description has at most {MAX_DESCRIPTION} characters")
    clean_aliases: dict[str, str] = {}
    for alias, target in aliases.items():
        a, t = str(alias).strip(), str(target).strip()
        if not a or not t:
            problems.append("Each alias has a name in the file and a registry tag")
        elif len(a) > MAX_NAME:
            problems.append(f"An alias has at most {MAX_NAME} characters")
        elif a in clean_aliases:
            problems.append(f"Alias {a!r} is listed twice")
        else:
            clean_aliases[a] = t
    rules: dict[str, UnitRule] = {}
    for tag, raw in units.items():
        try:
            rules[str(tag).strip()] = _rule(raw)
        except UnitError as error:
            problems.append(f"Units for {tag}: {error}")
    existing = session.scalars(
        select(ImportProfileRow).where(ImportProfileRow.name == name)
    ).one_or_none()
    if existing is not None and existing.id != profile_id:
        problems.append(f"A profile named {name!r} already exists")
    row = None
    if profile_id is not None:
        row = session.get(ImportProfileRow, profile_id)
        if row is None:
            raise ProfileError([f"Import profile {profile_id} does not exist"])
    if not problems and source:
        candidate = ProfileView(
            0, name, description, source, parsed, clean_aliases, rules, now, actor.user_id
        )
        problems += resolve_profile(session, source, candidate).problems
    if problems:
        raise ProfileError(problems)
    before = None
    if row is None:
        row = ImportProfileRow(name=name)
        session.add(row)
    else:
        before = {"name": row.name, "source": row.source, "settings": row.settings}
    row.name = name
    row.description = description.strip()
    row.source = source
    row.settings = {k: getattr(parsed, k) for k in ProfileSettings.__dataclass_fields__}
    row.aliases = clean_aliases
    row.units = {k: v.as_dict() for k, v in rules.items()}
    row.updated_at = now
    row.updated_by = actor.user_id
    session.flush()
    audit_change(
        session,
        actor,
        entity="import_profile",
        entity_id=row.id,
        action="create" if before is None else "update",
        before=before,
        after={
            "name": name,
            "source": source,
            "settings": row.settings,
            "aliases": row.aliases,
            "units": row.units,
        },
    )
    return _view(row)


def delete_profile(session: Session, actor: Actor, profile_id: int) -> None:
    authorize(actor, Permission.REGISTRY, None, what="import profiles")
    row = session.get(ImportProfileRow, profile_id)
    if row is None:
        raise ProfileError([f"Import profile {profile_id} does not exist"])
    before = {"name": row.name, "source": row.source}
    session.delete(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="import_profile",
        entity_id=profile_id,
        action="delete",
        before=before,
    )
