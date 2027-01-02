"""Data-quality services: rule sets, sensor evaluation, statuses and preview (UC-04).

Rule overrides are kept per scope and versioned: a save adds a new version and writes an
audit entry; nothing is overwritten. The effective parameters for a tag are the UCS
§6.1 defaults, then the global overrides, then the overrides for the tag's asset-type
role, then the tag's own overrides (implementation plan, decision for 2.1).
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from operator import itemgetter
from typing import Any

import numpy as np
import numpy.typing as npt
from sqlalchemy import Select, func, insert, select, update
from sqlalchemy.orm import Session

from pmp.core import Actor, EventBus, Permission, audit_change, authorize
from pmp.dataquality.domain import (
    DEFAULTS,
    MIN_SAMPLES,
    PREVIEW_WARN_SHARE,
    QUALITY_BAD,
    RULE_ORDER,
    DataQualityError,
    Effect,
    Ne107,
    Rule,
    RuleParams,
    Samples,
    SensorConfig,
    SensorState,
    SensorStatusChanged,
    evaluate_latest,
    evaluate_rules,
    evaluate_sensor,
    moment_of,
    normal_scatter,
    parse_overrides,
    resolve_params,
    state_for,
    to_ns,
)
from pmp.dataquality.exclusions import ExclusionKind
from pmp.dataquality.exclusions import periods as exclusion_periods
from pmp.dataquality.models import DqRule, SensorStatus
from pmp.ingestion import (
    CLOCK_SLACK,
    Quality,
    read_last_samples,
    read_last_samples_many,
    read_last_samples_side_by_side,
    read_samples,
    read_samples_many,
)
from pmp.registry import (
    RegistryError,
    TagView,
    get_asset_by_id,
    get_asset_type,
    get_tags,
    list_tags,
)

_NS = 1_000_000_000
MAX_COMMENT = 2000


# ------------------------------------------------------------------ scopes and rule sets


class ScopeKind(StrEnum):
    GLOBAL = "global"
    ROLE = "role"
    TAG = "tag"


@dataclass(frozen=True)
class RuleScope:
    """Where a set of overrides applies: everywhere, one asset-type role, or one tag."""

    kind: ScopeKind
    key: str = ""

    @classmethod
    def everywhere(cls) -> RuleScope:
        return cls(ScopeKind.GLOBAL)

    @classmethod
    def role(cls, asset_type: str, role: str) -> RuleScope:
        return cls(ScopeKind.ROLE, f"{asset_type}/{role}")

    @classmethod
    def tag(cls, tag_id: int) -> RuleScope:
        return cls(ScopeKind.TAG, str(tag_id))

    def covers(self, tag: TagView) -> bool:
        if self.kind is ScopeKind.GLOBAL:
            return True
        if self.kind is ScopeKind.ROLE:
            return _role_key(tag) == self.key
        return str(tag.id) == self.key

    def __str__(self) -> str:
        return self.kind.value if self.kind is ScopeKind.GLOBAL else f"{self.kind} {self.key}"


@dataclass(frozen=True)
class RuleSetView:
    scope: RuleScope
    version: int  # 0: nothing saved yet
    overrides: dict[str, Any]
    comment: str = ""
    created_at: datetime | None = None


def _role_key(tag: TagView) -> str | None:
    if tag.asset_type_code and tag.role_code:
        return f"{tag.asset_type_code}/{tag.role_code}"
    return None


def _scope_path(session: Session, scope: RuleScope) -> str | None:
    """The asset path a rule set applies to: a tag's asset; global and role rule sets
    apply everywhere, so they need an unscoped Model Engineer."""
    if scope.kind is not ScopeKind.TAG:
        return None
    return get_asset_by_id(session, get_tags(session, [int(scope.key)])[0].asset_id).path


def _check_scope(session: Session, scope: RuleScope) -> None:
    if scope.kind is ScopeKind.GLOBAL:
        if scope.key:
            raise DataQualityError("The global scope has no key")
    elif scope.kind is ScopeKind.ROLE:
        asset_type, _, role = scope.key.partition("/")
        try:
            type_view = get_asset_type(session, asset_type)
        except RegistryError:
            raise DataQualityError(f"Asset type {asset_type!r} does not exist") from None
        if role not in {r.code for r in type_view.roles}:
            raise DataQualityError(f"Asset type {asset_type!r} has no role {role!r}")
    elif not scope.key.isdigit() or not get_tags(session, [int(scope.key)]):
        raise DataQualityError(f"Tag {scope.key!r} does not exist")


def _current_rows(session: Session) -> dict[tuple[str, str], DqRule]:
    """The latest version for every scope, in one query."""
    latest = (
        select(DqRule.scope, DqRule.scope_key, func.max(DqRule.version).label("version"))
        .group_by(DqRule.scope, DqRule.scope_key)
        .subquery()
    )
    rows = session.scalars(
        select(DqRule).join(
            latest,
            (DqRule.scope == latest.c.scope)
            & (DqRule.scope_key == latest.c.scope_key)
            & (DqRule.version == latest.c.version),
        )
    ).all()
    return {(r.scope, r.scope_key): r for r in rows}


def _view(scope: RuleScope, row: DqRule | None) -> RuleSetView:
    if row is None:
        return RuleSetView(scope, 0, {})
    return RuleSetView(scope, row.version, dict(row.params), row.comment, row.created_at)


def get_rule_set(session: Session, scope: RuleScope) -> RuleSetView:
    """The current overrides for a scope (empty if nothing was saved)."""
    row = session.scalars(
        select(DqRule)
        .where(DqRule.scope == scope.kind.value, DqRule.scope_key == scope.key)
        .order_by(DqRule.version.desc())
        .limit(1)
    ).one_or_none()
    return _view(scope, row)


def get_rule_sets(session: Session, scopes: Sequence[RuleScope]) -> list[RuleSetView]:
    """`get_rule_set` for each of `scopes`, in one query."""
    rows = _current_rows(session)
    return [_view(scope, rows.get((scope.kind.value, scope.key))) for scope in scopes]


def list_rule_versions(session: Session, scope: RuleScope) -> list[RuleSetView]:
    """Every saved version for a scope, newest first."""
    rows = session.scalars(
        select(DqRule)
        .where(DqRule.scope == scope.kind.value, DqRule.scope_key == scope.key)
        .order_by(DqRule.version.desc())
    ).all()
    return [_view(scope, r) for r in rows]


def authorize_rule_change(session: Session, actor: Actor, scope: RuleScope) -> None:
    """The scope exists and the actor may change its rules (ARC §9.2: Model Engineers),
    checked before anything is previewed or saved."""
    _check_scope(session, scope)
    authorize(actor, Permission.DATA_QUALITY_RULES, _scope_path(session, scope), what=str(scope))


# Called with (session, actor, scope, version) after a new rule-set version is saved, on
# every route that saves one. Modules above install listeners (review requests close).
RuleSetListener = Callable[[Session, Actor, RuleScope, int], None]
_listeners: list[RuleSetListener] = []


def on_rule_set_saved(listener: RuleSetListener) -> None:
    if listener not in _listeners:
        _listeners.append(listener)


def save_rule_set(
    session: Session,
    actor: Actor,
    scope: RuleScope,
    overrides: Mapping[str, Any],
    comment: str = "",
) -> RuleSetView:
    """Replace a scope's overrides with a new version. Rules apply from the next cycle.

    Saving the same overrides again creates no new version. An empty mapping removes all
    overrides for the scope (it inherits again), as a new version.
    """
    authorize_rule_change(session, actor, scope)
    if len(comment) > MAX_COMMENT:
        raise DataQualityError(f"The comment has at most {MAX_COMMENT} characters")
    parsed = parse_overrides(overrides)
    current = get_rule_set(session, scope)
    if current.version and current.overrides == parsed:
        return current
    row = DqRule(
        scope=scope.kind.value,
        scope_key=scope.key,
        version=current.version + 1,
        params=parsed,
        comment=comment,
        created_by=actor.user_id,
    )
    session.add(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="dq_rule",
        entity_id=f"{scope.kind.value}:{scope.key}",
        action="save",
        before=(
            {"version": current.version, "params": current.overrides} if current.version else None
        ),
        after={"version": row.version, "params": parsed, "comment": comment},
    )
    for listener in _listeners:
        listener(session, actor, scope, row.version)
    return _view(scope, row)


def _params_for(tag: TagView, rows: Mapping[tuple[str, str], Any]) -> RuleParams:
    def overrides(kind: ScopeKind, key: str | None) -> Mapping[str, Any]:
        if key is None:
            return {}
        row = rows.get((kind.value, key))
        if row is None:
            return {}
        return row if isinstance(row, Mapping) else row.params

    return resolve_params(
        overrides(ScopeKind.GLOBAL, ""),
        overrides(ScopeKind.ROLE, _role_key(tag)),
        overrides(ScopeKind.TAG, str(tag.id)),
    )


def _params_of(tags: Sequence[TagView], rows: Mapping[tuple[str, str], DqRule]) -> list[RuleParams]:
    """The parameters of each tag. Most tags have no rules of their own and share them."""
    shared: dict[tuple[str | None, str | None], RuleParams] = {}
    out = []
    for tag in tags:
        role, own = _role_key(tag), str(tag.id)
        key = (
            role if role is not None and (ScopeKind.ROLE.value, role) in rows else None,
            own if (ScopeKind.TAG.value, own) in rows else None,
        )
        if key not in shared:
            shared[key] = _params_for(tag, rows)
        out.append(shared[key])
    return out


def effective_params(session: Session, tag_id: int) -> RuleParams:
    """The parameters the rules use for one tag right now."""
    tags = get_tags(session, [tag_id])
    if not tags:
        raise DataQualityError(f"Tag {tag_id} does not exist")
    return _params_for(tags[0], _current_rows(session))


# ------------------------------------------------------------------ evaluation


@dataclass(frozen=True)
class Reference:
    """Training statistics for one sensor, supplied by scoring once a model is deployed."""

    range: float | None  # P99 - P1 of cleansed training data; None: the instrument range
    std: float | None = None
    scatter: float | None = None  # see normal_scatter


def _config(tag: TagView, reference: Reference | None) -> SensorConfig:
    return SensorConfig(
        range_lo=tag.range_lo,
        range_hi=tag.range_hi,
        interval_s=tag.interval_s,
        reference_range=reference.range if reference else None,
        training_std=reference.std if reference else None,
        scatter=reference.scatter if reference else None,
    )


def _exclusions(
    session: Session, tag_ids: Iterable[int], start: datetime, end: datetime
) -> dict[int, list[tuple[datetime, datetime, ExclusionKind]]]:
    """Manual exclusion and override periods overlapping [start, end] per tag (UC-14)."""
    return exclusion_periods(session, tag_ids, start, end)


type _Masks = tuple[npt.NDArray[np.bool_], npt.NDArray[np.bool_]]


def _masks(
    cycle_ns: npt.NDArray[np.int64],
    found: Iterable[tuple[datetime, datetime, ExclusionKind]],
) -> _Masks:
    """Cycles inside an exclusion, and cycles inside an override."""
    excluded = np.zeros(len(cycle_ns), dtype=bool)
    overridden = np.zeros(len(cycle_ns), dtype=bool)
    for begin, stop, kind in found:
        b, s = to_ns([begin, stop])
        inside = (cycle_ns >= b) & (cycle_ns < s)
        if kind is ExclusionKind.OVERRIDE:
            overridden |= inside
        else:
            excluded |= inside
    return excluded, overridden


def _tags(session: Session, tag_ids: Iterable[int] | None) -> list[TagView]:
    return list_tags(session) if tag_ids is None else get_tags(session, tag_ids)


@dataclass(frozen=True)
class SensorReading:
    """A sensor at one cycle: the value scoring would use and its data-quality state."""

    value: float | None  # latest sample at or before the cycle (sample-and-hold)
    state: SensorState
    sample_ts: datetime | None = None  # that sample's time (alert traceability, NFR-ACC-01)


def _reading(
    rows: Sequence[tuple[datetime, float, Quality]],
    config: SensorConfig,
    params: RuleParams,
    exclusions: Iterable[tuple[datetime, datetime, ExclusionKind]],
    at: datetime,
) -> SensorReading:
    """One tag at cycle time `at`, from its samples up to then, oldest first."""
    rows = rows[-params.samples_needed :]
    samples = Samples.from_rows(rows)
    excluded, overridden = _masks(to_ns(at), exclusions)
    state = evaluate_sensor(
        samples, config, params, at, bool(excluded.any()), bool(overridden.any())
    )
    value = float(samples.value[-1]) if len(samples.value) else None
    return SensorReading(value, state, rows[-1][0] if rows else None)


def evaluate_sensors(
    session: Session,
    at: datetime,
    tag_ids: Iterable[int] | None = None,
    *,
    references: Mapping[int, Reference] | None = None,
    bus: EventBus | None = None,
    store: bool = True,
) -> dict[int, SensorState]:
    """Evaluate the rules for each tag at cycle time `at` and (unless `store` is False)
    store the statuses.

    `SensorStatusChanged` is published for every tag whose stored status or rule changed.
    """
    readings = read_sensors(session, at, tag_ids, references=references, bus=bus, store=store)
    return {tag_id: reading.state for tag_id, reading in readings.items()}


def read_sensors(
    session: Session,
    at: datetime,
    tag_ids: Iterable[int] | None = None,
    *,
    references: Mapping[int, Reference] | None = None,
    bus: EventBus | None = None,
    store: bool = True,
) -> dict[int, SensorReading]:
    """Each tag's held value and state at cycle time `at`; statuses are stored as in
    evaluate_sensors. The scoring cycle (4.1) calls this with the deployed models'
    training statistics as references. A stored status is never replaced by one
    evaluated for an earlier time."""
    tags = _tags(session, tag_ids)
    if not tags:
        return {}
    params = _params_of(tags, _current_rows(session))
    exclusions = _exclusions(session, [t.id for t in tags], at, at)
    # A long window of one sensor is no reason to read as much of all the others.
    long = [p.samples_needed > DEFAULTS.samples_needed for p in params]
    readings: dict[int, SensorReading] = {}
    for needs_more in set(long):
        part = [(t, p) for t, p, more in zip(tags, params, long, strict=True) if more is needs_more]
        readings |= _read_latest(session, at, part, references or {}, exclusions)
    events = _store_statuses(session, at, tags, readings) if store else []
    if bus is not None:
        for event in events:
            bus.publish(event)
    return readings


def _read_latest(
    session: Session,
    at: datetime,
    sensors: Sequence[tuple[TagView, RuleParams]],
    references: Mapping[int, Reference],
    exclusions: Mapping[int, Sequence[tuple[datetime, datetime, ExclusionKind]]],
) -> dict[int, SensorReading]:
    """The sensors judged together, from as many samples as one of them needs."""
    tags, params = [t for t, _ in sensors], [p for _, p in sensors]
    window = max(p.samples_needed for p in params)
    recent = read_last_samples_side_by_side(session, (t.id for t in tags), at, window)
    order = np.array([recent.row_of[t.id] for t in tags])
    recent = replace(
        recent,
        row_of={t.id: i for i, t in enumerate(tags)},
        ts=recent.ts[order],
        value=recent.value[order],
        quality=recent.quality[order],
        count=recent.count[order],
    )
    excluded, overridden = np.zeros((2, len(tags)), dtype=bool)
    for tag_id in exclusions.keys() & recent.row_of.keys():
        row = recent.row_of[tag_id]
        (excluded[row],), (overridden[row],) = _masks(to_ns(at), exclusions[tag_id])
    codes = evaluate_latest(
        recent, [_config(t, references.get(t.id)) for t in tags], params, at, excluded, overridden
    )
    state_of = {
        (code, used): state_for(rule, RuleParams(flatline_used=used))
        for code, rule in enumerate(RULE_ORDER)
        for used in (True, False)
    }
    return {
        tag.id: SensorReading(value, state_of[(code, p.flatline_used)], moment_of(ns))
        if n
        else SensorReading(None, state_of[(code, p.flatline_used)])
        for tag, p, code, n, value, ns in zip(
            tags,
            params,
            codes.tolist(),
            recent.count.tolist(),
            recent.value[:, -1].tolist(),
            recent.ts[:, -1].tolist(),
            strict=True,
        )
    }


def _store_statuses(
    session: Session, at: datetime, tags: Sequence[TagView], readings: Mapping[int, SensorReading]
) -> list[SensorStatusChanged]:
    """One statement for all sensors whose status is as it was, which is nearly all of them."""
    stored = {
        tag_id: (status, rule, effect, evaluated_at)
        for tag_id, status, rule, effect, evaluated_at in session.execute(
            select(
                SensorStatus.tag_id,
                SensorStatus.status,
                SensorStatus.rule,
                SensorStatus.effect,
                SensorStatus.evaluated_at,
            ).where(SensorStatus.tag_id == func.any([t.id for t in tags]))
        ).tuples()
    }
    events: list[SensorStatusChanged] = []
    same: list[int] = []
    added: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    for tag in tags:
        state = readings[tag.id].state
        # A calculated tag without a value is no failed instrument: the machine stands, or the
        # status of an input says what is wrong.
        if tag.calculated and state.rule is Rule.STALE:
            continue
        before = stored.get(tag.id)
        if before is not None and before[3] > at:
            continue
        now = {
            "tag_id": tag.id,
            "status": state.status.value,
            "rule": state.rule.value,
            "effect": state.effect.value,
            "evaluated_at": at,
        }
        if before is not None and before[:2] == (now["status"], now["rule"]):
            if before[2] == now["effect"]:
                same.append(tag.id)
            else:
                changed.append(now)
            continue
        (added if before is None else changed).append({**now, "since": at})
        events.append(
            SensorStatusChanged(
                tag_id=tag.id,
                previous=Ne107(before[0]) if before is not None else None,
                status=state.status,
                rule=state.rule,
            )
        )
    if same:
        session.execute(
            update(SensorStatus)
            .where(SensorStatus.tag_id == func.any(same), SensorStatus.evaluated_at <= at)
            .values(evaluated_at=at)
            .execution_options(synchronize_session=False)
        )
    if added:
        session.execute(insert(SensorStatus), added)
    for some in ([c for c in changed if "since" in c], [c for c in changed if "since" not in c]):
        if some:
            session.execute(update(SensorStatus), some)
    return events


def forget_later_statuses(session: Session, now: datetime) -> None:
    """Let the statuses go on after a clock that was ahead: one judged for a time to come would
    stand until that time is reached."""
    session.execute(
        update(SensorStatus)
        .where(SensorStatus.evaluated_at > now + CLOCK_SLACK)
        .values(evaluated_at=now - timedelta(days=1), since=func.least(SensorStatus.since, now))
        .execution_options(synchronize_session=False)
    )


def read_sensors_over(
    session: Session,
    cycles: Sequence[datetime],
    tag_ids: Iterable[int],
    *,
    references: Mapping[int, Reference] | None = None,
) -> Iterator[tuple[datetime, dict[int, SensorReading]]]:
    """`read_sensors` at each of `cycles` (oldest first), from one reading of the samples.
    For past periods: no status is stored. The period's samples are held in memory."""
    if not cycles:
        return
    first, last = cycles[0], cycles[-1]
    tags = _tags(session, tag_ids)
    rows = _current_rows(session)
    refs = references or {}
    params = {tag.id: _params_for(tag, rows) for tag in tags}
    configs = {tag.id: _config(tag, refs.get(tag.id)) for tag in tags}
    excl = _exclusions(session, params, first, last)
    window = max((p.samples_needed for p in params.values()), default=MIN_SAMPLES)
    samples = read_last_samples_many(session, params, first, window)
    for tag_id, later in read_samples_many(session, params, first, last).items():
        samples[tag_id] = samples[tag_id] + later
    for at in cycles:
        readings = {}
        for tag_id, all_rows in samples.items():
            end = bisect_right(all_rows, at, key=itemgetter(0))
            readings[tag_id] = _reading(
                all_rows[max(0, end - window) : end],
                configs[tag_id],
                params[tag_id],
                excl.get(tag_id, []),
                at,
            )
        yield at, readings


@dataclass(frozen=True)
class SensorStatusView:
    tag_id: int
    source: str
    source_name: str
    asset_code: str
    status: Ne107
    rule: Rule
    effect: Effect
    since: datetime
    evaluated_at: datetime


def get_sensor_statuses(
    session: Session, tag_ids: Iterable[int] | None = None
) -> list[SensorStatusView]:
    """Stored statuses: every sensor shows one category and the rule that set it."""
    tags = {t.id: t for t in _tags(session, tag_ids)}
    rows = session.scalars(
        select(SensorStatus).where(SensorStatus.tag_id == func.any(list(tags)))
    ).all()
    views = [
        SensorStatusView(
            tag_id=r.tag_id,
            source=tags[r.tag_id].source,
            source_name=tags[r.tag_id].source_name,
            asset_code=tags[r.tag_id].asset_code,
            status=Ne107(r.status),
            rule=Rule(r.rule),
            effect=Effect(r.effect),
            since=r.since,
            evaluated_at=r.evaluated_at,
        )
        for r in rows
    ]
    return sorted(views, key=lambda v: (v.asset_code, v.source_name))


def count_sensor_statuses(session: Session, tags: Select[int]) -> dict[str, int]:
    """Sensors per NE 107 status, of the tags this query gives."""
    rows = session.execute(
        select(SensorStatus.status, func.count())
        .where(SensorStatus.tag_id.in_(tags))
        .group_by(SensorStatus.status)
    ).all()
    return {status: int(n) for status, n in rows}


def page_of_sensors(
    session: Session, tags: Select[int], status: str | None, after: int, limit: int
) -> tuple[list[SensorStatusView], bool]:
    """The statuses of the next `limit` of these tags (in this status) after tag `after`, by
    tag ID, and whether there are more."""
    query = (
        select(SensorStatus.tag_id)
        .where(SensorStatus.tag_id.in_(tags), SensorStatus.tag_id > after)
        .order_by(SensorStatus.tag_id)
        .limit(limit + 1)
    )
    if status is not None:
        query = query.where(SensorStatus.status == status)
    ids = list(session.scalars(query).all())
    views = get_sensor_statuses(session, ids[:limit]) if ids else []
    return sorted(views, key=lambda v: v.tag_id), len(ids) > limit


# ------------------------------------------------------------------ preview


@dataclass(frozen=True)
class TagPreview:
    tag_id: int
    source_name: str
    asset_code: str
    cycles: int
    by_rule: dict[Rule, int]
    excluded: int  # cycles in which the sensor would not be used for scoring
    excluded_now: int  # the same with the rules as they are saved

    @property
    def excluded_share(self) -> float:
        return self.excluded / self.cycles if self.cycles else 0.0


@dataclass(frozen=True)
class PreviewReport:
    scope: RuleScope
    start: datetime
    end: datetime
    tags: list[TagPreview]

    @property
    def cycles(self) -> int:
        return sum(t.cycles for t in self.tags)

    @property
    def excluded_share(self) -> float:
        cycles = self.cycles
        return sum(t.excluded for t in self.tags) / cycles if cycles else 0.0

    @property
    def excluded_share_now(self) -> float:
        cycles = self.cycles
        return sum(t.excluded_now for t in self.tags) / cycles if cycles else 0.0

    @property
    def over_limit(self) -> list[TagPreview]:
        """Tags where more than 20 % of cycles would be excluded (UC-04 3a)."""
        return [t for t in self.tags if t.excluded_share > PREVIEW_WARN_SHARE]

    @property
    def warning(self) -> bool:
        return bool(self.over_limit)

    def summary(self) -> str:
        lines = [
            f"Preview for {self.scope}: {len(self.tags)} tags, "
            f"{self.start:%Y-%m-%d %H:%M} to {self.end:%Y-%m-%d %H:%M} UTC",
            f"{'tag':<28} {'asset':<10} {'excluded':>9}  rules that fired",
        ]
        for t in self.tags:
            fired = ", ".join(
                f"{rule.value} {n / t.cycles:.1%}"
                for rule, n in t.by_rule.items()
                if rule is not Rule.NONE and n and t.cycles
            )
            lines.append(
                f"{t.source_name:<28} {t.asset_code:<10} {t.excluded_share:>8.1%}  {fired or '-'}"
            )
        lines.append(f"Overall excluded: {self.excluded_share:.1%} of {self.cycles} sensor-cycles")
        if self.warning:
            names = ", ".join(t.source_name for t in self.over_limit)
            lines.append(
                f"WARNING: more than {PREVIEW_WARN_SHARE:.0%} of cycles excluded for: {names}"
            )
        return "\n".join(lines)


def cycle_grid(start: datetime, end: datetime, cycle_s: int) -> npt.NDArray[np.int64]:
    """Cycle times in [start, end) as epoch nanoseconds, on whole multiples of cycle_s."""
    step = cycle_s * _NS
    start_ns, end_ns = (int(x) for x in to_ns([start, end]))
    first = -(-start_ns // step) * step  # first cycle time on or after start
    return np.arange(first, end_ns, step, dtype=np.int64)


def _samples_for(
    session: Session, tag_id: int, start: datetime, end: datetime, params: RuleParams
) -> Samples:
    """Samples in [start, end) plus enough before start for the stale, spike and flatline
    rules at the first cycle."""
    before = read_last_samples(
        session, tag_id, start - timedelta(microseconds=1), params.samples_needed
    )
    return Samples.from_rows(before + read_samples(session, tag_id, start, end))


def preview_rules(
    session: Session,
    scope: RuleScope,
    overrides: Mapping[str, Any] | None = None,
    *,
    days: int = 30,
    end: datetime | None = None,
    cycle_s: int = 60,
    references: Mapping[int, Reference] | None = None,
) -> PreviewReport:
    """The effect of the rules on the last `days` of data, one cycle per `cycle_s` (UC-04).

    With `overrides`, the scope's overrides are replaced by them for the preview only,
    so the effect of a change can be seen before it is saved.
    """
    _check_scope(session, scope)
    end = end or datetime.now(UTC)
    start = end - timedelta(days=days)
    saved: dict[tuple[str, str], Any] = {k: v.params for k, v in _current_rows(session).items()}
    rows = dict(saved)
    if overrides is not None:
        rows[(scope.kind.value, scope.key)] = parse_overrides(overrides)
    tags = [t for t in list_tags(session) if scope.covers(t)]

    cycle_ns = cycle_grid(start, end, cycle_s)
    excl = _exclusions(session, (t.id for t in tags), start, end)
    refs = references or {}

    def assess(
        samples: Samples, config: SensorConfig, params: RuleParams, masks: _Masks
    ) -> tuple[dict[Rule, int], int]:
        codes = evaluate_rules(samples, config, params, cycle_ns, *masks)
        counts = np.bincount(codes, minlength=len(RULE_ORDER))
        by_rule = {rule: int(counts[i]) for i, rule in enumerate(RULE_ORDER)}
        return by_rule, sum(n for r, n in by_rule.items() if not state_for(r, params).usable)

    previews = []
    for tag in tags:
        params, present = _params_for(tag, rows), _params_for(tag, saved)
        needs_most = max(params, present, key=lambda p: p.samples_needed)
        samples = _samples_for(session, tag.id, start, end, needs_most)
        # As the live cycle does: the flatline guard needs training statistics, so a tag
        # without a deployed model has none (plan 6.7; training itself uses the period's).
        config = _config(tag, refs.get(tag.id))
        masks = _masks(cycle_ns, excl.get(tag.id, []))
        by_rule, excluded = assess(samples, config, params, masks)
        previews.append(
            TagPreview(
                tag_id=tag.id,
                source_name=tag.source_name,
                asset_code=tag.asset_code,
                cycles=len(cycle_ns),
                by_rule=by_rule,
                excluded=excluded,
                excluded_now=excluded
                if present == params
                else assess(samples, config, present, masks)[1],
            )
        )
    return PreviewReport(scope, start, end, previews)


# ------------------------------------------------------------------ series for training


@dataclass(frozen=True)
class SeriesAssessment:
    """One tag on a cycle grid: the value scoring would use and whether it is usable."""

    tag_id: int
    values: npt.NDArray[np.float64]  # latest sample at or before each cycle; NaN if none
    usable: npt.NDArray[np.bool_]  # the rules' effect is "used" or "used, flagged"
    rules: npt.NDArray[np.int8]  # index into RULE_ORDER
    held_ns: npt.NDArray[np.int64]  # when that sample was taken; 0 if there is none
    reference: Reference | None = None  # the range and spread the rules were applied with


def _good(samples: Samples) -> npt.NDArray[np.float64]:
    good: npt.NDArray[np.float64] = samples.value[samples.quality != QUALITY_BAD]
    return good


def _period_std(samples: Samples) -> float | None:
    """Standard deviation of the period's good samples. Training has no training statistics
    yet, so the flatline guard (UCS §6.1: not applied to a sensor whose training standard
    deviation is under 1 % of its range) uses the period being assessed (decision 6.0).
    Without it every steady signal, like a rod-drop probe, would count as flatlined."""
    good = _good(samples)
    return float(np.std(good)) if len(good) > 1 else None


def _period_range(samples: Samples) -> float | None:
    """P99 - P1 of the period's good samples. When training assembles its data, the period
    is the training data, so this is the training range the flatline and spike rules are
    defined on (UCS §6.2, PHI-001 §8.2); the instrument range would make every steady
    signal, such as a pressure at constant load, look flatlined."""
    good = _good(samples)
    if len(good) < 2:
        return None
    p1, p99 = np.percentile(good, [1, 99])
    return float(p99 - p1)


def held_values(
    session: Session, tag_ids: Iterable[int], cycle_ns: npt.NDArray[np.int64]
) -> dict[int, npt.NDArray[np.float64]]:
    """The values of `assess_series`, whatever their quality: each tag's latest sample at every
    cycle time, NaN before its first one. All tags in two requests."""
    ids = sorted(set(tag_ids))
    before = moment_of(int(cycle_ns[0])) - timedelta(microseconds=1)
    first = read_last_samples_many(session, ids, before, 1)
    later = read_samples_many(session, ids, before, moment_of(int(cycle_ns[-1])))
    held = {}
    for tag_id in ids:
        samples = Samples.from_rows(first[tag_id] + later.get(tag_id, []))
        idx = np.searchsorted(samples.ts, cycle_ns, side="right")
        held[tag_id] = np.concatenate([[np.nan], samples.value])[idx]
    return held


def assess_series(
    session: Session,
    tag_ids: Iterable[int],
    cycle_ns: npt.NDArray[np.int64],
    *,
    references: Mapping[int, Reference] | None = None,
    reference_cycles: npt.NDArray[np.bool_] | None = None,
    range_floor: float = 0.0,
) -> dict[int, SeriesAssessment]:
    """Each tag's held values and usability at every cycle time, exactly as scoring sees
    them (sample-and-hold, the rules, manual exclusions). Used to assemble training and
    validation data (UCS §6.4: samples failing the rules, other than Uncertain, are
    removed).

    Without `references` each tag's own range and spread are used, over the cycles marked in
    `reference_cycles` (all without it). Training marks the running cycles: a range that
    reaches down to standstill would make a steady running speed look flatlined. The range
    is at least `range_floor` of the instrument range, as it is for a trained model: below
    it the normal movement of a very steady signal would count as spikes."""
    if len(cycle_ns) == 0:
        return {}
    start = datetime.fromtimestamp(int(cycle_ns[0]) / 1e9, tz=UTC)
    end = datetime.fromtimestamp(int(cycle_ns[-1]) / 1e9, tz=UTC) + timedelta(microseconds=1)
    tags = _tags(session, tag_ids)
    rows = _current_rows(session)
    excl = _exclusions(session, (t.id for t in tags), start, end)
    refs = references or {}
    steps = np.diff(cycle_ns)
    step = int(steps.min()) if len(steps) else 0
    gaps = bool(len(steps)) and int(steps.max()) > step
    result = {}
    for tag in tags:
        params = _params_for(tag, rows)
        samples = _samples_for(session, tag.id, start, end, params)
        config = _config(tag, refs.get(tag.id))
        reference = refs.get(tag.id)
        if reference is None:  # training: the period's own range and spread
            basis = samples
            if reference_cycles is not None or gaps:
                cycle = np.searchsorted(cycle_ns, samples.ts, side="right") - 1
                marked = cycle >= 0
                if reference_cycles is not None:
                    marked &= reference_cycles[np.maximum(cycle, 0)]
                if gaps:  # what lies between the periods is not part of them
                    marked &= samples.ts - cycle_ns[np.maximum(cycle, 0)] < step
                basis = Samples(samples.ts[marked], samples.value[marked], samples.quality[marked])
            span = _period_range(basis)
            if span is not None:
                span = max(span, range_floor * (tag.range_hi - tag.range_lo))
            scatter = normal_scatter(_good(basis))
            reference = Reference(span, _period_std(basis), scatter) if span else None
            config = replace(
                config,
                reference_range=reference.range if reference else None,
                training_std=reference.std if reference else _period_std(basis),
                scatter=scatter,
            )
        codes = evaluate_rules(
            samples, config, params, cycle_ns, *_masks(cycle_ns, excl.get(tag.id, []))
        )
        idx = np.searchsorted(samples.ts, cycle_ns, side="right") - 1
        values = np.full(len(cycle_ns), np.nan)  # a tag without any sample stays so
        held = np.zeros(len(cycle_ns), dtype=np.int64)
        if len(samples.value):
            values = np.where(idx >= 0, samples.value[np.maximum(idx, 0)], np.nan)
            held = np.where(idx >= 0, samples.ts[np.maximum(idx, 0)], 0)
        usable_by_rule = np.array([state_for(r, params).usable for r in RULE_ORDER])
        usable = usable_by_rule[codes]
        result[tag.id] = SeriesAssessment(tag.id, values, usable, codes, held, reference)
    return result
