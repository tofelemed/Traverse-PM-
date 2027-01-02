"""Calculated values: setting up, looking at and removing the tags PMP calculates.

A calculated value is an ordinary tag of an equipment whose samples come from a formula of
the library (pmp.calculated.formulas) instead of a gateway, so trends, data quality,
training, scoring, alerts and forecasts work on it as on any other. It lives under a source
of its own that no gateway can send to.

An input may itself be calculated, one level deep: the deviation of a pump's head from its
design curve is made from the calculated head. More is refused, so nothing can depend on
itself and the live calculation needs two steps at most.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pmp.calculated.domain import (
    CalculationError,
    Curve,
    Formula,
    InputTag,
    Value,
    check_setup,
)
from pmp.calculated.formulas import get_formula
from pmp.calculated.models import CalculatedInput, CalculatedTodo, CalculatedValue
from pmp.calculated.series import NOT_LEARNT, Calculation, grid, learn_references, over
from pmp.core import (
    Actor,
    JobStatusView,
    Permission,
    audit_change,
    authorize,
    enqueue,
    get_job,
)
from pmp.dataquality import Reference
from pmp.ingestion import erase_samples, first_sample_times
from pmp.registry import (
    CALCULATED_SOURCE,
    AssetView,
    TagSpec,
    TagView,
    find_asset,
    find_tag,
    get_asset,
    get_tags,
    list_tags,
    recalculated,
    remove_tag,
    role_gaps,
    upsert_tag,
)

CALCULATE_JOB = "calculated.past"
DEFAULT_GRACE_S = 3  # as PMP_SCORING_GRACE_S; the scheduler corrects it where it differs
STEP_S = 60  # seconds: the shortest time between two values; models score once a minute
HISTORY = timedelta(days=730)  # how far back the past is calculated at most
PREVIEW = timedelta(days=7)
PREVIEW_POINTS = 400
_INSTANT = timedelta(microseconds=1)


# ---------------------------------------------------------------- what is set up


@dataclass(frozen=True)
class CalculatedSpec:
    asset_code: str
    formula: str
    inputs: Mapping[str, int]  # input of the formula -> tag
    constants: Mapping[str, object]
    name: str
    range_lo: float
    range_hi: float
    description: str = ""


@dataclass(frozen=True)
class CalculatedView:
    tag: TagView
    formula: Formula
    constants: Mapping[str, Value]
    inputs: Mapping[str, TagView]
    history_from: datetime | None  # the past is calculated from here; None: the inputs had none
    computed_until: datetime
    past: JobStatusView | None  # the job that calculates it, while it is not finished
    models: tuple[str, ...] = ()  # models in service that were asked to retrain
    revision: int = 1  # counts the changes of inputs and constants


@dataclass(frozen=True)
class Preview:
    start: datetime
    end: datetime
    unit: str
    interval_s: int
    points: tuple[tuple[datetime, float], ...]  # means over equal parts of the period
    values: int
    bad: int  # of the values: with an input that fails the data-quality rules
    without_input: int
    stopped: int
    impossible: int
    range: tuple[float, float]  # proposed for the tag


@dataclass(frozen=True)
class _Checked:
    formula: Formula
    asset: AssetView
    calculation: Calculation


def parse_constants(formula: Formula, stored: Mapping[str, Any]) -> dict[str, Value]:
    """Constants as the formula takes them: JSON has no pairs, so curves come as lists."""
    curves = {c.key for c in formula.constants if isinstance(c, Curve)}
    return {
        key: tuple((float(x), float(y)) for x, y in value) if key in curves else value
        for key, value in stored.items()
    }


def _check(
    session: Session, actor: Actor, spec: CalculatedSpec, own_tag: int | None = None
) -> _Checked:
    asset = find_asset(session, spec.asset_code)
    authorize(actor, Permission.REGISTRY, asset.path if asset else None, what="tags")
    if asset is None:
        raise CalculationError(f"Equipment {spec.asset_code!r} does not exist")
    formula = get_formula(spec.formula)
    found = {t.id: t for t in get_tags(session, spec.inputs.values())}
    unknown = [key for key, tag_id in spec.inputs.items() if tag_id not in found]
    if unknown:
        raise CalculationError(f"Input {unknown[0]!r}: this tag does not exist")
    inputs = {key: found[tag_id] for key, tag_id in spec.inputs.items()}
    given = {key: InputTag(t.source_name, t.unit) for key, t in inputs.items()}
    constants = check_setup(formula, given, spec.constants)
    _check_twice(formula, inputs)
    _check_depth(session, inputs, own_tag)
    interval = max(STEP_S, min(t.interval_s for t in inputs.values()))
    return _Checked(formula, asset, Calculation(formula, constants, inputs, interval))


def _check_name(session: Session, spec: CalculatedSpec) -> None:
    """Models know the sensors of an equipment by name, whatever source they come from."""
    name = spec.name.strip().lower()
    if find_tag(session, CALCULATED_SOURCE, name) is not None or any(
        t.source_name.lower() == name for t in list_tags(session, spec.asset_code)
    ):
        raise CalculationError(f"There is a tag {spec.name.strip()} already; choose another name")


def _check_twice(formula: Formula, inputs: Mapping[str, TagView]) -> None:
    """One tag for two inputs is a slip, except for the signal that tells that it runs."""
    seen: dict[int, str] = {}
    for key, tag in inputs.items():
        if key == "running":
            continue
        if tag.id in seen:
            raise CalculationError(
                f"{tag.source_name} is chosen for {formula.input(seen[tag.id]).name} and for "
                f"{formula.input(key).name}"
            )
        seen[tag.id] = key


def _check_depth(session: Session, inputs: Mapping[str, TagView], own_tag: int | None) -> None:
    calculated = [t for t in inputs.values() if t.calculated]
    if own_tag is not None and own_tag in {t.id for t in calculated}:
        raise CalculationError("A calculated value cannot be made from itself")
    if not calculated:
        return
    second = made_from_calculated(session)
    if name := next((t.source_name for t in calculated if t.id in second), None):
        raise CalculationError(
            f"{name} is made from a calculated value itself; choose measured tags instead"
        )
    if own_tag is not None and (users := calculated_from(session, own_tag)):
        raise CalculationError(
            f"{', '.join(users)} is made from this value, so its own inputs must be measured"
        )


# ---------------------------------------------------------------- reading


def calculated_from(session: Session, tag_id: int) -> list[str]:
    """The names of the calculated values made from a tag."""
    users = session.scalars(
        select(CalculatedInput.tag_id).where(CalculatedInput.input_tag_id == tag_id)
    ).all()
    return [t.source_name for t in get_tags(session, set(users))]


def made_from_calculated(session: Session) -> set[int]:
    """The calculated values that take another calculated value."""
    return set(
        session.scalars(
            select(CalculatedInput.tag_id).where(
                CalculatedInput.input_tag_id.in_(select(CalculatedValue.tag_id))
            )
        )
    )


@dataclass(frozen=True)
class Stored:
    """A calculated value as the worker needs it."""

    tag_id: int
    calculation: Calculation
    revision: int
    computed_until: datetime
    learn_at: datetime | None

    @property
    def second(self) -> bool:
        """Whether it waits for another calculated value."""
        return any(t.calculated for t in self.calculation.inputs.values())


def load(session: Session, tag_ids: Iterable[int] | None = None) -> dict[int, Stored]:
    query = select(CalculatedValue)
    if tag_ids is not None:
        query = query.where(CalculatedValue.tag_id.in_(list(tag_ids)))
    rows = {r.tag_id: r for r in session.scalars(query).all()}
    inputs: dict[int, list[CalculatedInput]] = {t: [] for t in rows}
    for own in session.scalars(
        select(CalculatedInput).where(CalculatedInput.tag_id.in_(list(rows)))
    ).all():
        inputs[own.tag_id].append(own)
    used = {i.input_tag_id for needed in inputs.values() for i in needed}
    tags = {t.id: t for t in get_tags(session, used | rows.keys())}
    out = {}
    for tag_id, row in rows.items():
        formula = get_formula(row.formula)
        out[tag_id] = Stored(
            tag_id,
            Calculation(
                formula,
                parse_constants(formula, row.constants),
                {i.key: tags[i.input_tag_id] for i in inputs[tag_id]},
                tags[tag_id].interval_s,
                {
                    i.input_tag_id: Reference(i.normal_range, i.normal_std, i.normal_scatter)
                    if row.learn_at is None and i.normal_range is not None
                    else NOT_LEARNT
                    for i in inputs[tag_id]
                },
            ),
            row.revision,
            row.computed_until,
            row.learn_at,
        )
    return out


def _view(session: Session, tag_id: int, models: Sequence[str] = ()) -> CalculatedView:
    stored = load(session, [tag_id])[tag_id]
    row = session.get_one(CalculatedValue, tag_id)
    (tag,) = get_tags(session, [tag_id])
    job = get_job(session, row.job_id) if row.job_id is not None else None
    waiting = session.scalars(
        select(CalculatedTodo.id).where(CalculatedTodo.tag_id == tag_id).limit(1)
    ).first()
    return CalculatedView(
        tag,
        stored.calculation.formula,
        stored.calculation.constants,
        stored.calculation.inputs,
        row.history_from,
        row.computed_until,
        job if waiting is not None else None,
        tuple(models),
        stored.revision,
    )


def get_calculated(session: Session, tag_id: int) -> CalculatedView:
    if session.get(CalculatedValue, tag_id) is None:
        raise CalculationError(f"Tag {tag_id} is not a calculated value")
    return _view(session, tag_id)


def list_calculated(session: Session, asset_code: str) -> list[CalculatedView]:
    """The calculated values of one equipment, by name."""
    asset = get_asset(session, asset_code)
    ids = session.scalars(select(CalculatedValue.tag_id)).all()
    own = [t for t in get_tags(session, ids) if t.asset_id == asset.id]
    return [_view(session, t.id) for t in sorted(own, key=lambda t: t.source_name)]


# ---------------------------------------------------------------- trying


def preview(session: Session, actor: Actor, spec: CalculatedSpec, *, now: datetime) -> Preview:
    """The last days as they would be calculated; nothing is stored."""
    checked = _check(session, actor, spec)
    c = checked.calculation
    start = now - PREVIEW
    learnt = learn_references(session, c, start, now, least=timedelta())
    times = grid(start, now, c.interval_s)
    outcome = over(session, _with(c, learnt.references), times)
    has = np.isfinite(outcome.values)
    return Preview(
        start,
        now,
        checked.formula.unit,
        c.interval_s,
        _means(outcome.times[has], outcome.values[has], start, now),
        int(has.sum()),
        int((has & (outcome.quality == 2)).sum()),
        outcome.without_input,
        outcome.stopped,
        outcome.impossible,
        checked.formula.range or proposed_range(outcome.values[has]),
    )


def _with(c: Calculation, references: Mapping[int, Reference]) -> Calculation:
    return Calculation(c.formula, c.constants, c.inputs, c.interval_s, references)


def _means(
    times: np.ndarray[Any, Any], values: np.ndarray[Any, Any], start: datetime, end: datetime
) -> tuple[tuple[datetime, float], ...]:
    """At most PREVIEW_POINTS means, each at the middle of its part of the period."""
    if not len(times):
        return ()
    part = (end - start) / PREVIEW_POINTS
    low = int(start.timestamp() * 1e9)
    index = ((times - low) / (part.total_seconds() * 1e9)).astype(int)
    sums, counts = (np.bincount(index, weights=w) for w in (values, np.ones(len(values))))
    return tuple(
        (start + part * (i + 0.5), float(sums[i] / counts[i])) for i in np.flatnonzero(counts)
    )


def proposed_range(values: np.ndarray[Any, Any]) -> tuple[float, float]:
    """From zero to a round number half as much again above nearly all values."""
    if not len(values):
        return 0.0, 100.0
    top = 1.5 * float(np.percentile(values, 99))
    if top <= 0:
        return 0.0, 1.0
    size = 10.0 ** math.floor(math.log10(top))
    return 0.0, float(next(f * size for f in (1, 2, 2.5, 5, 10) if f * size >= top))


# ---------------------------------------------------------------- changing


def history_begin(session: Session, c: Calculation, now: datetime) -> datetime | None:
    """Where the stored samples of every required input begin, within HISTORY."""
    needed = {c.inputs[i.key].id for i in c.formula.inputs if i.key in c.inputs}
    first = first_sample_times(session, needed)
    if len(first) < len(needed):
        return None
    begin = max(*first.values(), now - HISTORY)
    return begin if begin < now else None


def create_calculated(
    session: Session, actor: Actor, spec: CalculatedSpec, *, now: datetime | None = None
) -> CalculatedView:
    """Add a calculated value; a job calculates its past, and it is live from now on."""
    now = now or datetime.now(UTC)
    checked = _check(session, actor, spec)
    c = checked.calculation
    _check_name(session, spec)
    upsert_tag(
        session,
        actor,
        TagSpec(
            CALCULATED_SOURCE,
            spec.name,
            checked.asset.code,
            checked.formula.unit,
            spec.range_lo,
            spec.range_hi,
            c.interval_s,
            spec.description or checked.formula.name,
        ),
        role_code=_free_role(session, checked),
        calculated=True,
    )
    tag_id = _tag_id(session, spec.name)
    row = CalculatedValue(
        tag_id=tag_id,
        formula=checked.formula.code,
        constants=dict(c.constants),
        interval_s=c.interval_s,
        computed_until=last_due(now, c.interval_s, DEFAULT_GRACE_S),
        created_by=actor.user_id,
        updated_by=actor.user_id,
    )
    session.add(row)
    session.flush()
    _write_inputs(session, tag_id, c)
    _queue_past(session, row, c, now)
    audit_change(
        session,
        actor,
        entity="calculated_value",
        entity_id=tag_id,
        action="create",
        after=_audited(row, c),
    )
    return _view(session, tag_id)


def change_calculated(
    session: Session,
    actor: Actor,
    tag_id: int,
    inputs: Mapping[str, int],
    constants: Mapping[str, object],
    *,
    now: datetime | None = None,
) -> CalculatedView:
    """Other inputs or constants: all of it is calculated again, and the models in service
    that use it are asked to retrain. Its name, range and limits change on the tag."""
    now = now or datetime.now(UTC)
    row = _locked(session, tag_id)
    (tag,) = get_tags(session, [tag_id])
    before = load(session, [tag_id])[tag_id].calculation
    spec = CalculatedSpec(
        tag.asset_code, row.formula, inputs, constants, tag.source_name, tag.range_lo, tag.range_hi
    )
    c = _check(session, actor, spec, own_tag=tag_id).calculation
    if _audited(row, c)["constants"] == _audited(row, before)["constants"] and (
        {k: t.id for k, t in c.inputs.items()} == {k: t.id for k, t in before.inputs.items()}
    ):
        return _view(session, tag_id)
    old = _audited(row, before)
    row.constants = dict(c.constants)
    row.revision += 1
    row.updated_at, row.updated_by = func.now(), actor.user_id
    for own in session.scalars(select(CalculatedInput).where(CalculatedInput.tag_id == tag_id)):
        session.delete(own)
    for waiting in session.scalars(select(CalculatedTodo).where(CalculatedTodo.tag_id == tag_id)):
        session.delete(waiting)
    session.flush()
    _write_inputs(session, tag_id, c)
    _queue_past(session, row, c, now)
    # What was calculated the old way from samples that are no longer kept cannot be redone.
    erase_samples(session, tag_id, before=row.history_from or now)
    audit_change(
        session,
        actor,
        entity="calculated_value",
        entity_id=tag_id,
        action="update",
        before=old,
        after=_audited(row, c),
    )
    return _view(session, tag_id, recalculated(session, actor, tag_id))


def remove_calculated(session: Session, actor: Actor, tag_id: int) -> None:
    """Remove the tag with all that was calculated. Like any tag, not while a version of a
    model or another calculated value uses it."""
    row = _locked(session, tag_id)
    before = _audited(row, load(session, [tag_id])[tag_id].calculation)
    remove_tag(session, actor, tag_id, calculated=True)
    audit_change(
        session,
        actor,
        entity="calculated_value",
        entity_id=tag_id,
        action="delete",
        before=before,
    )
    erase_samples(session, tag_id)


def _locked(session: Session, tag_id: int) -> CalculatedValue:
    """The row, with the worker kept out: what it calculated before this is either stored
    already or seen to be out of date."""
    row = session.scalars(
        select(CalculatedValue).where(CalculatedValue.tag_id == tag_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise CalculationError(f"Tag {tag_id} is not a calculated value")
    return row


def last_due(now: datetime, interval_s: int, grace_s: int) -> datetime:
    """The newest time T of the results with T + grace <= now."""
    seconds = int((now - timedelta(seconds=grace_s)).timestamp()) // interval_s * interval_s
    return datetime.fromtimestamp(seconds, tz=UTC)


def _tag_id(session: Session, name: str) -> int:
    tag = find_tag(session, CALCULATED_SOURCE, name)
    assert tag is not None
    return tag.id


def _free_role(session: Session, checked: _Checked) -> str | None:
    role = checked.formula.role
    return role if role in role_gaps(session, checked.asset.code) else None


def _write_inputs(session: Session, tag_id: int, c: Calculation) -> None:
    for key, tag in c.inputs.items():
        session.add(CalculatedInput(tag_id=tag_id, key=key, input_tag_id=tag.id))
    session.flush()


def _queue_past(session: Session, row: CalculatedValue, c: Calculation, now: datetime) -> None:
    row.learn_at = row.computed_until
    row.history_from = history_begin(session, c, now)
    if row.history_from is not None and row.history_from <= row.computed_until:
        session.add(
            CalculatedTodo(
                tag_id=row.tag_id,
                from_ts=row.history_from,
                until_ts=row.computed_until + _INSTANT,
            )
        )
        row.job_id = enqueue(session, CALCULATE_JOB, {"tag_ids": [row.tag_id]})
    session.flush()


def _audited(row: CalculatedValue, c: Calculation) -> dict[str, Any]:
    return {
        "formula": row.formula,
        "inputs": {key: tag.source_name for key, tag in sorted(c.inputs.items())},
        "constants": {k: _plain(v) for k, v in sorted(c.constants.items())},
    }


def _plain(value: Value) -> Any:
    return [list(p) for p in value] if isinstance(value, tuple) else value
