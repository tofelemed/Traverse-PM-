"""Loading deployed models for scoring (ARC §8.2, §5.1): verify, load, cache.

`load_version` checks the artefact's SHA-256 before reading it and builds everything a
scoring cycle needs. `ModelCache` keeps each loaded version per worker process until its
model's status changes (deploy, pause, resume, retire, supersede), as ARC §8.2 requires.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pmp.core import EventBus
from pmp.modelling.algorithms.contract import Detector, DetectorError
from pmp.modelling.algorithms.registry import get_detector
from pmp.modelling.artefacts import ArtefactError, read_artefact, read_startup
from pmp.modelling.definitions import ModelError
from pmp.modelling.duty import DutyRange, duty_range, duty_sensors
from pmp.modelling.expressions import Expression, parse_expression
from pmp.modelling.lifecycle import ModelStatusChanged
from pmp.modelling.models import Model, ModelVersion
from pmp.modelling.scaling import ScaleError, SensorScale
from pmp.modelling.service import _version_view
from pmp.modelling.settling import last_outside, outside_mode
from pmp.modelling.startup import StartupBand, stands_still, standstill_cycles, stood_still
from pmp.registry import TagView, find_unit, get_asset_by_id, list_tags

_NS = 1_000_000_000
# A machine that idles still draws a quarter of its current, and a turning gear makes a few
# percent of its speed: a tenth of what a filter asks for lies between running and standing.
STANDS_BELOW = 0.10
# What only the drive of a machine has. A flow or a pressure can come from its neighbour.
_DRIVE = frozenset({"current", "power", "rotational_speed", "frequency"})


def _asset_id(session: Session, row: ModelVersion) -> int:
    return session.get_one(Model, row.model_id).asset_id


@dataclass(frozen=True)
class RunningSignal:
    """A tag of an operating-mode filter that also tells whether the machine stands: outside
    the mode it may just as well run at part load."""

    tag_id: int
    level: float  # it stands at or below this
    drive: bool  # it measures the drive, which tells better than anything else


def running_signals(
    filters: Iterable[Expression], tags: Mapping[str, TagView]
) -> tuple[RunningSignal, ...]:
    found = []
    for expression in filters:
        levels = {n: level for n, level in expression.levels.items() if n in tags}
        units = {n: find_unit(tags[n].unit) for n in levels}
        drive = {n for n, unit in units.items() if unit is not None and unit.quantity in _DRIVE}
        if drive and expression.has_alternatives:  # each of them counts as much as the drive
            drive = set(levels)
        found += [
            RunningSignal(tags[n].id, STANDS_BELOW * level, n in drive)
            for n, level in levels.items()
        ]
    return tuple(found)


@dataclass(frozen=True)
class Settling:
    """The settling time a cycle is in."""

    began: datetime  # the first cycle in the operating mode
    until: datetime  # the first cycle that is scored again
    from_standstill: bool = False  # a start the start-up band is for


@dataclass(frozen=True)
class LoadedModel:
    """A verified, loaded model version, ready to predict."""

    model_id: int
    version_id: int
    version: int
    detector: Detector
    sensors: tuple[str, ...]  # source names, in model order
    tag_ids: Mapping[str, int]
    required: frozenset[str]
    medians: Mapping[str, float]
    scales: Mapping[str, SensorScale]
    training_std: Mapping[str, float | None]  # None for artefacts written before 4.1
    mode_filters: tuple[str, ...]
    filter_tag_ids: Mapping[str, int]  # every tag the operating-mode filters name
    cycle_s: int
    sha256: str
    # Median and P90 of the model's estimate over training, per sensor; None for artefacts
    # written before they were stored.
    estimate_reference: Mapping[str, tuple[float, float] | None] = field(default_factory=dict)
    training_scatter: Mapping[str, float] = field(default_factory=dict)
    settle_s: int = 0  # cycles this soon after a start are not scored
    # The duty sensors' trained ranges: a cycle outside one is not scored.
    duty: Mapping[str, DutyRange] = field(default_factory=dict)
    asset_id: int = 0
    startup: StartupBand | None = None  # None: too few starts, or trained before it was learnt
    running: tuple[RunningSignal, ...] = ()  # of its filters

    @property
    def filters(self) -> list[Expression]:
        return [parse_expression(f) for f in self.mode_filters]

    def _settling_after(self, session: Session, stop: datetime, cycle: datetime) -> Settling:
        began = stop + timedelta(seconds=self.cycle_s)
        cold = (
            self.startup is not None
            and began <= cycle
            and stood_still(session, self.filters, self.filter_tag_ids, self.cycle_s, stop)
        )
        return Settling(began, stop + timedelta(seconds=self.settle_s), cold)

    def settling(self, session: Session, cycles: Sequence[datetime]) -> dict[datetime, Settling]:
        """The settling time each of `cycles` (oldest first) is in, as `settling_at` gives it for
        one; the others are scored."""
        if not self.settle_s or not self.mode_filters or not cycles:
            return {}
        before = standstill_cycles(self.cycle_s * _NS)
        at = np.array([int(c.timestamp()) for c in cycles], dtype=np.int64)
        first = int(at[0]) - (self.settle_s // self.cycle_s + before) * self.cycle_s
        grid = np.arange(first, int(at[-1]) + 1, self.cycle_s, dtype=np.int64)
        outside = outside_mode(session, self.filters, self.filter_tag_ids, grid * _NS)
        stops = np.maximum.accumulate(np.where(outside, np.arange(len(grid)), -1))
        found = {}
        for cycle, index in zip(cycles, ((at - first) // self.cycle_s).tolist(), strict=True):
            stop = int(stops[index])
            since = timedelta(seconds=(index - stop) * self.cycle_s)
            if stop < 0 or since.total_seconds() >= self.settle_s:
                continue
            found[cycle] = Settling(
                cycle - since + timedelta(seconds=self.cycle_s),
                cycle - since + timedelta(seconds=self.settle_s),
                self.startup is not None
                and stop < index
                and stands_still(int(outside[stop + 1 - before : stop + 1].sum()), before),
            )
        return found


def settling_at(
    session: Session, models: Iterable[LoadedModel], cycle: datetime
) -> dict[int, Settling]:
    """The settling time `cycle` is in, by version; the others are scored. The history of the
    operating mode is read once for all models with the same times."""
    alike: dict[tuple[int, int], list[LoadedModel]] = {}
    for model in models:
        if model.settle_s > 0 and model.mode_filters:
            alike.setdefault((model.cycle_s, model.settle_s), []).append(model)
    found = {}
    for times, group in alike.items():
        filters = [(m.filters, m.filter_tag_ids) for m in group]
        for model, stop in zip(group, last_outside(session, filters, cycle, *times), strict=True):
            if stop is not None:
                found[model.version_id] = model._settling_after(session, stop, cycle)
    return found


def _scales(
    scaling: Mapping[str, Any], order: tuple[str, ...]
) -> tuple[dict[str, float], dict[str, SensorScale]]:
    try:
        if tuple(scaling["sensor_order"]) != order:
            raise ArtefactError("Artefact sensor order differs from the version's sensors")
        sensors = scaling["sensors"]
        medians = {n: float(sensors[n]["median"]) for n in order}
        scales = {
            n: SensorScale(
                range=float(sensors[n]["range"]),
                sigma=float(sensors[n]["sigma"]),
                range_floored=bool(sensors[n]["range_floored"]),
                sigma_floored=bool(sensors[n]["sigma_floored"]),
            )
            for n in order
        }
    except (KeyError, TypeError, ValueError, ScaleError) as error:
        if isinstance(error, ArtefactError):
            raise
        raise ArtefactError(f"scaling.json is not valid: {error}") from None
    return medians, scales


def load_version(session: Session, version_id: int) -> LoadedModel:
    """Verify and load one trained version (Validated, Deployed, Paused or Superseded)."""
    row = session.get(ModelVersion, version_id)
    if row is None:
        raise ModelError(f"Model version {version_id} does not exist")
    if row.artefact_path is None or row.artefact_sha256 is None:
        raise ArtefactError(f"Version {row.version} is {row.status} and has no trained artefact")
    algorithm_dir, scaling, manifest = read_artefact(Path(row.artefact_path), row.artefact_sha256)
    view = _version_view(session, row)
    order = tuple(s.source_name for s in view.sensors)
    medians, scales = _scales(scaling, order)
    stds = {
        n: (float(v) if (v := scaling["sensors"][n].get("std")) is not None else None)
        for n in order
    }
    references: dict[str, tuple[float, float] | None] = {}
    scatter: dict[str, float] = {}
    for n in order:
        stats = scaling["sensors"][n]
        # A version trained before the scatter was stored: its residuals contain the noise.
        noise = stats.get("scatter")
        scatter[n] = float(stats["residual_sigma_raw"] if noise is None else noise)
        median, p90 = stats.get("estimate_median"), stats.get("estimate_p90")
        references[n] = None if median is None or p90 is None else (float(median), float(p90))
    asset = get_asset_by_id(session, _asset_id(session, row))
    asset_tags = {t.source_name: t for t in list_tags(session, asset.code)}
    filters = [parse_expression(f) for f in view.mode_filters]
    filter_names = sorted(set().union(*(f.names for f in filters)))
    try:
        detector = get_detector(str(manifest.get("algorithm", row.algorithm))).load(algorithm_dir)
    except DetectorError as error:
        raise ArtefactError(f"Cannot load the algorithm: {error}") from None
    return LoadedModel(
        model_id=row.model_id,
        version_id=row.id,
        version=row.version,
        detector=detector,
        sensors=order,
        tag_ids={s.source_name: s.tag_id for s in view.sensors},
        required=frozenset(s.source_name for s in view.sensors if s.required),
        medians=medians,
        scales=scales,
        training_std=stds,
        training_scatter=scatter,
        estimate_reference=references,
        mode_filters=view.mode_filters,
        filter_tag_ids={n: asset_tags[n].id for n in filter_names if n in asset_tags},
        cycle_s=int((row.params or {}).get("cycle_s", 60)),
        sha256=row.artefact_sha256,
        settle_s=int((row.params or {}).get("settle_s", 0)),
        duty={
            n: duty_range(
                float(scaling["sensors"][n]["p1"]),
                float(scaling["sensors"][n]["p99"]),
                scales[n].range,
            )
            for n in duty_sensors(row.params or {})
        },
        asset_id=asset.id,
        startup=read_startup(Path(row.artefact_path)),
        running=running_signals(filters, asset_tags),
    )


class ModelCache:
    """Loaded versions per worker process, dropped when their model's status changes."""

    def __init__(self, bus: EventBus | None = None) -> None:
        self._loaded: dict[int, LoadedModel] = {}
        self.loads = 0
        if bus is not None:
            bus.subscribe(ModelStatusChanged, self._on_change)

    def get(self, session: Session, version_id: int) -> LoadedModel:
        """ModelError for whatever is wrong with this version, such as a file that cannot be
        read: callers leave it out and go on with the others. A database error is none."""
        cached = self._loaded.get(version_id)
        if cached is None:
            try:
                cached = load_version(session, version_id)
            except (ModelError, SQLAlchemyError):
                raise
            except Exception as error:
                raise ArtefactError(f"{type(error).__name__}: {error}") from error
            self.loads += 1
            self._loaded[version_id] = cached
        return cached

    def forget_model(self, model_id: int) -> None:
        for version_id in [v for v, m in self._loaded.items() if m.model_id == model_id]:
            del self._loaded[version_id]

    def _on_change(self, event: ModelStatusChanged) -> None:
        self.forget_model(event.model_id)

    def __len__(self) -> int:
        return len(self._loaded)
