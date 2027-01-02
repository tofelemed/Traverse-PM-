"""The limits judged beside the model in a cycle (ISO 20816: a vibration is judged by its
magnitude as well as by its change).

- The zones of a tag, unless the equipment is known to stand: also while the model settles,
  lacks data, is outside its operating mode or has no such sensor. A machine that always ran
  rough is normal to its model, not to these, and at part load it may well run at its worst.
- In the settling time after a start, when the model is not scored: the DCS alarm limits of
  its sensors, and the band of its earlier starts (pmp.modelling.startup). What those starts
  did themselves at that time, such as an oil pressure that is still building up, is no alarm.

Pure: no database. The alert engine counts the persistence (pmp.alerting.evaluate_cycle).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from types import MappingProxyType

from pmp.alerting import LimitCheck, Source
from pmp.dataquality import Rule, SensorReading
from pmp.modelling import LoadedModel, RunningSignal, Settling
from pmp.registry import TagLimits

DEADBAND = 0.10  # under the lowest zone limit before it counts as cleared, as for the model
ALARM_DEADBAND = 0.01  # of the instrument range
SUSTAINED_S = 900  # how long a sensor must be outside its usual start-up range
FAILURE_SIGNAL = (21 - 4) / 16  # of the instrument range: 21 mA (NAMUR NE 43)


@dataclass(frozen=True)
class Watched:
    """The tags whose limits are judged with one model."""

    zones: tuple[TagLimits, ...] = ()
    alarms: tuple[TagLimits, ...] = ()

    @property
    def tag_ids(self) -> set[int]:
        return {t.tag_id for t in self.zones}


def watched(
    models: Sequence[LoadedModel],
    limits: Iterable[TagLimits],
    holding: Mapping[int, int] = MappingProxyType({}),
) -> dict[int, Watched]:
    """What to judge with each model, by version. `models`: all in service of the equipment,
    whether or not they are scored in this cycle. So a zoned tag always goes with the same one,
    or it would alert once for each: the one that holds its alert (`holding`: tag to model),
    else one that has it as a sensor, else one with an operating mode; of several, the one that
    is scored most often."""
    zones: dict[int, list[TagLimits]] = {m.version_id: [] for m in models}
    alarms: dict[int, list[TagLimits]] = {m.version_id: [] for m in models}
    by_asset: dict[int, list[LoadedModel]] = {}
    for m in sorted(models, key=lambda m: (m.cycle_s, m.model_id)):
        by_asset.setdefault(m.asset_id, []).append(m)
    for tag in limits:
        of_asset = by_asset.get(tag.asset_id, [])
        using = [m for m in of_asset if tag.tag_id in m.tag_ids.values()]
        if of_asset and (tag.zones.bc is not None or tag.zones.cd is not None):
            holder = [m for m in of_asset if m.model_id == holding.get(tag.tag_id)]
            best = [*holder, *using, *(m for m in of_asset if m.mode_filters), *of_asset][0]
            zones[best.version_id].append(tag)
        if tag.alarm_lo is not None or tag.alarm_hi is not None:
            for model in using:
                if model.settle_s:
                    alarms[model.version_id].append(tag)
    return {v: Watched(tuple(zones[v]), tuple(alarms[v])) for v in zones}


def stands(signals: Collection[RunningSignal], readings: Mapping[int, SensorReading]) -> bool:
    """Whether the signals of an equipment, from the filters of all its models, say that it
    stands. Those of its drive decide if there are any. A flatlined value tells too: the current
    of a stopped motor does not move. Without a value nothing is known, and it may run."""
    found = []
    for signal in [s for s in signals if s.drive] or signals:
        reading = readings.get(signal.tag_id)
        value = _value(reading, Rule.FLATLINE)
        if value is not None:
            found.append(abs(value) <= signal.level)
    return bool(found) and all(found)


def _value(reading: SensorReading | None, *also: Rule) -> float | None:
    """The value of a usable reading, or of one that only these rules set aside."""
    if reading is None or reading.value is None or not math.isfinite(reading.value):
        return None
    return reading.value if reading.state.usable or reading.state.rule in also else None


def zone_value(
    tag: TagLimits, reading: SensorReading | None, *, starting: bool = False
) -> float | None:
    """What the zones of a tag are judged by: the magnitude (ISO 20816).

    A value that does not move counts, as a steady machine sends it; that the transmitter may be
    frozen is for its data-quality status to say. So does one above the instrument range, as the
    top of it: the vibration is at least that high. From the failure signal of NAMUR NE 43 on it
    is the transmitter that failed. `starting`: see start_value."""
    told = (Rule.FLATLINE, Rule.SPIKE) if starting else (Rule.FLATLINE,)
    value = _value(reading, *told)
    if value is None and (above := _value(reading, Rule.OUT_OF_RANGE)) is not None:
        failed = tag.range_lo + FAILURE_SIGNAL * tag.span
        return tag.range_hi if tag.range_hi < above < failed else None
    return value


type Usual = tuple[float, float] | None


def check_zone(
    tag: TagLimits, value: float | None, usual: Usual = None, since: datetime | None = None
) -> LimitCheck:
    zones = tag.zones
    reached = usual[1] if usual else float("-inf")
    bc = zones.bc if zones.bc is not None and zones.bc > reached else None
    cd = zones.cd if zones.cd is not None and zones.cd > reached else None
    given = [limit for limit in (bc, cd) if limit is not None]
    if value is None or not given:
        return LimitCheck(tag.tag_id, Source.ZONE, since=since)
    level = 2 if cd is not None and value >= cd else 1 if bc is not None and value >= bc else 0
    return LimitCheck(
        tag.tag_id,
        Source.ZONE,
        level,
        clear=value < min(given) * (1 - DEADBAND),
        value=value,
        text=f"Zone {zones.zone(bc)}, above {bc:g} {tag.unit}" if bc is not None else "",
        alert_text=f"Zone D, above {cd:g} {tag.unit}" if cd is not None else "",
        since=since,
    )


def check_alarm(
    tag: TagLimits,
    value: float | None,
    usual: Usual,
    *,
    raises: bool,
    since: datetime | None = None,
) -> LimitCheck:
    low, high = usual or (float("inf"), float("-inf"))
    hi = tag.alarm_hi if tag.alarm_hi is not None and tag.alarm_hi > high else None
    lo = tag.alarm_lo if tag.alarm_lo is not None and tag.alarm_lo < low else None
    if value is None or (hi is None and lo is None):
        return LimitCheck(tag.tag_id, Source.ALARM, raises=raises, since=since)
    band = ALARM_DEADBAND * tag.span
    above, below = hi is not None and value >= hi, lo is not None and value <= lo
    limit = f"{hi if above else lo:g} {tag.unit}" if above or below else ""
    text = f"{'Above' if above else 'Below'} alarm limit {limit} during start-up" if limit else ""
    return LimitCheck(
        tag.tag_id,
        Source.ALARM,
        2 if above or below else 0,
        clear=(hi is None or value < hi - band) and (lo is None or value > lo + band),
        value=value,
        text=text,
        alert_text=text,
        raises=raises,
        since=since,
    )


def check_startup(
    tag_id: int,
    value: float | None,
    limits: tuple[float, float] | None,  # StartupBand.limits
    since: datetime | None = None,
) -> LimitCheck:
    if value is None or limits is None:
        return LimitCheck(tag_id, Source.STARTUP, since=since)
    above, below = value > limits[1], value < limits[0]
    return LimitCheck(
        tag_id,
        Source.STARTUP,
        int(above or below),
        clear=not (above or below),
        value=value,
        text=f"{'Above' if above else 'Below'} its usual start-up range",
        on_delay_s=SUSTAINED_S,
        since=since,
    )


def limit_checks(
    model: LoadedModel,
    tags: Watched,
    values: Mapping[int, float | None],  # of the usable readings
    zoned: Mapping[int, float | None],  # of the tags with zones: see zone_value
    cycle: datetime,
    settling: Settling | None,
    at_start: Mapping[int, float] = MappingProxyType({}),
) -> list[LimitCheck]:
    """The checks of a cycle in which the equipment runs, or may run. `at_start`: the values of its
    sensors at the start, for the start-up band."""
    band = model.startup if settling is not None else None
    since = settling.began if settling is not None else None
    elapsed = (cycle - since).total_seconds() if since is not None else 0.0
    names = {tag_id: name for name, tag_id in model.tag_ids.items()}

    def usual(tag_id: int) -> Usual:
        name = names.get(tag_id)
        return band.usual(name, elapsed) if band is not None and name is not None else None

    checks = [check_zone(t, zoned.get(t.tag_id), usual(t.tag_id), since) for t in tags.zones] + [
        # Once settled, the model judges; an alarm raised before lasts until the limit is met.
        check_alarm(
            t, values.get(t.tag_id), usual(t.tag_id), raises=settling is not None, since=since
        )
        for t in tags.alarms
    ]
    if band is not None and settling is not None and settling.from_standstill:
        ids = {name: model.tag_ids[name] for name in band.sensors if name in model.tag_ids}
        starts = {
            name: check_startup(
                tag_id, values.get(tag_id), band.limits(name, elapsed, at_start.get(tag_id)), since
            )
            for name, tag_id in ids.items()
        }
        # Started into a duty no earlier start had, such as part load: nothing to compare with.
        other_duty = any(starts[name].level for name in model.duty if name in starts)
        checks += [
            replace(check, level=None) if other_duty else check
            for name, check in starts.items()
            if name not in model.duty
        ]
    return checks


def zone_health(tags: Watched, values: Mapping[int, float | None], held: Collection[int]) -> float:
    """What the zones leave of Health, on its own scale: 50 at the limit of zone D, 75 at that
    of zone C where D has none. Only for the sensors whose alert a limit holds."""
    worst = 100.0
    for tag in tags.zones:
        value = values.get(tag.tag_id)
        if tag.tag_id not in held or value is None:
            continue
        reference = tag.zones.cd or 2.0 * (tag.zones.bc or 0.0)
        worst = min(worst, 100.0 * max(0.0, 1.0 - value / (2.0 * reference)))
    return worst
