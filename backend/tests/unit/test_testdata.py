"""Realistic test data: the pinned pump-rig files and the simulated valve loops."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from pmp.demo import DataSetError, fetch_rig, testdata, write_events
from pmp.demo.loops import ITEMS, LOOPS, Loop, LoopFault, LoopSimulator
from pmp.demo.testdata import (
    RUN_GAP,
    gateway_message,
    loop_events,
    loop_history,
    manifest,
    rig_history,
)
from pmp.evaluation import read_events
from pmp.ingestion.gateway import Point, parse_point

T0 = datetime(2026, 12, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


# --- control loops -------------------------------------------------------------------------


@cache
def _loop(device: str) -> dict[str, dict[str, np.ndarray]]:
    """Two healthy hours, and an hour with the fault at its full size, in percent of range."""
    loop = next(x for x in LOOPS if x.device == device)
    sim = LoopSimulator(loop, T0, T0 + 2 * HOUR, T0 + 2.5 * HOUR, seed=1)
    rows = [sim.step() for _ in range(int(3.5 * 3600))]
    columns = {item: np.array([r[item] for r in rows]) for item in ITEMS}
    scale = 100 / (loop.hi - loop.lo)
    columns["error"] = (columns["PV"] - columns["SP"]) * scale
    return {
        "healthy": {k: v[: 2 * 3600] for k, v in columns.items()},
        "faulty": {k: v[-3600:] for k, v in columns.items()},
    }


def _moving(travel: np.ndarray) -> float:
    """The share of seconds in which the stem visibly moves."""
    return float((np.abs(np.diff(travel)) > 0.3).mean())


@pytest.mark.parametrize("loop", LOOPS, ids=lambda x: x.device)
def test_every_loop_is_well_controlled_before_its_fault(loop: Loop) -> None:
    healthy = _loop(loop.device)["healthy"]
    settled = np.abs(healthy["error"]) < 1
    assert settled.mean() > 0.98  # apart from the seconds after a set-point change
    assert np.abs(healthy["OP"] - healthy["VP"]).max() < 0.5


@pytest.mark.parametrize("device", ["FIC1002", "PIC1003"])
def test_a_sticking_valve_rests_and_jumps_while_the_loop_cycles(device: str) -> None:
    faulty = _loop(device)["faulty"]
    assert faulty["error"].std() > 2 * _loop(device)["healthy"]["error"].std()
    assert _moving(faulty["VP"]) < 0.1
    assert np.abs(np.diff(faulty["VP"])).max() > 1.5


@pytest.mark.parametrize("device", ["FIC1004", "TIC1005"])
def test_other_oscillations_have_a_valve_that_follows(device: str) -> None:
    faulty = _loop(device)["faulty"]
    assert faulty["error"].std() > 3 * _loop(device)["healthy"]["error"].std()
    assert np.abs(faulty["OP"] - faulty["VP"]).max() < 0.5  # what tells them from stiction


def test_developing_faults_show_in_the_output_not_in_the_process_value() -> None:
    travel, restricted = _loop("FIC1007"), _loop("PIC1008")
    assert (travel["faulty"]["OP"] - travel["faulty"]["VP"]).mean() == pytest.approx(12, abs=0.2)
    rise = restricted["faulty"]["OP"].mean() - restricted["healthy"]["OP"].mean()
    assert rise > 25
    for data in (travel, restricted):
        assert abs(data["faulty"]["error"].mean()) < 0.2


def test_the_same_seed_gives_the_same_loop() -> None:
    def run(seed: int) -> list[dict[str, float]]:
        sim = LoopSimulator(LOOPS[1], T0, T0, T0 + HOUR, seed)
        return [sim.step() for _ in range(50)]

    assert run(1) == run(1)
    assert run(1) != run(2)


def test_history_holds_what_the_gateway_would_send() -> None:
    frames = list(loop_history(T0, T0 + timedelta(minutes=5), seed=1))
    assert len(frames) == len(LOOPS)
    first = frames[0]
    assert first["ts"].min() >= T0
    assert first["ts"].max() < T0 + timedelta(minutes=5)
    counts = first.groupby("tag").size()
    assert counts["FIC1001.MODE"] == 5  # unchanged: repeated once a minute
    assert counts["FIC1001.PV"] > 200


def test_a_live_message_is_read_by_the_gateway_format() -> None:
    topic, payload = gateway_message(LOOPS[1], "PV", 44.0, T0)
    point = parse_point(topic, payload)
    assert isinstance(point, Point)
    assert (point.source, point.sample.tag, point.sample.v) == ("TEST-LOOPS", "FIC1002.PV", 44.0)
    assert point.sample.ts == T0


def test_faults_are_written_for_the_evaluation(tmp_path: Path) -> None:
    events = loop_events(T0, T0 + 10 * HOUR)
    path = tmp_path / "events.csv"
    write_events(events, path)
    read = read_events(path, T0)
    faults = [x for x in LOOPS if x.fault not in (LoopFault.NONE, LoopFault.MANUAL)]
    assert len(read) == len(faults)
    assert (read[0].asset, read[0].start) == ("TEST-FV-1002", T0 + 4 * HOUR)


# --- pump rig ------------------------------------------------------------------------------

HEADER = (
    "datetime;Accelerometer1RMS;Accelerometer2RMS;Current;Pressure;Temperature;"
    "Thermocouple;Voltage;Volume Flow RateRMS"
)


@pytest.fixture
def small_rig(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], bytes]:
    """Two made-up runs in the benchmark's layout, instead of its files."""
    healthy = f"{HEADER}\n2020-02-08 13:30:47;0.2;0.3;2;0.1;89;28;228;125\n"
    healthy += "2020-02-08 13:30:49;0.2;0.3;2;0.1;89;28;228;126\n"
    faulty = f"{HEADER};anomaly;changepoint\n"
    for second, anomaly in ((33, 0), (34, 1), (35, 1), (36, 0)):
        faulty += f"2020-03-09 10:14:{second};0.2;0.3;2;0.1;89;28;228;32;{anomaly}.0;0.0\n"
    files = {"data/a.csv": healthy.encode(), "data/b.csv": faulty.encode()}
    runs = [
        {"path": p, "sha256": hashlib.sha256(c).hexdigest(), "fault": "Inlet closed"}
        for p, c in files.items()
    ]
    about = {**manifest(), "runs": runs}
    monkeypatch.setattr(testdata, "manifest", lambda: about)
    return lambda url: files[url.split(f"{about['commit']}/")[1]]


def test_experiments_follow_each_other_up_to_the_end(
    small_rig: Callable[[str], bytes], tmp_path: Path
) -> None:
    fetch_rig(tmp_path, small_rig)
    frame, events = rig_history(tmp_path, T0)
    flow = frame[frame["tag"] == "P1.FLOW"]
    begin = T0 - timedelta(seconds=3) - RUN_GAP - timedelta(seconds=2)
    assert flow["ts"].iloc[0] == begin
    assert flow["ts"].iloc[-1] == T0
    assert flow["value"].tolist() == [125, 126, 32, 32, 32, 32]
    assert [(e.start, e.end) for e in events] == [
        (T0 - timedelta(seconds=2), T0 - timedelta(seconds=1))
    ]


def test_a_file_that_differs_is_refused(small_rig: Callable[[str], bytes], tmp_path: Path) -> None:
    fetch_rig(tmp_path, small_rig)

    def offline(_url: str) -> bytes:
        raise OSError("no network")

    assert len(fetch_rig(tmp_path, offline)) == 2  # files already there are used
    (tmp_path / "data" / "a.csv").write_text("changed")
    with pytest.raises(DataSetError, match="SHA-256"):
        fetch_rig(tmp_path, offline)
    (tmp_path / "data" / "a.csv").unlink()
    with pytest.raises(DataSetError, match="Cannot download"):
        fetch_rig(tmp_path, offline)


def test_the_manifest_pins_every_run() -> None:
    about = json.loads(testdata.MANIFEST.read_text())
    assert len(about["commit"]) == 40
    assert len(about["runs"]) == 35
    assert all(len(r["sha256"]) == 64 for r in about["runs"])
    assert [r["path"] for r in about["runs"] if r["fault"] is None] == [
        "data/anomaly-free/anomaly-free.csv"
    ]
