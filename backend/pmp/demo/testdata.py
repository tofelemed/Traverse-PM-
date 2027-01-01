"""Realistic test data for the two equipment groups PMP is developed for (plan step 2).

    pump rig        measured data of a real pump test rig with seeded faults, the public
                    Skoltech Anomaly Benchmark. Downloaded on request, never shipped: its
                    licence is GPL-3.0. Every file is checked against skab.json.
    control loops   simulated valves and loops (pmp.demo.loops), as history or as the live
                    messages of the Traverse OT gateway
    valves          simulated control valves with slow faults (pmp.demo.valves): a value a
                    minute and hourly loop results, for models of the valve's behaviour
    machines        simulated pumps, compressors and a boiler (pmp.demo.machines), a value a
                    minute; the ten standard ones as history or live like the loops

Each comes with an event file in the format `pmp evaluate` reads: what was wrong, and when.
The equipment sits under its own site TEST and its own sources, apart from plant data.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import batched
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from paho.mqtt import client as mqtt
from sqlalchemy.orm import Session

from pmp.content import ItemKey, standard_content
from pmp.content import Kind as ContentKind
from pmp.core import Actor, Database
from pmp.dataquality import RuleScope, save_rule_set
from pmp.demo.events import Event
from pmp.demo.loopresults import SITE, loop_messages, valve_links
from pmp.demo.loops import DESCRIPTION, ITEMS, LOOPS, Loop, LoopSimulator
from pmp.demo.machines import (
    FLEET,
    SIGNALS,
    Kind,
    Machine,
    machine_events,
    machine_frames,
)
from pmp.demo.valves import (
    ITEMS as VALVE_ITEMS,
)
from pmp.demo.valves import (
    RESULTS,
    UNITS,
    Valve,
    valve_events,
    valve_frames,
)
from pmp.ingestion import (
    BackfillOptions,
    BackfillReport,
    BrokerConfig,
    Layout,
    OverlapMode,
    make_client,
    run_backfill,
)
from pmp.loops import handle_message, set_links
from pmp.modelling import (
    ModelDefinition,
    Period,
    SensorChoice,
    definition_from_dict,
    resolve_roles,
    save_draft,
)
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    TagSpec,
    get_asset,
    list_sources,
    list_tags,
    register_source,
    upsert_asset,
    upsert_tag,
)

RIG_SOURCE, LOOP_SOURCE, MACHINE_SOURCE = "TEST-RIG", "TEST-LOOPS", "TEST-MACHINES"
VALVE_SOURCE = "TEST-VALVES"
# A loop result is calculated, not measured: a jump from one hour to the next is a finding
# and not a spike of an instrument.
MAY_JUMP = 1000.0  # the largest limit the rule accepts, in % of the range
TEST_SOURCES = frozenset({RIG_SOURCE, LOOP_SOURCE, MACHINE_SOURCE, VALVE_SOURCE})
RIG_ASSET = "TEST-P-1"
RUN_GAP = timedelta(minutes=10)  # between two experiments put one after the other
REPEAT_S = 60  # an unchanged value is sent again after this (gateway ICD §3.1)
FAULT_FROM, FAULT_FULL = 0.4, 0.9  # when simulated faults begin and are full, of the period
MAX_RUN_BYTES = 20_000_000
MANIFEST = Path(__file__).parent / "skab.json"
_ROLE_OF_ITEM = {
    "PV": "process_value",
    "SP": "set_point",
    "OP": "controller_output",
    "MODE": "controller_mode",
    "VP": "valve_travel",
}
_ROLE_OF_VALVE_ITEM = {
    **_ROLE_OF_ITEM,
    "PS": "supply_pressure",
    "RMSE": "control_error",
    "TRAVEL": "demand_travel",
    "REVERSALS": "demand_reversals",
    "REGULARITY": "oscillation_regularity",
    "STICTION": "stiction_index",
}


class DataSetError(Exception):
    """The test data cannot be fetched or is not what was expected."""


@dataclass(frozen=True)
class RigTag:
    column: str  # in the benchmark's files
    name: str
    description: str
    unit: str
    lo: float
    hi: float
    role: str | None = None


RIG_TAGS = (
    RigTag("Accelerometer1RMS", "P1.VIB1", "Vibration, sensor 1 (RMS)", "g", 0, 2),
    RigTag("Accelerometer2RMS", "P1.VIB2", "Vibration, sensor 2 (RMS)", "g", 0, 2),
    RigTag("Current", "P1.CURRENT", "Motor current", "A", 0, 10, "motor_current"),
    RigTag("Pressure", "P1.PRESS", "Pressure after the pump", "barg", -5, 5, "discharge_pressure"),
    RigTag("Temperature", "P1.MOTORTEMP", "Motor body temperature", "°C", 0, 150),
    RigTag("Thermocouple", "P1.FLUIDTEMP", "Fluid temperature", "°C", 0, 100),
    RigTag("Voltage", "P1.VOLTAGE", "Motor voltage", "V", 0, 400),
    RigTag("Volume Flow RateRMS", "P1.FLOW", "Circulation flow (RMS)", "L/min", 0, 150, "flow"),
)


@dataclass(frozen=True)
class Loaded:
    report: BackfillReport
    events: list[Event]


# --- registry ------------------------------------------------------------------------------


def valve_code(loop: Loop) -> str:
    """The valve of FIC1001 is TEST-FV-1001: the loop's variable, then V (ISA-5.1)."""
    return f"TEST-{loop.device[0]}V-{loop.device.lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}"


def register_machines(session: Session, actor: Actor, fleet: Sequence[Machine]) -> None:
    """The test site and these machines. Nothing there tells which of them has a fault."""
    _register_site(session, actor)
    for machine in fleet:
        name = NAME_OF_KIND[machine.kind]
        upsert_asset(
            session,
            actor,
            AssetSpec(
                machine.asset,
                f"Simulated {name} {machine.code}",
                AssetLevel.EQUIPMENT,
                "TEST",
                Criticality.C,
                machine.kind.value,
            ),
        )
        for x in machine.signals:
            tag = f"{machine.device(x)}.PV"
            spec = TagSpec(
                MACHINE_SOURCE, tag, machine.asset, x.unit, 0, x.hi, 60, f"{machine.code} {x.name}"
            )
            upsert_tag(session, actor, spec, role_code=x.role)


def register_valves(session: Session, actor: Actor, fleet: Sequence[Valve]) -> None:
    """The test site and these valves. Nothing there tells which of them has a fault."""
    _register_site(session, actor)
    for valve in fleet:
        upsert_asset(
            session,
            actor,
            AssetSpec(
                valve.asset,
                f"Simulated valve {valve.device}",
                AssetLevel.EQUIPMENT,
                "TEST",
                Criticality.C,
                "control_valve",
            ),
        )
        for item in (*VALVE_ITEMS, *RESULTS):
            unit, lo, hi, name = UNITS[item]
            spec = TagSpec(
                VALVE_SOURCE,
                valve.tag(item),
                valve.asset,
                unit,
                lo,
                hi,
                3600 if item in RESULTS else 60,
                f"{valve.device} {name}",
            )
            upsert_tag(session, actor, spec, role_code=_ROLE_OF_VALVE_ITEM.get(item))
        for tag in list_tags(session, valve.asset):
            if tag.source_name in {valve.tag(x) for x in RESULTS}:
                save_rule_set(session, actor, RuleScope.tag(tag.id), {"spike_pct": MAY_JUMP})


def _register_site(session: Session, actor: Actor) -> None:
    known = {s.code for s in list_sources(session)}
    for code, name in (
        (RIG_SOURCE, "Pump rig data"),
        (LOOP_SOURCE, "Simulated loops"),
        (MACHINE_SOURCE, "Simulated machines"),
        (VALVE_SOURCE, "Simulated valves"),
    ):
        if code not in known:
            register_source(session, actor, code=code, name=f"Test data: {name}")
    upsert_asset(
        session, actor, AssetSpec("TEST", "Test data", AssetLevel.SITE, description="Not a plant")
    )


def register(session: Session, actor: Actor) -> None:
    """The test site with the pump rig, the loops and their tags. Harmless to repeat."""
    _register_site(session, actor)
    equipment = AssetLevel.EQUIPMENT
    upsert_asset(
        session,
        actor,
        AssetSpec(RIG_ASSET, "Test rig pump", equipment, "TEST", Criticality.C, "centrifugal_pump"),
    )
    for t in RIG_TAGS:
        spec = TagSpec(RIG_SOURCE, t.name, RIG_ASSET, t.unit, t.lo, t.hi, 1, t.description)
        upsert_tag(session, actor, spec, role_code=t.role)
    for loop in LOOPS:
        valve = valve_code(loop)
        name = f"{loop.description} valve"
        upsert_asset(
            session,
            actor,
            AssetSpec(valve, name, equipment, "TEST", Criticality.C, "control_valve"),
        )
        for item in ITEMS:
            unit, lo, hi = {
                "PV": (loop.unit, loop.lo, loop.hi),
                "SP": (loop.unit, loop.lo, loop.hi),
            }.get(item, ("count", 0.0, 10.0) if item == "MODE" else ("%", 0.0, 100.0))
            spec = TagSpec(
                LOOP_SOURCE,
                f"{loop.device}.{item}",
                valve,
                unit,
                lo,
                hi,
                REPEAT_S if item in ("SP", "MODE") else 1,
                f"{loop.description}, {item}",
            )
            upsert_tag(session, actor, spec, role_code=_ROLE_OF_ITEM.get(item))


# --- pump rig ------------------------------------------------------------------------------


@cache
def manifest() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(MANIFEST.read_text(encoding="utf-8"))
    return data


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return bytes(response.read(MAX_RUN_BYTES))


def fetch_rig(directory: Path, download: Callable[[str], bytes] = _download) -> list[Path]:
    """The benchmark's files, from the directory where they are already, else from GitHub at
    the pinned commit. On a server without internet access, copy the repository's `data`
    folder into the directory first."""
    about = manifest()
    base = about["repository"].replace("https://github.com", "https://raw.githubusercontent.com")
    paths = []
    for run in about["runs"]:
        path = directory / run["path"]
        content = path.read_bytes() if path.exists() else None
        if content is None:
            try:
                content = download(f"{base}/{about['commit']}/{run['path']}")
            except (urllib.error.URLError, OSError) as error:
                raise DataSetError(f"Cannot download {run['path']}: {error}") from None
        if hashlib.sha256(content).hexdigest() != run["sha256"]:
            raise DataSetError(f"{path} is not the expected file (its SHA-256 differs)")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        paths.append(path)
    return paths


def rig_history(directory: Path, end: datetime) -> tuple[pd.DataFrame, list[Event]]:
    """The experiments one after the other, moved so that the last finishes at `end`. Within
    an experiment the spacing of the samples is as measured."""
    frames, spans, cursor = [], [], timedelta()
    for run in manifest()["runs"]:
        raw = pd.read_csv(directory / run["path"], sep=";")
        times = pd.to_datetime(raw["datetime"])
        offsets = times - times.iloc[0] + cursor
        faulty = offsets[raw["anomaly"] > 0] if "anomaly" in raw else offsets[:0]
        if len(faulty):
            spans.append((faulty.iloc[0], faulty.iloc[-1], f"{run['fault']} [{run['path']}]"))
        for tag in RIG_TAGS:
            frames.append(
                pd.DataFrame({"offset": offsets, "tag": tag.name, "value": raw[tag.column]})
            )
        cursor = offsets.iloc[-1].to_pytimedelta() + RUN_GAP
    start = end - (cursor - RUN_GAP)
    data = pd.concat(frames, ignore_index=True)
    data["ts"] = pd.Timestamp(start) + data["offset"]
    data["quality"] = "Good"
    events = [
        Event(RIG_ASSET, start + a.to_pytimedelta(), start + b.to_pytimedelta(), text)
        for a, b, text in spans
    ]
    return data[["ts", "tag", "value", "quality"]], events


def load_rig(database: Database, directory: Path, end: datetime) -> Loaded:
    frame, events = rig_history(directory, end)
    return Loaded(_load(database, RIG_SOURCE, [frame]), events)


# --- control loops -------------------------------------------------------------------------


def _simulators(start: datetime, end: datetime, seed: int) -> list[LoopSimulator]:
    period = end - start
    return [
        LoopSimulator(loop, start, start + FAULT_FROM * period, start + FAULT_FULL * period, seed)
        for loop in LOOPS
    ]


class _OnChange:
    """The gateway's rule: a value is sent when it changes, or after a minute without."""

    def __init__(self) -> None:
        self._sent: dict[str, tuple[float, datetime]] = {}

    def due(self, tag: str, value: float, now: datetime) -> bool:
        last = self._sent.get(tag)
        if last and last[0] == value and (now - last[1]).total_seconds() < REPEAT_S:
            return False
        self._sent[tag] = (value, now)
        return True


def loop_history(start: datetime, end: datetime, seed: int) -> Iterator[pd.DataFrame]:
    """One frame per loop, one row per value the gateway would have sent."""
    for sim in _simulators(start, end, seed):
        changes = _OnChange()
        rows = []
        while sim.now < end - timedelta(seconds=1):
            values = sim.step()
            for item, value in values.items():
                tag = f"{sim.loop.device}.{item}"
                if changes.due(tag, value, sim.now):
                    rows.append((sim.now, tag, value, "Good"))
        yield pd.DataFrame(rows, columns=["ts", "tag", "value", "quality"])


def loop_events(start: datetime, end: datetime) -> list[Event]:
    begin = start + FAULT_FROM * (end - start)
    return [
        Event(valve_code(loop), begin, end, DESCRIPTION[loop.fault])
        for loop in LOOPS
        if loop.fault in DESCRIPTION
    ]


def load_loops(database: Database, end: datetime, days: float, seed: int) -> Loaded:
    start = end - timedelta(days=days)
    return Loaded(
        _load(database, LOOP_SOURCE, loop_history(start, end, seed)), loop_events(start, end)
    )


def gateway_message(loop: Loop, item: str, value: float, ts: datetime) -> tuple[str, bytes]:
    """One value of a loop as the Traverse OT gateway publishes it (gateway ICD §3.1)."""
    unit = loop.unit if item in ("PV", "SP") else "" if item == "MODE" else "%"
    return _message(LOOP_SOURCE, loop.line, loop.device, item, unit, value, "GOOD", ts)


def _message(
    site: str,
    line: str,
    device: str,
    item: str,
    unit: str,
    value: float,
    quality: str,
    ts: datetime,
) -> tuple[str, bytes]:
    stamp = ts.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    body = {
        "value": value,
        "unit": unit,
        "quality": quality,
        "ts": stamp,
        "source": "simulator",
        "seq": 0,
        "device": device,
        "area": "FCS01",
        "line": line,
        "site": site,
        "equipment": device,
        "item": item,
    }
    topic = f"OT/{site}/FCS01/{line}/{device}/PIDParams/{item}"
    return topic, json.dumps(body, ensure_ascii=False).encode()


type Tick = tuple[datetime, list[tuple[str, bytes]]]


def _loop_ticks(start: datetime, seed: int) -> Iterator[Tick]:
    """Every loop once a second, with its fault present from the start."""
    sims = [
        LoopSimulator(x, start, start - timedelta(days=1), start - timedelta(hours=1), seed)
        for x in LOOPS
    ]
    changes = _OnChange()
    while True:
        messages = [
            gateway_message(sim.loop, item, value, sim.now)
            for sim in sims
            for item, value in sim.step().items()
            if changes.due(f"{sim.loop.device}.{item}", value, sim.now)
        ]
        yield sims[0].now, messages


def _machine_ticks(start: datetime, seed: int) -> Iterator[Tick]:
    """Every machine once a minute. `start` lies 20 days into a period of 30, so the first
    faults are under way and others follow; it ends after 10 days."""
    begin = start - timedelta(days=20)
    period = begin, begin + timedelta(days=30)
    devices = {f"{m.device(x)}.PV": (m.device(x), x) for m in FLEET for x in m.signals}
    data = pd.concat(
        [f[f["ts"] >= pd.Timestamp(start)] for f in machine_frames(FLEET, *period, seed)]
    )
    for ts, rows in data.groupby("ts", sort=True):
        now = pd.Timestamp(str(ts)).to_pydatetime()
        yield (
            now,
            [
                _message(
                    MACHINE_SOURCE,
                    devices[tag][1].line,
                    devices[tag][0],
                    "PV",
                    devices[tag][1].unit,
                    value,
                    quality.upper(),
                    now,
                )
                for tag, value, quality in zip(
                    rows["tag"], rows["value"].tolist(), rows["quality"], strict=True
                )
            ],
        )


def publish_loops(
    config: BrokerConfig,
    *,
    seconds: int | None,
    seed: int,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Play the gateway live with the loops. Returns the number of messages."""
    start = clock().replace(microsecond=0)
    return _publish(config, _loop_ticks(start, seed), start, seconds, clock, sleep)


def publish_machines(
    config: BrokerConfig,
    *,
    seconds: int | None,
    seed: int,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """The same with the machines, starting with the values of the present minute."""
    start = clock().replace(second=0, microsecond=0)
    return _publish(config, _machine_ticks(start, seed), clock(), seconds, clock, sleep)


def _publish(
    config: BrokerConfig,
    ticks: Iterator[Tick],
    start: datetime,
    seconds: int | None,
    clock: Callable[[], datetime],
    sleep: Callable[[float], None],
) -> int:
    """Send each tick when its time has come, for `seconds` from `start`. Nothing is
    retained on the broker."""
    client: mqtt.Client = make_client(config, clean_start=True)
    sent, last = 0, None
    client.connect(config.host, config.port, keepalive=30)
    client.loop_start()
    try:
        for now, messages in ticks:
            if seconds is not None and now > start + timedelta(seconds=seconds):
                break
            sleep(max(0.0, (now - clock()).total_seconds()))
            for message in messages:
                last = client.publish(*message, qos=1)
                sent += 1
        if last is not None:
            last.wait_for_publish(30)
    finally:
        client.disconnect()
        client.loop_stop()
    return sent


# --- machines ------------------------------------------------------------------------------


def load_machines(
    database: Database, fleet: Sequence[Machine], end: datetime, days: float, seed: int
) -> Loaded:
    start = end - timedelta(days=days)
    return Loaded(
        _load(database, MACHINE_SOURCE, machine_frames(fleet, start, end, seed)),
        list(machine_events(fleet, start, end)),
    )


MODEL_NAME = "main"
TEMPLATE_NAME = "PMP standard"
MACHINE_PARAMS = {"cycle_s": 600, "settle_s": 4 * 3600}  # as in the standard templates
BASIC_NAME = "basic"
NAME_OF_KIND = {
    Kind.PUMP: "pump",
    Kind.COMPRESSOR: "compressor",
    Kind.RECIPROCATING: "reciprocating compressor",
    Kind.PLUNGER: "plunger pump",
    Kind.BOILER: "waste heat boiler",
}
RUNNING = {  # the operating mode of the models
    Kind.PUMP: "{motor_current} > 90",
    Kind.COMPRESSOR: "{motor_current} > 150",
    Kind.RECIPROCATING: "{motor_current} > 90",
    Kind.PLUNGER: "{motor_current} > 80",
    Kind.BOILER: "{steam_flow} > 15",
}


def _standard(asset_type: str) -> dict[str, Any]:
    template = standard_content()[ItemKey(ContentKind.TEMPLATE, asset_type, TEMPLATE_NAME)]
    definition: dict[str, Any] = template["definition"]
    return definition


def _on_equipment(
    session: Session,
    definition: Mapping[str, Any],
    asset_code: str,
    name: str,
    start: datetime,
    period: timedelta,
) -> ModelDefinition:
    """A template's definition on this equipment, with the periods of the test data: what the
    comparison and the library back-test judge is then what a plant gets."""
    tags = {t.role_code: t.source_name for t in list_tags(session, asset_code) if t.role_code}
    data = resolve_roles(definition, tags, asset_code, name)
    trained, held_out = start + 0.40 * period, start + 0.53 * period
    data["training_periods"] = [{"start": start.isoformat(), "end": trained.isoformat()}]
    data["validation_period"] = {"start": trained.isoformat(), "end": held_out.isoformat()}
    return definition_from_dict(data, start + period)


def draft_machine_models(
    session: Session, actor: Actor, fleet: Sequence[Machine], end: datetime, days: float
) -> None:
    """A draft model of each machine from the standard template, or with every sensor where
    its type has none: trained on the first 40 % of the period and held out to 53 %. Every
    fault starts later. A monitored machine also gets one without its additional sensors, to
    compare what these add."""
    start, period = end - timedelta(days=days), timedelta(days=days)
    for machine in fleet:
        kind = machine.kind
        if kind in (Kind.PUMP, Kind.COMPRESSOR):
            definition = _standard(kind.value)
        else:
            definition = {
                "sensors": [{"role": x.role} for x in machine.signals],
                "params": MACHINE_PARAMS,
            }
        filters = [*definition.get("mode_filters", []), RUNNING[kind]]
        definition = {**definition, "mode_filters": filters}
        names = {MODEL_NAME: definition}
        if machine.monitored:
            few = {x.role for x in SIGNALS[kind]}
            sensors = [s for s in definition["sensors"] if s["role"] in few]
            names[BASIC_NAME] = {**definition, "sensors": sensors}
        for name, used in names.items():
            draft = _on_equipment(session, used, machine.asset, name, start, period)
            save_draft(session, actor, replace(draft, description="Simulated machine"))


# --- valves --------------------------------------------------------------------------------


def valve_messages(
    fleet: Sequence[Valve], end: datetime, days: float, seed: int
) -> list[dict[str, Any]]:
    return list(loop_messages(fleet, end - timedelta(days=days), end, seed))


def load_loop_results(
    database: Database, fleet: Sequence[Valve], messages: Sequence[dict[str, Any]], end: datetime
) -> int:
    """Read the messages as those of the plant's applications, and link each valve's loop
    and instruments."""
    for some in batched(messages, 500):
        with database.session() as session:
            for m in some:
                handle_message(session, m["topic"], json.dumps(m["value"]), end, site=SITE)
    with database.session() as session:
        for valve in fleet:
            asset = get_asset(session, valve.asset)
            set_links(session, Actor.system(), asset.id, valve_links(valve))
    return len(messages)


def load_valves(
    database: Database, fleet: Sequence[Valve], end: datetime, days: float, seed: int
) -> Loaded:
    start = end - timedelta(days=days)
    return Loaded(
        _load(database, VALVE_SOURCE, valve_frames(fleet, start, end, seed)),
        list(valve_events(fleet, start, end)),
    )


_LOOP = ("PV", "SP", "OP", "PS")
# Back in automatic, the last loop results still cover time in manual: they are left out
# until a whole hour in automatic has been worked out.
VALVE_PARAMS = {"cycle_s": 600, "settle_s": 2 * 3600}
VALVE_MODELS = {  # by what a site has for its valves
    "loop": _LOOP,
    "travel": (*_LOOP, "VP"),
    "results": (*_LOOP, *RESULTS),
}


def draft_valve_models(
    session: Session, actor: Actor, fleet: Sequence[Valve], end: datetime, days: float
) -> None:
    """Draft models of each valve in automatic, over the same periods as the machines': the
    standard template, and smaller ones for what less data can do."""
    start, period = end - timedelta(days=days), timedelta(days=days)
    for valve in fleet:
        standard = _on_equipment(
            session, _standard("control_valve"), valve.asset, MODEL_NAME, start, period
        )
        save_draft(session, actor, replace(standard, description="Simulated valve"))
        for name, items in VALVE_MODELS.items():
            save_draft(
                session,
                actor,
                ModelDefinition(
                    asset_code=valve.asset,
                    name=name,
                    sensors=tuple(SensorChoice(valve.tag(x)) for x in items),
                    training_periods=(Period(start, start + 0.40 * period),),
                    validation_period=Period(start + 0.40 * period, start + 0.53 * period),
                    mode_filters=(f"{valve.tag('MODE')} < 1.5",),
                    params={**VALVE_PARAMS, "duty_sensors": [valve.tag("SP"), valve.tag("PS")]},
                    description="Simulated valve",
                ),
            )


# --- loading -------------------------------------------------------------------------------


def _load(database: Database, source: str, frames: Iterable[pd.DataFrame]) -> BackfillReport:
    """Through the normal history import; loading it again replaces the same samples."""
    schema = pa.schema(
        [
            ("ts", pa.timestamp("us", tz="UTC")),
            ("tag", pa.string()),
            ("value", pa.float64()),
            ("quality", pa.string()),
        ]
    )
    directory = Path(tempfile.mkdtemp(prefix="pmp-testdata-"))
    try:
        path = directory / f"{source}.parquet"
        with pq.ParquetWriter(path, schema) as writer:
            for frame in frames:
                writer.write_table(pa.Table.from_pandas(frame, schema, preserve_index=False))
        options = BackfillOptions(source, layout=Layout.LONG, mode=OverlapMode.OVERWRITE)
        return run_backfill(database, path, options)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
