"""NFR-PERF-03 checks for the API: a 30-day trend of 20 sensors (the browser must render it
in under 3 s, so the API gets 1.5 s of that), filtering 1,000 alerts (under 1 s), and the
reads the fleet overview makes for a 500-asset fleet (the screen must load in under 2 s,
plan 6.2, so the API gets 1 s of that).

Builds a separate `pmp_perf_api` database (dropped first) with one model of 20 sensors and
30 days of one-minute sensor outputs (864,000 rows), 1,000 alerts, and a fleet of 500
monitored assets (5 sites, 50 units, each asset with a deployed, scored model), then times
the endpoints through the real application.

    make perf-api
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from perf_database import new_database  # tools/ is the script directory
from sqlalchemy import text

from pmp.api import create_app
from pmp.core import Actor, Database, Role, RoleAssignment, create_user, open_database
from pmp.scoring.series import score_store
from pmp.scoring.store import OutputRecord, ScoreRecord

TREND_BUDGET_S, ALERT_BUDGET_S, SENSORS, DAYS = 1.5, 1.0, 20, 30
FLEET_BUDGET_S, SITES, UNITS_PER_SITE, ASSETS_PER_UNIT = 1.0, 5, 10, 10
FLEET_READS: list[tuple[str, dict[str, Any]]] = [  # what the fleet overview reads on opening
    ("/api/v1/assets", {"tree": "true"}),
    ("/api/v1/fleet/kpis", {}),
    ("/api/v1/models", {}),
    ("/api/v1/alerts", {"limit": 100}),
]
PASSWORD = "check-the-api-speed"


def _setup(db: Database, end: datetime) -> int:
    with db.session() as s:
        s.execute(text("INSERT INTO gateway_source (code, name) VALUES ('gw', 'gw')"))
        s.execute(
            text(
                "INSERT INTO asset (id, code, name, level, path, criticality) "
                "VALUES (1, 'K-1', 'Compressor', 5, '1', 'A')"
            )
        )
        s.execute(
            text(
                "INSERT INTO tag (source, source_name, asset_id, description, unit, range_lo, "
                "range_hi, interval_s) SELECT 'gw', 'K1.T' || i, 1, '', '°C', 0, 100, 60 "
                "FROM generate_series(1, :n) i"
            ),
            {"n": SENSORS},
        )
        model_id = s.execute(
            text("INSERT INTO model (asset_id, name) VALUES (1, 'main') RETURNING id")
        ).scalar_one()
        version_id = s.execute(
            text(
                "INSERT INTO model_version (model_id, version, status, algorithm, params) "
                "VALUES (:m, 1, 'Deployed', 'median', '{}') RETURNING id"
            ),
            {"m": model_id},
        ).scalar_one()
        s.execute(
            text(
                "INSERT INTO model_sensor (version_id, tag_id, position, required) "
                "SELECT :v, id, row_number() OVER (ORDER BY id) - 1, false FROM tag"
            ),
            {"v": version_id},
        )
        tags = list(s.scalars(text("SELECT id FROM tag ORDER BY id")))
        minutes = [end - timedelta(minutes=m) for m in range(DAYS * 1440)]
        for day in range(DAYS):  # one request holds a day
            cycles = minutes[day * 1440 : (day + 1) * 1440]
            score_store(s).replace(
                model_id,
                version_id,
                cycles[-1],
                cycles[0] + timedelta(minutes=1),
                [_cycle(model_id, version_id, ts, tags) for ts in cycles],
            )
        s.execute(
            text(
                "INSERT INTO alert (model_id, kind, state, severity, priority, condition_active, "
                "raised_at, version_id, trace) SELECT :m, 'di', (ARRAY['Active-Unacknowledged',"
                "'Active-Acknowledged','RTN-Unacknowledged','Shelved'])[1 + i % 4], 'Warning', "
                "'P' || (1 + i % 4), true, :end - i * interval '1 minute', :v, '{}' "
                "FROM generate_series(1, 1000) i"
            ),
            {"m": model_id, "v": version_id, "end": end},
        )
        _fleet(s, end)
        create_user(
            s,
            Actor.system(),
            username="perf",
            display_name="perf",
            password=PASSWORD,
            assignments=[RoleAssignment(Role.VIEWER)],
        )
    return int(model_id)


def _cycle(model_id: int, version_id: int, ts: datetime, tags: list[int]) -> ScoreRecord:
    off = math.sin(ts.timestamp() / 3600)
    outputs = tuple(
        OutputRecord(t, 50 + off, 50.0, off, 0.01, 0.5, 0.05, "Good", None, True) for t in tags
    )
    return ScoreRecord(
        model_id, version_id, ts, "Running", "Healthy", 5.0, 95.0, 1.0, None, None, outputs
    )


def _fleet(s: Any, end: datetime) -> None:
    """5 sites x 10 units x 10 assets, each asset with a deployed model scored at `end`."""
    s.execute(
        text("INSERT INTO asset (id, code, name, level, path) VALUES (2, 'ENT', 'Fleet', 1, '2')")
    )
    next_id = 3
    for site in range(SITES):
        site_id = next_id
        next_id += 1
        s.execute(
            text(
                "INSERT INTO asset (id, parent_id, code, name, level, path) "
                "VALUES (:id, 2, :c, :c, 2, :p)"
            ),
            {"id": site_id, "c": f"S{site}", "p": f"2.{site_id}"},
        )
        for unit in range(UNITS_PER_SITE):
            unit_id = next_id
            next_id += 1
            s.execute(
                text(
                    "INSERT INTO asset (id, parent_id, code, name, level, path) "
                    "VALUES (:id, :parent, :c, :c, 4, :p)"
                ),
                {
                    "id": unit_id,
                    "parent": site_id,
                    "c": f"S{site}U{unit}",
                    "p": f"2.{site_id}.{unit_id}",
                },
            )
            s.execute(
                text(
                    "INSERT INTO asset (id, parent_id, code, name, level, path, criticality) "
                    "SELECT :first + i, :parent, :prefix || i, 'Pump ' || :prefix || i, 5, "
                    "(:path || '.' || (:first + i))::ltree, 'B' FROM generate_series(0, :n - 1) i"
                ),
                {
                    "first": next_id,
                    "parent": unit_id,
                    "prefix": f"S{site}U{unit}E",
                    "path": f"2.{site_id}.{unit_id}",
                    "n": ASSETS_PER_UNIT,
                },
            )
            next_id += ASSETS_PER_UNIT
    s.execute(text("SELECT setval(pg_get_serial_sequence('asset', 'id'), :n)"), {"n": next_id})
    s.execute(
        text(
            "INSERT INTO model (asset_id, name) SELECT id, 'main' FROM asset WHERE level = 5 "
            "AND code <> 'K-1'"
        )
    )
    s.execute(
        text(
            "INSERT INTO model_version (model_id, version, status, algorithm, params) "
            "SELECT id, 1, 'Deployed', 'median', '{}' FROM model m WHERE NOT EXISTS "
            "(SELECT 1 FROM model_version v WHERE v.model_id = m.id)"
        )
    )
    for version, model in s.execute(text("SELECT id, model_id FROM model_version")).all():
        band = ("Healthy", "Healthy", "Watch", "Alert")[version % 4]
        di, health = 5.0 + version % 30, 95.0 - version % 60
        score_store(s).add(
            ScoreRecord(model, version, end, "Running", band, di, health, 1.0, None, None)
        )
    s.execute(
        text(
            "INSERT INTO runtime_status (model_id, version_id, status, last_cycle, since) "
            "SELECT model_id, id, 'Running', :end, :end FROM model_version v WHERE NOT EXISTS "
            "(SELECT 1 FROM runtime_status r WHERE r.model_id = v.model_id)"
        ),
        {"end": end},
    )


def main() -> int:
    settings = new_database("pmp_perf_api")
    db = open_database(settings)
    end = datetime.now(UTC).replace(second=0, microsecond=0)
    print(
        f"Writing {DAYS} days x {SENSORS} sensors of outputs, 1,000 alerts and a 500-asset "
        "fleet ...",
        flush=True,
    )
    model_id = _setup(db, end)
    settings = settings.model_copy(update={"artefact_dir": Path(tempfile.mkdtemp())})
    failed = False
    with TestClient(create_app(settings=settings, database=db), base_url="https://perf") as client:
        token = client.post(
            "/api/v1/auth/token", json={"username": "perf", "password": PASSWORD}
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        start = (end - timedelta(days=DAYS)).isoformat()
        checks: list[tuple[str, str, dict[str, Any], float]] = [
            (
                "30-day trend, 20 sensors",
                f"/api/v1/models/{model_id}/outputs",
                {"from": start, "to": end.isoformat(), "px": 1000},
                TREND_BUDGET_S,
            ),
            (
                "1,000 alerts filtered",
                "/api/v1/alerts",
                {"priority": ["P1", "P2"], "limit": 1000},
                ALERT_BUDGET_S,
            ),
        ]
        began = time.perf_counter()
        sizes = 0
        for path, params in FLEET_READS:
            one = time.perf_counter()
            response = client.get(path, params=params, headers=headers)
            if os.environ.get("PMP_PERF_DETAIL"):
                print(f"  {path}: {time.perf_counter() - one:.2f} s")
            failed |= response.status_code != 200
            sizes += len(response.content)
        elapsed = time.perf_counter() - began
        ok = elapsed <= FLEET_BUDGET_S
        failed |= not ok
        print(
            f"Fleet overview reads, 500 assets: {elapsed:.2f} s, {sizes / 1024:.0f} KB "
            f"(budget {FLEET_BUDGET_S} s) {'OK' if ok else 'FAILED'}"
        )
        for name, path, params, budget in checks:
            began = time.perf_counter()
            response = client.get(path, params=params, headers=headers)
            elapsed = time.perf_counter() - began
            ok = response.status_code == 200 and elapsed <= budget
            failed |= not ok
            size = len(response.content) / 1024
            print(
                f"{name}: {elapsed:.2f} s, {size:.0f} KB (budget {budget} s) "
                f"{'OK' if ok else 'FAILED'}"
            )
    db.dispose()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
