"""The failure-mode library and diagnostics (UC-09 step 4, UC-16, FR-DIA-02, -03, FR-ADV-01).

The library holds failure modes per asset type. Each save of a changed mode is a new
version, audited; diagnostics use the current version from the next evaluation. A mode
is retired rather than deleted, so its history stays.

Diagnostics match every current mode of the model's asset type against the model's
latest scored cycle (or a chosen time), resolving each symptom's role to the asset's tag
with that role, and give each mode's match trend from the stored outputs.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.alerting import RuleKind, list_alert_rules
from pmp.core import Actor, Permission, audit_change, authorize
from pmp.diagnostics.domain import (
    DEFAULT_Z_REF,
    MAX_TEXT,
    Direction,
    LibraryError,
    LikelyCause,
    ModeCoverage,
    ModeExistsError,
    ModeMatch,
    ModeSpec,
    Need,
    Reading,
    Symptom,
    check_mode,
    coverage,
    largest_deviation,
    likely_cause,
    match_mode,
    rank,
    task_from,
    task_to_dict,
)
from pmp.diagnostics.models import FailureMode, FailureModeVersion
from pmp.modelling import ModelError, VersionStatus, get_model_by_id
from pmp.registry import (
    ANGLE,
    AssetTypeView,
    RegistryError,
    find_asset,
    get_asset_type,
    list_asset_types,
    list_tags,
    require_iso_failure_mode,
)
from pmp.scoring import cycle_outputs, latest_cycle, z_history

MAX_LEAD_DAYS = 365
TREND_HOURS = 168  # the sparkline: 7 days, hourly


@dataclass(frozen=True)
class ModeView:
    id: int
    asset_type: str
    version: int
    spec: ModeSpec
    comment: str
    updated_at: datetime
    updated_by: int | None
    retired_at: datetime | None
    lead_days: int | None = None  # this plant's days for parts and crew


def _spec(code: str, row: FailureModeVersion) -> ModeSpec:
    return ModeSpec(
        code=code,
        name=row.name,
        symptoms=tuple(
            Symptom(
                s["role"],
                Direction(s["direction"]),
                float(s["weight"]),
                Need(s.get("need", Need.USUAL)),
            )
            for s in row.symptoms
        ),
        tasks=tuple(task_from(t) for t in row.tasks),
        iso_code=row.iso_code,
        description=row.description,
    )


def _symptom_to_dict(s: Symptom) -> dict[str, Any]:
    """Without the usual need: modes saved before there was a choice stay the same content."""
    data: dict[str, Any] = {"role": s.role, "direction": s.direction.value, "weight": s.weight}
    return data if s.need is Need.USUAL else {**data, "need": s.need.value}


def _content(spec: ModeSpec) -> dict[str, Any]:
    return {
        "name": spec.name.strip(),
        "iso_code": (spec.iso_code or "").strip() or None,
        "description": spec.description.strip(),
        "symptoms": [_symptom_to_dict(s) for s in spec.symptoms],
        "tasks": [task_to_dict(t) for t in spec.tasks],
    }


def _views(session: Session, modes: Sequence[FailureMode]) -> list[ModeView]:
    if not modes:
        return []
    types = {t.id: t.code for t in list_asset_types(session)}
    rows = {
        (r.failure_mode_id, r.version): r
        for r in session.scalars(
            select(FailureModeVersion).where(
                FailureModeVersion.failure_mode_id.in_([m.id for m in modes])
            )
        ).all()
    }
    views = []
    for m in modes:
        row = rows[(m.id, m.current_version)]
        views.append(
            ModeView(
                m.id,
                types.get(m.asset_type_id, "?"),
                m.current_version,
                _spec(m.code, row),
                row.comment,
                row.created_at,
                row.created_by,
                m.retired_at,
                m.lead_days,
            )
        )
    return views


def list_modes(
    session: Session, asset_type: str | None = None, *, include_retired: bool = False
) -> list[ModeView]:
    query = select(FailureMode)
    if asset_type is not None:
        try:
            query = query.where(FailureMode.asset_type_id == get_asset_type(session, asset_type).id)
        except RegistryError:
            raise LibraryError(f"Asset type {asset_type!r} does not exist") from None
    if not include_retired:
        query = query.where(FailureMode.retired_at.is_(None))
    views = _views(session, session.scalars(query).all())
    return sorted(views, key=lambda v: (v.asset_type, v.spec.name))


def mode_history(session: Session, mode_id: int) -> list[ModeView]:
    """Every version of a mode, newest first (SCR-12 version history)."""
    mode = session.get(FailureMode, mode_id)
    if mode is None:
        raise LibraryError(f"Failure mode {mode_id} does not exist")
    types = {t.id: t.code for t in list_asset_types(session)}
    rows = session.scalars(
        select(FailureModeVersion)
        .where(FailureModeVersion.failure_mode_id == mode_id)
        .order_by(FailureModeVersion.version.desc())
    ).all()
    return [
        ModeView(
            mode.id,
            types.get(mode.asset_type_id, "?"),
            r.version,
            _spec(mode.code, r),
            r.comment,
            r.created_at,
            r.created_by,
            mode.retired_at,
            mode.lead_days,
        )
        for r in rows
    ]


def _refuse_taken(
    session: Session, asset_type: AssetTypeView, spec: ModeSpec, own: FailureMode | None
) -> None:
    """A second mode of one name could not be told from the first in a diagnosis, and one of
    the same code would replace it. Retired ones count: they can come back."""
    for other in list_modes(session, asset_type.code, include_retired=True):
        named = other.spec.name.casefold() == spec.name.strip().casefold()
        if (own is not None and other.id == own.id) or not (named or other.spec.code == spec.code):
            continue
        what = f"a failure mode named {other.spec.name}"
        if not named:
            what = f"a failure mode of the code {spec.code}, {other.spec.name}"
        retired = " (retired)" if other.retired_at is not None else ""
        raise ModeExistsError(f"{asset_type.name} already has {what}{retired}")


def save_mode(
    session: Session,
    actor: Actor,
    asset_type: str,
    spec: ModeSpec,
    comment: str = "",
    *,
    create: bool = False,
) -> ModeView:
    """Create a failure mode, or save a new version of it when its content changed.

    `create`: a new one only, refused when the type has one of that name or code."""
    authorize(actor, Permission.FAILURE_MODES, None, what="the failure-mode library")
    try:
        type_view = get_asset_type(session, asset_type)
    except RegistryError:
        raise LibraryError(f"Asset type {asset_type!r} does not exist") from None
    problems: list[str] = []  # every problem at once, the ISO code's too
    try:
        spec = replace(spec, iso_code=require_iso_failure_mode(spec.iso_code))
    except RegistryError as error:
        problems.append(str(error))
    try:
        check_mode(spec, [r.code for r in type_view.roles])
    except LibraryError as error:
        problems.append(str(error))
    angles = {r.code for r in type_view.roles if r.quantity == ANGLE}
    problems += [
        f"Symptom {i}: {s.role!r} is an angle, which has no up or down (359° is next to 1°)"
        for i, s in enumerate(spec.symptoms, start=1)
        if s.role in angles
    ]
    if len(comment) > MAX_TEXT:
        problems.append(f"The comment has at most {MAX_TEXT} characters")
    if problems:
        raise LibraryError("; ".join(problems))
    content = _content(spec)
    mode = session.scalars(
        select(FailureMode).where(
            FailureMode.asset_type_id == type_view.id, FailureMode.code == spec.code
        )
    ).one_or_none()
    if create:
        _refuse_taken(session, type_view, spec, None)
    before: dict[str, Any] | None = None
    if mode is None:
        mode = FailureMode(asset_type_id=type_view.id, code=spec.code, current_version=1)
        session.add(mode)
        session.flush()
        version = 1
    else:
        current = session.scalars(
            select(FailureModeVersion).where(
                FailureModeVersion.failure_mode_id == mode.id,
                FailureModeVersion.version == mode.current_version,
            )
        ).one()
        was = _content(_spec(mode.code, current))  # tasks kept as texts read as the new form
        before = {"version": current.version, **was}
        if content["name"] != was["name"]:
            _refuse_taken(session, type_view, spec, mode)
        if was == content and mode.retired_at is None:
            return _views(session, [mode])[0]
        version = mode.current_version + 1
        mode.current_version = version
        mode.retired_at = None  # saving a retired mode brings it back
    session.add(
        FailureModeVersion(
            failure_mode_id=mode.id,
            version=version,
            comment=comment.strip(),
            created_by=actor.user_id,
            **content,
        )
    )
    session.flush()
    audit_change(
        session,
        actor,
        entity="failure_mode",
        entity_id=mode.id,
        action="create" if before is None else "new_version",
        before=before,
        after={"version": version, **content},
    )
    return _views(session, [mode])[0]


def retire_mode(session: Session, actor: Actor, mode_id: int, now: datetime) -> ModeView:
    """Take a mode out of diagnostics; its versions stay (saving it again brings it back)."""
    authorize(actor, Permission.FAILURE_MODES, None, what="the failure-mode library")
    mode = session.get(FailureMode, mode_id)
    if mode is None:
        raise LibraryError(f"Failure mode {mode_id} does not exist")
    if mode.retired_at is None:
        mode.retired_at = now
        session.flush()
        audit_change(
            session,
            actor,
            entity="failure_mode",
            entity_id=mode.id,
            action="retire",
            after={"retired_at": now.isoformat()},
        )
    return _views(session, [mode])[0]


def set_lead_days(session: Session, actor: Actor, mode_id: int, days: int | None) -> ModeView:
    """How long this plant needs for the parts and crew of a mode's repair; None: not known."""
    authorize(actor, Permission.FAILURE_MODES, None, what="the failure-mode library")
    mode = session.get(FailureMode, mode_id)
    if mode is None:
        raise LibraryError(f"Failure mode {mode_id} does not exist")
    if days is not None and not 0 <= days <= MAX_LEAD_DAYS:
        raise LibraryError(f"Parts and crew take from 0 to {MAX_LEAD_DAYS} days")
    if days != mode.lead_days:
        before, mode.lead_days = mode.lead_days, days
        session.flush()
        audit_change(
            session, actor, entity="failure_mode", entity_id=mode.id, action="lead_time",
            before={"lead_days": before}, after={"lead_days": days},
        )  # fmt: skip
    return _views(session, [mode])[0]


# ------------------------------------------------------------------ diagnostics


@dataclass(frozen=True)
class ModeDiagnosis:
    mode: ModeView
    match: ModeMatch
    trend: list[tuple[datetime, float | None]]  # hourly score; None: insufficient evidence


@dataclass(frozen=True)
class Diagnosis:
    model_id: int
    asset_code: str
    asset_type: str | None
    version_id: int | None
    at: datetime | None  # the cycle matched; None: never scored
    modes: list[ModeDiagnosis]  # ranked, best match first
    cause: LikelyCause | None = None  # the mode a page may name; None: no clear match
    largest: Reading | None = None  # the largest deviation past 3 sigma


def diagnose(
    session: Session,
    model_id: int,
    at: datetime | None = None,
    trend_hours: int = TREND_HOURS,
) -> Diagnosis:
    """Match the asset type's failure modes against the model's cycle at or before `at`."""
    try:
        model = get_model_by_id(session, model_id)
    except ModelError:
        raise LibraryError(f"Model {model_id} does not exist") from None
    asset = find_asset(session, model.asset_code)
    asset_type = asset.asset_type_code if asset else None
    in_service = [
        v for v in model.versions if v.status in (VersionStatus.DEPLOYED, VersionStatus.PAUSED)
    ]
    candidates = in_service or list(reversed(model.versions))
    version_id, cycle = None, None
    for v in candidates:  # the version that scored the newest cycle
        found = latest_cycle(session, v.id, at, with_evidence=True)
        if found is not None and (cycle is None or found > cycle):
            version_id, cycle = v.id, found
    modes = list_modes(session, asset_type) if asset_type else []
    if not modes or version_id is None or cycle is None:
        return Diagnosis(model_id, model.asset_code, asset_type, version_id, cycle, [])

    tags = {t.id: t for t in list_tags(session, model.asset_code)}
    sensors = next(v for v in model.versions if v.id == version_id).sensors
    role_of = {s.tag_id: tags[s.tag_id].role_code for s in sensors if s.tag_id in tags}
    z_ref = {
        r.spec.tag_id: r.spec.warning
        for r in list_alert_rules(session, model_id)
        if r.spec.kind is RuleKind.SENSOR and r.spec.tag_id is not None
    }
    names = {s.tag_id: s.source_name for s in sensors}

    def readings(z_by_tag: dict[int, tuple[float | None, bool]]) -> dict[str, Reading]:
        out = {}
        for tag_id, role in role_of.items():
            if role is None:
                continue
            z, used = z_by_tag.get(tag_id, (None, False))
            out[role] = Reading(
                z, used, z_ref.get(tag_id, DEFAULT_Z_REF), tag_id, names.get(tag_id)
            )
        return out

    now = readings(
        {r.tag_id: (r.z, bool(r.used)) for r in cycle_outputs(session, version_id, cycle)}
    )
    history = z_history(session, version_id, cycle - timedelta(hours=trend_hours), cycle)
    hourly = [(ts, readings(z)) for ts, z in sorted(history.items())]
    matched = rank([match_mode(m.spec, now) for m in modes])
    by_code = {m.spec.code: m for m in modes}
    result = []
    for match in matched:
        trend = []
        for ts, r in hourly:
            point = match_mode(match.spec, r)
            trend.append((ts, None if point.insufficient else point.score))
        result.append(ModeDiagnosis(by_code[match.spec.code], match, trend))
    largest = largest_deviation(now)
    return Diagnosis(
        model_id,
        model.asset_code,
        asset_type,
        version_id,
        cycle,
        result,
        likely_cause(matched, largest),
        largest[1] if largest else None,
    )


@dataclass(frozen=True)
class AssetCoverage:
    asset_type: str | None
    modes: list[tuple[ModeView, ModeCoverage]]
    unused: dict[str, str]  # role: a tag of the equipment that could measure it
    role_names: dict[str, str]


def asset_coverage(session: Session, asset_code: str, tag_ids: Collection[int]) -> AssetCoverage:
    """Which failure modes of the equipment's type these of its tags can detect."""
    asset = find_asset(session, asset_code)
    if asset is None:
        raise LibraryError(f"Equipment {asset_code} does not exist")
    if asset.asset_type_code is None:
        return AssetCoverage(None, [], {}, {})
    views = list_modes(session, asset.asset_type_code)
    names = {r.code: r.name for r in get_asset_type(session, asset.asset_type_code).roles}
    tags = [t for t in list_tags(session, asset_code) if t.role_code]
    roles = {t.role_code for t in tags if t.role_code and t.id in tag_ids}
    unused = {t.role_code: t.source_name for t in tags if t.role_code and t.role_code not in roles}
    by_code = {v.spec.code: v for v in views}
    covered = coverage([v.spec for v in views], roles)
    modes = [(by_code[c.spec.code], c) for c in covered]
    return AssetCoverage(asset.asset_type_code, modes, unused, names)


def mode_from_dict(raw: Any) -> tuple[str, ModeSpec]:
    """One entry of a library file or API body: (asset type, mode)."""
    if not isinstance(raw, dict):
        raise LibraryError("A failure mode must be an object")
    try:
        symptoms = tuple(
            Symptom(
                str(s["role"]),
                Direction(str(s.get("direction", "any"))),
                float(s["weight"]),
                Need(str(s.get("need", Need.USUAL))),
            )
            for s in raw["symptoms"]
        )
        spec = ModeSpec(
            code=str(raw["code"]),
            name=str(raw["name"]),
            symptoms=symptoms,
            tasks=tuple(task_from(t) for t in raw.get("tasks", [])),
            iso_code=str(raw["iso_code"]) if raw.get("iso_code") else None,
            description=str(raw.get("description", "")),
        )
        return str(raw["asset_type"]), spec
    except KeyError as missing:
        raise LibraryError(f"A failure mode is missing {missing}") from None
    except LibraryError:
        raise
    except (TypeError, ValueError) as error:
        raise LibraryError(f"A failure mode is malformed: {error}") from None


LIBRARY_KIND = "pmp.failure-mode-library"
LIBRARY_FORMAT = 2  # 1: tasks as plain texts
LIBRARY_FORMATS = (1, 2)


def mode_to_dict(view: ModeView) -> dict[str, Any]:
    """One entry of a library file, as mode_from_dict reads it."""
    spec = view.spec
    return {
        "asset_type": view.asset_type,
        "code": spec.code,
        "name": spec.name,
        "iso_code": spec.iso_code,
        "description": spec.description,
        "symptoms": [_symptom_to_dict(x) for x in spec.symptoms],
        "tasks": [task_to_dict(t) for t in spec.tasks],
    }


def export_library(session: Session, asset_type: str | None = None) -> dict[str, Any]:
    """The current failure modes, of every type or one, as a library file."""
    return {
        "kind": LIBRARY_KIND,
        "format": LIBRARY_FORMAT,
        "modes": [mode_to_dict(m) for m in list_modes(session, asset_type)],
    }


@dataclass(frozen=True)
class LibraryItem:
    asset_type: str
    code: str
    action: str  # created, updated, unchanged or refused
    problem: str | None = None


@dataclass(frozen=True)
class LibraryReport:
    preview: bool
    imported: bool
    items: list[LibraryItem]


def import_library(
    session: Session,
    actor: Actor,
    data: Any,
    comment: str = "imported",
    *,
    preview: bool = False,
) -> LibraryReport:
    """Check (preview) or import a library file, all or nothing. Every mode is checked and
    reported as created, updated, unchanged or refused; the file is saved only when none is
    refused. A changed mode gets a new version; an unchanged one is left as it is."""
    authorize(actor, Permission.FAILURE_MODES, None, what="the failure-mode library")
    if not isinstance(data, dict) or not isinstance(data.get("modes"), list):
        raise LibraryError('A library file holds {"modes": [...]}')
    kind, version = data.get("kind", LIBRARY_KIND), data.get("format", LIBRARY_FORMAT)
    if kind != LIBRARY_KIND or version not in LIBRARY_FORMATS:
        raise LibraryError(
            f"Not a failure-mode library file: expected kind {LIBRARY_KIND!r}, format "
            f"{LIBRARY_FORMAT} or older; got {kind!r}, format {version!r}"
        )
    before = {
        (m.asset_type, m.spec.code): m.version for m in list_modes(session, include_retired=True)
    }
    seen: set[tuple[str, str]] = set()
    items: list[LibraryItem] = []
    outer = session.begin_nested()
    for raw in data["modes"]:
        entry = raw if isinstance(raw, dict) else {}
        key = (str(entry.get("asset_type", "")), str(entry.get("code", "")))
        if key in seen:
            items.append(LibraryItem(*key, "refused", "This mode appears twice in the file"))
            continue
        seen.add(key)
        savepoint = session.begin_nested()
        try:
            saved = save_mode(session, actor, *mode_from_dict(raw), comment)
        except LibraryError as error:
            savepoint.rollback()
            items.append(LibraryItem(*key, "refused", str(error)))
            continue
        savepoint.commit()
        was = before.get((saved.asset_type, saved.spec.code))
        action = "created" if was is None else "unchanged" if saved.version == was else "updated"
        items.append(LibraryItem(saved.asset_type, saved.spec.code, action))
    imported = not preview and all(i.action != "refused" for i in items)
    if imported:
        outer.commit()
    else:
        outer.rollback()
    return LibraryReport(preview, imported, items)
