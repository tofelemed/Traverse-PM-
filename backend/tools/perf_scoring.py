"""NFR-PERF-01 check: 100 models with 5,000 tags scored within 30 s of the cycle start.

Builds a separate `pmp_perf` database next to the development one (dropped first), with
equipment of 50 tags each, one deployed model per equipment with the alert rules a model gets
by default (one on the Deviation Index and one on every sensor), and 40 minutes of 1-minute
samples. The models' artefacts are written directly from synthetic training data, so the
check measures scoring, not training. Then the scheduler scores a cycle that loads every
model, a few ordinary ones, and last one in which every model raises its alerts.

Wall-clock figures mean little on a machine that does other work: read the CPU time and the
number of statements then.

    make perf-scoring
    python tools/perf_scoring.py --models 500 --sensors 10 --workers 1 --database pmp_perf_500
"""

from __future__ import annotations

import argparse
import math
import os
import resource
import statistics
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from perf_database import new_database  # tools/ is the script directory
from sqlalchemy import event, text

from pmp.alerting import AlertRuleSpec, RuleKind, set_alert_rules
from pmp.core import Actor, Database, Settings, open_database, series_of
from pmp.ingestion import Quality, SampleRow, write_samples
from pmp.modelling import (
    Action,
    MedianDetector,
    ModelDefinition,
    Period,
    SensorChoice,
    change_status,
    save_draft,
)
from pmp.modelling.algorithms.aakr import AakrDetector
from pmp.modelling.artefacts import artefact_dir, write_artefact
from pmp.registry import AssetLevel, AssetSpec, Criticality, TagSpec, upsert_asset, upsert_tag
from pmp.scoring import Scheduler

MINUTES, BUDGET_S = 40, 30.0
ORDINARY = 5  # cycles in which nothing happens
DISTURBED = 4  # cycles until the sensors that drift have raised their alerts (3 of 5)
DRIFTING, DRIFT = 3, 15.0  # sensors of each model, and by how much in a cycle
ACTOR = Actor.system()


@dataclass(frozen=True)
class Size:
    models: int
    sensors: int
    algorithm: str
    settle_s: int


def _setup(db: Database, artefacts: Path, now: datetime, size: Size) -> None:
    names = [f"T{j:02d}" for j in range(size.sensors)]
    with db.session() as s:
        s.execute(text("INSERT INTO gateway_source (code, name) VALUES ('gw', 'gw')"))
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        for i in range(size.models):
            code = f"EQ-{i:03d}"
            upsert_asset(
                s, ACTOR, AssetSpec(code, code, AssetLevel.EQUIPMENT, "SITE", Criticality.B)
            )
            for name in names:
                upsert_tag(s, ACTOR, TagSpec("gw", f"{code}.{name}", code, "°C", 0.0, 200.0, 60))
    with db.session() as s:
        ids: dict[str, int] = {
            str(n): int(i) for n, i in s.execute(text("SELECT source_name, id FROM tag")).all()
        }
    drifting = {n for n in ids if int(n.rpartition(".T")[2]) < DRIFTING}
    for m in range(-MINUTES, ORDINARY + DISTURBED + 1):
        drift = DRIFT * max(0, m - ORDINARY)
        at = now + timedelta(minutes=m)
        with db.session() as s:
            write_samples(
                s,
                [
                    SampleRow(
                        tag_id,
                        at,
                        100 + 5 * math.sin(m / 7 + tag_id) + (drift if name in drifting else 0),
                        Quality.GOOD,
                        None,
                    )
                    for name, tag_id in ids.items()
                ],
            )

    rng = np.random.default_rng(1)
    for i in range(size.models):
        code = f"EQ-{i:03d}"
        tags = [f"{code}.{n}" for n in names]
        with db.session() as s:
            model = save_draft(
                s,
                ACTOR,
                ModelDefinition(
                    asset_code=code,
                    name="main",
                    sensors=tuple(SensorChoice(t) for t in tags),
                    training_periods=(Period(now - timedelta(days=30), now - timedelta(days=10)),),
                    validation_period=Period(now - timedelta(days=10), now - timedelta(days=1)),
                    mode_filters=(f"{tags[0]} > 10",) if size.settle_s else (),
                ),
            )
            rules = [AlertRuleSpec(RuleKind.DI, 30, 60)]
            rules += [AlertRuleSpec(RuleKind.SENSOR, 8, 15, tag_id=ids[t]) for t in tags]
            set_alert_rules(s, ACTOR, model.id, rules)
            detector: MedianDetector | AakrDetector = (
                AakrDetector() if size.algorithm == "aakr" else MedianDetector()
            )
            training = pd.DataFrame(rng.normal(0, 0.1, (500, len(tags))), columns=tags)
            detector.fit(training, {"seed": 0})
            target = artefact_dir(artefacts, model.id, 1)
            sensors = {
                t: {
                    "median": 100.0,
                    "p1": 90.0,
                    "p99": 110.0,
                    "std": 3.5,
                    "range": 20.0,
                    "range_floored": False,
                    "residual_sigma_raw": 3.0,
                    "sigma": 3.0,
                    "sigma_floored": False,
                }
                for t in tags
            }
            sha = write_artefact(
                target,
                detector,
                scaling={"sensor_order": tags, "sensors": sensors},
                manifest={"algorithm": size.algorithm},
                validation={},
            )
            s.execute(
                text(
                    "UPDATE model_version SET status = 'Validated', artefact_path = :p, "
                    "artefact_sha256 = :sha, params = CAST(:params AS jsonb) WHERE model_id = :m"
                ),
                {
                    "p": str(target),
                    "sha": sha,
                    "m": model.id,
                    "params": f'{{"cycle_s": 60, "settle_s": {size.settle_s}}}',
                },
            )
        with db.session() as s:
            change_status(s, ACTOR, code, "main", Action.DEPLOY)


def count_calls(db: Database) -> Counter[str]:
    """Statements to PostgreSQL and requests to IoTDB sent by this process."""
    calls: Counter[str] = Counter()

    def executed(*_: Any) -> None:
        calls["sql"] += 1

    event.listen(db.engine, "before_cursor_execute", executed)
    with db.session() as s:
        client = series_of(s).client
    post = client.post

    def counted(path: str, body: object) -> Any:
        calls["iotdb"] += 1
        return post(path, body)

    client.post = counted  # type: ignore[method-assign]
    return calls


def _cpu_s() -> float:
    """CPU time of this process and of the processes it started."""
    total = 0.0
    me = os.getpid()
    tick = os.sysconf("SC_CLK_TCK")
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue  # it has ended
        if int(stat.parent.name) == me or int(fields[1]) == me:
            total += (int(fields[11]) + int(fields[12])) / tick
    return total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=int, default=100)
    parser.add_argument("--sensors", type=int, default=50, help="per model")
    parser.add_argument("--algorithm", choices=("aakr", "median"), default="aakr")
    parser.add_argument("--settle", type=int, default=0, help="settling time in seconds")
    parser.add_argument("--database", default="pmp_perf", help="dropped first")
    args = parser.parse_args()
    size = Size(args.models, args.sensors, args.algorithm, args.settle)
    now = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=10)
    settings: Settings = new_database(args.database)
    db = open_database(settings)
    at = now
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        print(f"Setting up {size.models} models x {size.sensors} sensors ...", flush=True)
        _setup(db, Path(tmp), now, size)
        calls = count_calls(db)
        scheduler = Scheduler(db, grace_s=0, clock=lambda: at + timedelta(seconds=1))
        ordinary = []
        for k in range(ORDINARY + DISTURBED + 1):
            at = now + timedelta(minutes=k)
            calls.clear()
            cpu, started = _cpu_s(), time.perf_counter()
            results = scheduler.tick()
            elapsed, cpu = time.perf_counter() - started, _cpu_s() - cpu
            running = sum(r.status.value == "Running" for r in results)
            raised = sum(len(r.alerts) for r in results)
            what = "first cycle" if k == 0 else "ordinary" if k <= ORDINARY else "disturbed"
            print(
                f"  {what:12} {elapsed:6.2f} s, CPU {cpu:6.2f} s, {calls['sql']} statements, "
                f"{calls['iotdb']} IoTDB requests, {running} of {len(results)} Running, "
                f"{raised} alert changes, load {os.getloadavg()[0]:.1f}",
                flush=True,
            )
            ok = ok and len(results) == size.models and running == size.models
            ok = ok and elapsed <= BUDGET_S
            if 0 < k <= ORDINARY:
                ordinary.append(elapsed)
    db.dispose()
    memory = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(
        f"{size.models} models, {size.models * size.sensors} tags: an ordinary cycle takes "
        f"{statistics.median(ordinary):.1f} s (budget {BUDGET_S:.0f} s); memory {memory:.0f} MB"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
