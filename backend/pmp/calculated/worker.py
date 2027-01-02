"""The worker's part of the calculated values: live, the past, and late samples.

Live. The scheduler calls `calculate_due` before it scores, in the same tick, so a cycle
finds the values of its own time. All values due are calculated from one reading of their
inputs; those made from another calculated value follow from a second. `computed_until` is
stored with the values, so a worker that stops and starts again goes on where it was.

The past. Whatever lies behind `computed_until` and is not calculated yet, or not any more,
is a period in `calculated_todo`: all of it after a value is added or changed, the gap after
an outage, the part a late sample belongs to. A job works it off in parts, the newest first;
each part is done when its period is taken off the list in the transaction that stored it,
so an interrupted job goes on with what is left.

Late samples. Ingestion tells of every write. What falls behind the time already calculated
is put on the list, in the transaction that stored the samples.

What is normal for the inputs is learnt from a week of running (LEARN_FROM). Until the machine
has run that long, they are judged by their instrument range alone. Then all there is goes on
the list, to be judged as what comes after it.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import Session

from pmp.calculated.domain import CalculationError
from pmp.calculated.models import CalculatedInput, CalculatedTodo, CalculatedValue
from pmp.calculated.series import (
    Outcome,
    combine,
    grid,
    held_from_readings,
    learn_references,
    moment,
    over,
)
from pmp.calculated.service import CALCULATE_JOB, Stored, history_begin, last_due, load
from pmp.core import (
    Database,
    JobStatus,
    TimeSeriesError,
    enqueue,
    get_job,
    report_progress,
)
from pmp.dataquality import read_sensors_over
from pmp.ingestion import (
    replace_samples,
    set_write_listener,
    source_graces,
    write_samples,
)
from pmp.registry import get_tags

logger = logging.getLogger(__name__)

CATCH_UP = timedelta(minutes=10)  # missed live values made up at once; a longer gap is a job
PART = timedelta(days=7)  # of the past, calculated and stored at a time
NEAR = timedelta(hours=1)
BASIS = timedelta(days=30)  # from which the normal range and spread of the inputs are taken
# Of running in it, before they are taken: seven days and nights, a weekend among them. A day at
# constant load makes the next change of load a spike.
LEARN_FROM = timedelta(days=7)
LEARN_EVERY = timedelta(days=1)  # at most, where the machine runs little
# Late samples come in groups, and a slow source sends nothing else: wait for the rest of them.
# Shorter than the wait before scoring makes up the same outage (pmp.scoring.recovery).
GATHER = timedelta(minutes=5)
RETRY = timedelta(minutes=10)  # after a job that failed for good
# How long a sample can matter after its time: to the value held and to the rules that look
# at the samples before (a spike, a flat line).
HOLD_INTERVALS = 10
HOLD_MIN = timedelta(minutes=10)
CLOCKS = timedelta(seconds=2)  # between the clocks of two servers
_INSTANT = timedelta(microseconds=1)
_ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)


# ---------------------------------------------------------------- live


def calculate_due(database: Database, now: datetime, default_grace_s: int) -> int:
    """Calculate every value whose time has come. Returns how many samples were stored."""
    with database.session() as session:
        waiting = session.execute(
            select(
                CalculatedValue.tag_id,
                CalculatedValue.computed_until,
                CalculatedValue.interval_s,
                CalculatedValue.grace_s,
            )
        ).all()
        due = [
            tag_id
            for tag_id, until, interval, grace in waiting
            if last_due(now, interval, grace) != until
        ]
        if not due:
            return 0
        values = load(session, due)
        graces = _graces(session, values, default_grace_s)
        todo = _todo_ids(session, due)
    first = [v for v in values.values() if not v.second]
    done, written = _calculate(database, first, graces, now, todo)
    # One whose input was not stored now (it changed meanwhile) waits for the next tick.
    missed = {v.tag_id for v in first} - done
    second = [v for v in values.values() if v.second and not missed & set(v.calculation.tag_ids)]
    written += _calculate(database, second, graces, now, todo)[1]
    with database.session() as session:
        queue_past(session, now)
    return written


def _graces(session: Session, values: Mapping[int, Stored], default_grace_s: int) -> dict[int, int]:
    """Each value waits for the slowest source among its inputs (ARC §5.1), and for the
    values it is made from."""
    sources = source_graces(session)
    kept = calculated_graces(session)
    out: dict[int, int] = {}
    for tag_id, value in sorted(values.items(), key=lambda v: v[1].second):
        waits = [default_grace_s]
        for tag in value.calculation.inputs.values():
            if tag.calculated:
                waits.append(out.get(tag.id, kept.get(tag.id, default_grace_s)))
            else:
                waits.append(sources.get(tag.source, default_grace_s))
        out[tag_id] = max(waits)
    return out


def _start(value: Stored, end: datetime) -> datetime:
    """What was calculated before, or as far back as is made up at once: a longer gap is left
    to the job. If the clock was ahead the value goes on from here."""
    interval = timedelta(seconds=value.calculation.interval_s)
    if value.computed_until > end + interval:
        return end - interval
    return max(value.computed_until, end - max(CATCH_UP, interval))


def _calculate(
    database: Database,
    group: Sequence[Stored],
    graces: Mapping[int, int],
    now: datetime,
    todo: Mapping[int, list[int]],
) -> tuple[set[int], int]:
    """The values that were stored up to now, and how many samples that was."""
    if not group:
        return set(), 0
    ends = {v.tag_id: last_due(now, v.calculation.interval_s, graces[v.tag_id]) for v in group}
    starts = {v.tag_id: _start(v, ends[v.tag_id]) for v in group}
    times = {
        v.tag_id: grid(
            starts[v.tag_id] + _INSTANT, ends[v.tag_id] + _INSTANT, v.calculation.interval_s
        )
        for v in group
    }
    moments = sorted({int(t) for own in times.values() for t in own})
    outcomes: dict[int, Outcome] = {}
    with database.session() as session:
        # Of two values with the same input, the one that has learnt what is normal for it.
        by_learnt = sorted(group, key=lambda v: v.learn_at is None, reverse=True)
        references = {t: r for v in by_learnt for t, r in v.calculation.references.items()}
        tag_ids = {t for v in group for t in v.calculation.tag_ids}
        readings = [
            reading
            for _, reading in read_sensors_over(
                session, [moment(t) for t in moments], tag_ids, references=references
            )
        ]
    position = {t: i for i, t in enumerate(moments)}
    for v in group:
        own = times[v.tag_id]
        try:
            held = held_from_readings(
                [readings[position[int(t)]] for t in own], v.calculation.tag_ids
            )
            outcomes[v.tag_id] = combine(v.calculation, held, own)
        except Exception:  # one value that cannot be calculated must not hold up the others
            logger.exception("Calculated value %s failed; it has no value now", v.tag_id)
    return _store(database, group, outcomes, starts, ends, graces, todo)


def _store(
    database: Database,
    group: Sequence[Stored],
    outcomes: Mapping[int, Outcome],
    starts: Mapping[int, datetime],
    ends: Mapping[int, datetime],
    graces: Mapping[int, int],
    todo: Mapping[int, list[int]],
) -> tuple[set[int], int]:
    """Store what was calculated, unless the set-up changed meanwhile: then it is calculated
    again at the next tick, in the new way."""
    with database.session() as session:
        locked = session.scalars(
            select(CalculatedValue)
            .where(CalculatedValue.tag_id.in_([v.tag_id for v in group]))
            .order_by(CalculatedValue.tag_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        ).all()
        known = {v.tag_id: v for v in group}
        current = [
            row
            for row in locked
            if (row.revision, row.computed_until)
            == (known[row.tag_id].revision, known[row.tag_id].computed_until)
        ]
        rows = [
            sample
            for row in current
            if row.tag_id in outcomes
            for sample in outcomes[row.tag_id].rows(row.tag_id)
        ]
        write_samples(session, rows, announce=False)
        listed: dict[int, list[CalculatedTodo]] = defaultdict(list)
        for period in _rows(session, [i for row in current for i in todo.get(row.tag_id, [])]):
            listed[period.tag_id].append(period)
        reached: dict[tuple[datetime, int], list[int]] = {}
        for row in current:
            start, end = starts[row.tag_id], ends[row.tag_id]
            _add_todo(session, row.tag_id, row.computed_until + _INSTANT, start + _INSTANT)
            if start < end:
                _take_off(session, listed[row.tag_id], start + _INSTANT, end + _INSTANT)
            reached.setdefault((end, graces[row.tag_id]), []).append(row.tag_id)
        for (end, grace), tag_ids in reached.items():  # nearly always one statement for all
            session.execute(
                update(CalculatedValue)
                .where(CalculatedValue.tag_id.in_(tag_ids))
                .values(computed_until=end, grace_s=grace)
            )
    return {row.tag_id for row in current}, len(rows)


def calculated_graces(session: Session) -> dict[int, int]:
    """How long after its time each calculated tag is calculated. Scoring waits at least as
    long for a model that uses one."""
    rows = session.execute(select(CalculatedValue.tag_id, CalculatedValue.grace_s)).all()
    return {r.tag_id: r.grace_s for r in rows}


# ---------------------------------------------------------------- the list of periods


def _todo_ids(session: Session, tag_ids: Sequence[int]) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for tag_id, todo_id in session.execute(
        select(CalculatedTodo.tag_id, CalculatedTodo.id).where(CalculatedTodo.tag_id.in_(tag_ids))
    ):
        out.setdefault(tag_id, []).append(todo_id)
    return out


def _add_todo(session: Session, tag_id: int, start: datetime, end: datetime) -> None:
    """Nothing when the period is empty."""
    if start < end:
        session.add(CalculatedTodo(tag_id=tag_id, from_ts=start, until_ts=end))


def _rows(session: Session, ids: Sequence[int]) -> Sequence[CalculatedTodo]:
    """These periods, as far as they are still listed. One listed since they were read is
    not among them: it may come from a sample the calculation has not seen."""
    if not ids:
        return []
    return session.scalars(select(CalculatedTodo).where(CalculatedTodo.id.in_(ids))).all()


def _take_off(
    session: Session, rows: Sequence[CalculatedTodo], start: datetime, end: datetime
) -> None:
    """Take [start, end) off these periods."""
    for row in rows:
        if row.until_ts <= start or row.from_ts >= end:
            continue
        _add_todo(session, row.tag_id, row.from_ts, start)
        _add_todo(session, row.tag_id, end, row.until_ts)
        session.delete(row)


def queue_past(session: Session, now: datetime) -> int | None:
    """A job for the periods nobody works on yet, and for what is to be learnt. Returns its id."""
    pending = session.scalars(
        select(CalculatedValue)
        .where(
            or_(
                CalculatedValue.learn_at <= CalculatedValue.computed_until,
                select(CalculatedTodo.id)
                .where(
                    CalculatedTodo.tag_id == CalculatedValue.tag_id,
                    CalculatedTodo.from_ts <= CalculatedValue.computed_until,
                )
                .exists(),
            )
        )
        .order_by(CalculatedValue.tag_id)
    ).all()
    jobs = {i: get_job(session, i) for i in {r.job_id for r in pending} if i is not None}
    free = []
    for row in pending:
        job = jobs.get(row.job_id) if row.job_id is not None else None
        if job is not None and job.status in _ACTIVE:
            continue
        failed = job is not None and job.status is JobStatus.FAILED
        if failed and job and job.finished_at and now - job.finished_at < RETRY:
            continue
        free.append(row)
    if not free:
        return None
    job_id = enqueue(session, CALCULATE_JOB, {"tag_ids": [r.tag_id for r in free]}, delay=GATHER)
    for row in free:
        row.job_id = job_id
    return job_id


# ---------------------------------------------------------------- late samples


def note_written(session: Session, spans: Mapping[int, tuple[datetime, datetime]]) -> None:
    """List the periods for which calculated values are out of date, now that samples of
    their inputs were written from one time to another: one for each value."""
    used = session.execute(
        select(
            CalculatedInput.tag_id,
            CalculatedInput.input_tag_id,
            CalculatedValue.computed_until,
            CalculatedValue.interval_s,
            CalculatedValue.grace_s,
        )
        .join(CalculatedValue, CalculatedValue.tag_id == CalculatedInput.tag_id)
        .where(CalculatedInput.input_tag_id == func.any(list(spans)))
    ).all()
    if not used:
        return
    now = datetime.now(UTC) + CLOCKS
    holds = {t.id: _hold(t.interval_s) for t in get_tags(session, {u.input_tag_id for u in used})}
    periods: dict[int, tuple[datetime, datetime]] = {}
    for tag_id, input_id, until, interval, grace in used:
        low, high = spans[input_id]
        # Being calculated at this moment, perhaps without these samples, counts as done. What
        # comes after it finds them there.
        done = max(until, last_due(now, interval, grace)) + _INSTANT
        if low < done:
            start, end = periods.get(tag_id, (low, low))
            periods[tag_id] = min(start, low), max(end, min(high + holds[input_id], done))
    for tag_id, (start, end) in periods.items():
        _add_todo(session, tag_id, start, end)


def _hold(interval_s: int) -> timedelta:
    return max(HOLD_MIN, HOLD_INTERVALS * timedelta(seconds=interval_s))


def install() -> None:
    set_write_listener(note_written)


# ---------------------------------------------------------------- the past


def calculate_past(
    database: Database, tag_id: int, progress: Callable[[float], None] = lambda _: None
) -> tuple[int, list[int]]:
    """Work off the periods listed for one value, the newest first. Returns how many samples
    were stored and the values that are made from it, whose periods are listed now."""
    written, total, tried = 0, timedelta(), False
    made: set[int] = set()
    while True:
        with database.session() as session:
            stored = load(session, [tag_id]).get(tag_id)
            listed = _listed(session, stored)
        if stored is None:
            return written, sorted(made)
        left = _length(listed)
        if not tried and _may_learn(stored, left):
            tried = True
            _learn(database, stored, max((u for _, _, u in listed), default=stored.computed_until))
            continue
        if not listed:
            return written, sorted(made)
        total = max(total, left)
        progress(100 * (1 - left / total))
        start, end = _newest(listed)
        start = max(start, _part_start(end))
        c = stored.calculation
        with database.session() as session:
            outcome = over(session, c, grid(start, end, c.interval_s))
        with database.session() as session:
            row = session.scalars(
                select(CalculatedValue)
                .where(CalculatedValue.tag_id == tag_id)
                .with_for_update(key_share=True, read=True)
            ).one_or_none()
            if row is None or row.revision != stored.revision:
                continue  # changed meanwhile: start again with what is listed now
            samples = outcome.rows(tag_id)
            replace_samples(session, tag_id, start, end, samples)
            _take_off(session, _rows(session, [i for i, _, _ in listed]), start, end)
            written += len(samples)
            made |= _list_made_from(session, tag_id, c.interval_s, start, end)


def _part_start(end: datetime) -> datetime:
    """A part starts on the hour, so that no hour of the roll-up is done twice."""
    return (end - PART).replace(minute=0, second=0, microsecond=0)


def _listed(session: Session, stored: Stored | None) -> list[tuple[int, datetime, datetime]]:
    """The periods up to where live calculation is; what lies beyond it does itself."""
    if stored is None:
        return []
    limit = stored.computed_until + _INSTANT
    rows = session.scalars(
        select(CalculatedTodo).where(
            CalculatedTodo.tag_id == stored.tag_id, CalculatedTodo.from_ts < limit
        )
    ).all()
    return [(r.id, r.from_ts, min(r.until_ts, limit)) for r in rows]


def _length(listed: Sequence[tuple[int, datetime, datetime]]) -> timedelta:
    """Of the periods together, overlaps once."""
    length, reached = timedelta(), datetime.min.replace(tzinfo=UTC)
    for _, start, end in sorted(listed, key=lambda p: p[1]):
        length += max(timedelta(), end - max(start, reached))
        reached = max(reached, end)
    return length


def _newest(listed: Sequence[tuple[int, datetime, datetime]]) -> tuple[datetime, datetime]:
    """The last of the periods, with those less than NEAR before it: an hour more in one round
    costs less than another round."""
    by_end = sorted(((since, until) for _, since, until in listed), key=lambda p: p[1])
    start, end = by_end.pop()
    for since, until in reversed(by_end):
        if start - until > NEAR:
            break
        start = min(start, since)
    return start, end


def _may_learn(stored: Stored, left: timedelta) -> bool:
    """When it is time to, and when there is history that was not there before."""
    return stored.learn_at is not None and (
        stored.learn_at <= stored.computed_until or left >= LEARN_EVERY
    )


def _learn(database: Database, stored: Stored, end: datetime) -> None:
    """Keep the normal range and spread of the inputs, once the machine has run long enough to
    show them, and list all there is, so that it is judged by them."""
    c = stored.calculation
    with database.session() as session:
        learnt = learn_references(session, c, end - BASIS, end, least=LEARN_FROM)
        begin = history_begin(session, c, stored.computed_until)
    with database.session() as session:
        row = session.scalars(
            select(CalculatedValue)
            .where(CalculatedValue.tag_id == stored.tag_id)
            .with_for_update(key_share=True)
        ).one_or_none()
        if row is None or row.revision != stored.revision:
            return
        if learnt.running < LEARN_FROM or not set(c.tag_ids) <= learnt.references.keys():
            row.learn_at = row.computed_until + max(LEARN_EVERY, LEARN_FROM - learnt.running)
            return
        for own in session.scalars(
            select(CalculatedInput).where(CalculatedInput.tag_id == stored.tag_id)
        ):
            reference = learnt.references[own.input_tag_id]
            own.normal_range = reference.range
            own.normal_std = reference.std
            own.normal_scatter = reference.scatter
        row.learn_at = None
        row.revision += 1  # what is calculated at this moment was judged without it
        if begin is not None:
            _add_todo(session, stored.tag_id, begin, row.computed_until + _INSTANT)


def _list_made_from(
    session: Session, tag_id: int, interval_s: int, start: datetime, end: datetime
) -> set[int]:
    made = session.scalars(
        select(CalculatedInput.tag_id).where(CalculatedInput.input_tag_id == tag_id)
    ).all()
    for other in made:
        _add_todo(session, other, start, end + _hold(interval_s))
    return set(made)


def make_past_handler(
    database: Database,
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The worker's handler. Payload: {"tag_ids": [...]}."""

    def handle(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        waiting = [int(t) for t in payload["tag_ids"]]
        done = written = 0
        failed: dict[int, Exception] = {}
        while waiting:
            tag_id = waiting.pop(0)

            def progress(percent: float, before: int = done, of: int = len(waiting) + 1) -> None:
                report_progress((100 * before + percent) / (before + of))

            try:
                count, made = calculate_past(database, tag_id, progress)
            except (TimeSeriesError, OperationalError, InterfaceError):
                raise  # no value is at fault, and the next would fail as well
            except Exception as error:  # one value must not hold up the others
                logger.exception("The past of calculated value %s failed", tag_id)
                failed[tag_id] = error
                count, made = 0, []
            waiting = [t for t in waiting if t not in made] + made
            written += count
            done += 1
        if failed:
            first, why = next(iter(failed.items()))
            raise CalculationError(
                f"{len(failed)} of {done} values could not be calculated; tag {first}: {why}"
            ) from why
        return {"samples": written}

    return handle
