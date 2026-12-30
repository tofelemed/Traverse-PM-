"""Realistic test data for the two equipment groups PMP is developed for (plan step 2).

    pump rig        measured data of a real pump test rig with seeded faults, the public
                    Skoltech Anomaly Benchmark. Downloaded on request, never shipped: its
                    licence is GPL-3.0. Every file is checked against skab.json.
    control loops   simulated valves and loops (pmp.demo.loops), as history or as the live
                    messages of the Traverse OT gateway

Each comes with an event file in the format `pmp evaluate` reads: what was wrong, and when.
The equipment sits under its own site TEST and its own sources, apart from plant data.
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from paho.mqtt import client as mqtt
from sqlalchemy.orm import Session

from pmp.core import Actor, Database
from pmp.demo.loops import DESCRIPTION, ITEMS, LOOPS, Loop, LoopSimulator
from pmp.ingestion import (
    BackfillOptions,
    BackfillReport,
    BrokerConfig,
    Layout,
    OverlapMode,
    make_client,
    run_backfill,
)
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    TagSpec,
    list_sources,
    register_source,
    upsert_asset,
    upsert_tag,
)

RIG_SOURCE, LOOP_SOURCE = "TEST-RIG", "TEST-LOOPS"
TEST_SOURCES = frozenset({RIG_SOURCE, LOOP_SOURCE})
RIG_ASSET = "TEST-P-1"
RUN_GAP = timedelta(minutes=10)  # between two experiments put one after the other
REPEAT_S = 60  # an unchanged value is sent again after this (gateway ICD §3.1)
FAULT_FROM, FAULT_FULL = 0.4, 0.9  # when simulated faults begin and are full, of the period
MAX_RUN_BYTES = 20_000_000
MANIFEST = Path(__file__).parent / "skab.json"
_ROLE_OF_ITEM = {"OP": "controller_output", "MODE": "controller_mode", "VP": "valve_travel"}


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
class Event:
    """One line of the event file `pmp evaluate` reads."""

    asset: str
    start: datetime
    end: datetime
    description: str


@dataclass(frozen=True)
class Loaded:
    report: BackfillReport
    events: list[Event]


def write_events(events: Iterable[Event], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["asset", "start", "end", "description", "detectable"])
        for e in events:
            writer.writerow([e.asset, e.start.isoformat(), e.end.isoformat(), e.description, "yes"])


# --- registry ------------------------------------------------------------------------------


def valve_code(loop: Loop) -> str:
    """The valve of FIC1001 is TEST-FV-1001: the loop's variable, then V (ISA-5.1)."""
    return f"TEST-{loop.device[0]}V-{loop.device.lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}"


def register(session: Session, actor: Actor) -> None:
    """The test site, its equipment and its tags. Harmless to repeat."""
    known = {s.code for s in list_sources(session)}
    for code, name in ((RIG_SOURCE, "Pump rig data"), (LOOP_SOURCE, "Simulated loops")):
        if code not in known:
            register_source(session, actor, code=code, name=f"Test data: {name}")
    upsert_asset(
        session, actor, AssetSpec("TEST", "Test data", AssetLevel.SITE, description="Not a plant")
    )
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
            # The process value and set point differ in quantity from loop to loop, and a
            # role measures one quantity, so they are found by their tag name instead.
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
    """One value as the Traverse OT gateway publishes it (gateway ICD §3.1)."""
    stamp = ts.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    unit = loop.unit if item in ("PV", "SP") else "" if item == "MODE" else "%"
    body = {
        "value": value,
        "unit": unit,
        "quality": "GOOD",
        "ts": stamp,
        "source": "simulator",
        "seq": 0,
        "device": loop.device,
        "area": "FCS01",
        "line": loop.line,
        "site": LOOP_SOURCE,
        "equipment": loop.device,
        "item": item,
    }
    topic = f"OT/{LOOP_SOURCE}/FCS01/{loop.line}/{loop.device}/PIDParams/{item}"
    return topic, json.dumps(body, ensure_ascii=False).encode()


def publish_loops(
    config: BrokerConfig,
    *,
    seconds: int | None,
    seed: int,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Play the gateway live: every loop once a second, with its fault present from the
    start. Nothing is retained on the broker. Returns the number of messages."""
    client: mqtt.Client = make_client(config, clean_start=True)
    start = clock().replace(microsecond=0)
    sims = [
        LoopSimulator(x, start, start - timedelta(days=1), start - timedelta(hours=1), seed)
        for x in LOOPS
    ]
    changes, sent, done = _OnChange(), 0, 0
    client.connect(config.host, config.port, keepalive=30)
    client.loop_start()
    try:
        while seconds is None or done < seconds:
            for sim in sims:
                for item, value in sim.step().items():
                    if changes.due(f"{sim.loop.device}.{item}", value, sim.now):
                        last = client.publish(
                            *gateway_message(sim.loop, item, value, sim.now), qos=1
                        )
                        sent += 1
            done += 1
            sleep(max(0.0, (sims[0].now - clock()).total_seconds()))
        last.wait_for_publish(30)
    finally:
        client.disconnect()
        client.loop_stop()
    return sent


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
