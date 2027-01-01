"""NFR-PERF-02 / AC-05 check: a new score reaches the browser within one cycle plus 5 s.

Builds a separate `pmp_perf_latency` database (dropped first) with 100 deployed models of 50
sensors (the design size of NFR-PERF-01), each with the alert rules a model gets by default
(one on the Deviation Index and one on every sensor), then runs the real pieces on the wall
clock: the web role as a server, the scoring scheduler (the default grace), a gateway posting every
sensor every 20 s through the REST endpoint, and a browser-like client on the live event
stream. The models are scored in groups, critical equipment first (one model in ten here), so
the last critical one and the last one of a cycle are both measured, and both must be in time.

A sample accepted just after cycle C - 60 is first scored in cycle C, so the worst-case
latency from acceptance to the browser is one cycle plus how long after its boundary
cycle C reaches the browser (the grace plus scoring and delivery). The check records that
delay for every cycle over 4 cycles and the latency of each sample batch.

    make perf-latency                                   (about 6 minutes)
    python tools/perf_latency.py --models 1 --sensors 4
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from perf_database import new_database  # tools/ is the script directory
from perf_ingest import free_port, start_web
from sqlalchemy import text

from pmp.alerting import AlertRuleSpec, RuleKind, set_alert_rules
from pmp.core import (
    Actor,
    ApiKeyScope,
    Database,
    Role,
    RoleAssignment,
    Settings,
    create_user,
    issue_api_key,
    open_database,
)
from pmp.ingestion import Quality, SampleRow, write_samples
from pmp.modelling import (
    Action,
    MedianDetector,
    ModelDefinition,
    Period,
    SensorChoice,
    change_status,
    list_active_versions,
    save_draft,
)
from pmp.modelling.artefacts import artefact_dir, write_artefact
from pmp.registry import AssetLevel, AssetSpec, Criticality, TagSpec, upsert_asset, upsert_tag
from pmp.scoring import Scheduler

CYCLE_S, CYCLES, FEED_S, BUDGET_S = 60, 4, 20, 5.0
BATCH = 5000  # samples per request
GRACE_S = int(Settings.model_fields["scoring_grace_s"].default)  # the shipped default
ACTOR = Actor.system()
PASSWORD = "check-the-latency-now"


def _tags(model: int, sensors: int) -> list[str]:
    return [f"EQ{model}.T{k}" for k in range(1, sensors + 1)]


def _class_of(model: int) -> Criticality:
    return Criticality.A if model % 10 == 1 else Criticality.B


def _setup(db: Database, artefacts: Path, now: datetime, models: int, sensors: int) -> str:
    with db.session() as s:
        s.execute(text("INSERT INTO gateway_source (code, name) VALUES ('gw', 'gw')"))
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        for m in range(1, models + 1):
            code = f"EQ-{m}"
            upsert_asset(
                s, ACTOR, AssetSpec(code, "Pump", AssetLevel.EQUIPMENT, "SITE", _class_of(m))
            )
            for tag in _tags(m, sensors):
                upsert_tag(s, ACTOR, TagSpec("gw", tag, code, "°C", 0.0, 200.0, FEED_S))
    with db.session() as s:
        ids: dict[str, int] = dict(s.execute(text("SELECT source_name, id FROM tag")).all())
        for k in range(1, 10):
            at = now - timedelta(seconds=k * FEED_S)
            write_samples(s, [SampleRow(i, at, 100.0, Quality.GOOD, None) for i in ids.values()])
    for m in range(1, models + 1):
        _deploy(db, artefacts, now, f"EQ-{m}", _tags(m, sensors))
    with db.session() as s:
        create_user(
            s,
            ACTOR,
            username="watcher",
            display_name="Watcher",
            password=PASSWORD,
            assignments=[RoleAssignment(Role.VIEWER)],
        )
        return issue_api_key(s, ACTOR, name="gateway", scope=ApiKeyScope.INGEST).key


def _deploy(db: Database, artefacts: Path, now: datetime, code: str, tags: list[str]) -> None:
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
            ),
        )
        rules = [AlertRuleSpec(RuleKind.DI, 15, 25)]
        rules += [
            AlertRuleSpec(RuleKind.SENSOR, 3, 5, tag_id=c.tag_id) for c in model.latest.sensors
        ]
        set_alert_rules(s, ACTOR, model.id, rules)
        detector = MedianDetector()
        rng = np.random.default_rng(1)
        detector.fit(pd.DataFrame(rng.normal(0, 0.1, (50, len(tags))), columns=tags), {})
        target = artefact_dir(artefacts, model.id, 1)
        scaling = {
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
            scaling={"sensor_order": tags, "sensors": scaling},
            manifest={"algorithm": "median"},
            validation={},
        )
        s.execute(
            text(
                "UPDATE model_version SET status = 'Validated', artefact_path = :p, "
                "artefact_sha256 = :sha, params = :params WHERE model_id = :m"
            ),
            {
                "p": str(target),
                "sha": sha,
                "m": model.id,
                "params": json.dumps({"cycle_s": CYCLE_S}),
            },
        )
    with db.session() as s:
        change_status(s, ACTOR, code, "main", Action.DEPLOY)


def _post(url: str, body: Mapping[str, object], headers: dict[str, str]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        answer: dict[str, object] = json.loads(response.read())
        return answer


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=int, default=100)
    parser.add_argument("--sensors", type=int, default=50, help="per model")
    parser.add_argument("--database", default="pmp_perf_latency", help="dropped first")
    args = parser.parse_args()
    tags = [t for m in range(1, args.models + 1) for t in _tags(m, args.sensors)]
    settings = new_database(args.database)
    url, db = settings.database_url.get_secret_value(), open_database(settings)
    stop = threading.Event()
    accepted: list[float] = []  # wall-clock times the gateway's batches were accepted
    events: list[tuple[float, datetime, int]] = []  # (arrival, cycle, model) of score.updated
    with tempfile.TemporaryDirectory() as tmp:
        key = _setup(db, Path(tmp), datetime.now(UTC), args.models, args.sensors)
        with db.session() as s:
            critical = {v.model_id for v in list_active_versions(s) if v.criticality == "A"}
        port = free_port()
        server = start_web(url, port, 1, PMP_ARTEFACT_DIR=tmp)
        base = f"http://127.0.0.1:{port}/api/v1"
        token = _post(f"{base}/auth/token", {"username": "watcher", "password": PASSWORD}, {})

        def gateway() -> None:
            while not stop.wait(FEED_S - time.time() % FEED_S):
                ts = datetime.now(UTC).isoformat()
                for k in range(0, len(tags), BATCH):
                    samples = [{"tag": t, "ts": ts, "v": 100.0} for t in tags[k : k + BATCH]]
                    body = {"source": "gw", "samples": samples}
                    _post(f"{base}/ingest/samples", body, {"Authorization": f"ApiKey {key}"})
                accepted.append(time.time())

        def browser() -> None:
            request = urllib.request.Request(
                f"{base}/events", headers={"Authorization": f"Bearer {token['access_token']}"}
            )
            with urllib.request.urlopen(request, timeout=120) as stream:
                for raw in stream:
                    if stop.is_set():
                        return
                    line = raw.decode().strip()
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line.removeprefix("data:"))
                    if event.get("type") == "score.updated":
                        at = datetime.fromisoformat(event["ts"])
                        events.append((time.time(), at, int(event["model_id"])))

        # The first cycle loads every model. Started just before a minute it would hold up the
        # next cycle, and the start would be measured instead of the running plant.
        time.sleep((10 - time.time()) % CYCLE_S)
        scheduler = Scheduler(db, grace_s=GRACE_S)
        threads = [
            threading.Thread(target=gateway, daemon=True),
            threading.Thread(target=browser, daemon=True),
            threading.Thread(target=scheduler.run_forever, args=(stop,), daemon=True),
        ]
        for thread in threads:
            thread.start()
        print(
            f"Running {args.models} models of {args.sensors} sensors over {CYCLES} cycles of "
            f"{CYCLE_S} s on the wall clock ...",
            flush=True,
        )
        started, wanted = time.time(), (CYCLES + 1) * args.models
        while len(events) < wanted and time.time() - started < (CYCLES + 3) * CYCLE_S:
            time.sleep(1)
        stop.set()
        server.terminate()
        server.wait(timeout=30)
    db.dispose()

    scored = Counter(cycle for _, cycle, _ in events)
    # The first cycle may have been due when the scheduler started.
    measured = [c for c in sorted(scored)[1:] if scored[c] == args.models]
    if len(measured) < CYCLES:
        print(f"Only {len(measured)} of {CYCLES} cycles reached the event stream in full")
        return 1
    worst = {"critical equipment": 0.0, "every model": 0.0}
    for cycle in measured:
        arrived = [(at, model in critical) for at, c, model in events if c == cycle]
        ends = (max(at for at, first in arrived if first), max(at for at, _ in arrived))
        # A sample accepted just after the previous cycle waits longest.
        since = min(t for t in accepted if t > cycle.timestamp() - CYCLE_S)
        delays = [end - cycle.timestamp() for end in ends]
        print(
            f"  cycle {cycle:%H:%M:%S} reached the browser after {delays[0]:.2f} s (critical "
            f"equipment) and {delays[1]:.2f} s (every model)"
        )
        for who, end in zip(worst, ends, strict=True):
            worst[who] = max(worst[who], end - cycle.timestamp() + CYCLE_S, end - since)
    budget = CYCLE_S + BUDGET_S
    for who, seconds in worst.items():
        print(f"Worst sample-to-browser latency, {who}: {seconds:.1f} s (budget {budget:.0f} s)")
    return 0 if max(worst.values()) <= budget else 1


if __name__ == "__main__":
    sys.exit(main())
