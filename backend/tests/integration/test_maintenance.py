"""Maintenance of an equipment: recorded, left out of training, and asking for a new baseline."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from pmp.core import AuditLog, Database, Role, RoleAssignment, create_user
from pmp.modelling import (
    MaintenanceKind,
    MaintenanceSpec,
    ModelError,
    get_model,
    list_reviews,
    record_maintenance,
    run_training,
    start_training,
)
from pmp.registry import AssetLevel, AssetSpec, find_asset, upsert_asset
from tests.integration.test_api_writes import (  # noqa: F401  (api is a fixture)
    PASSWORD,
    _eq1,
    api,
)
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    T0,
    deployed,
)

pytestmark = pytest.mark.integration


def _asset_id(db: Database) -> int:
    with db.session() as s:
        asset = find_asset(s, "EQ-1")
    assert asset is not None
    return asset.id


def _work(start: float, end: float | None, **more: Any) -> dict[str, Any]:
    """Work between these days after T0."""
    return {
        "kind": "overhaul",
        "start_at": (T0 + timedelta(days=start)).isoformat(),
        "end_at": None if end is None else (T0 + timedelta(days=end)).isoformat(),
        **more,
    }


def test_training_leaves_out_the_time_of_a_fault(
    api: Any,  # noqa: F811
    deployed: Database,  # noqa: F811
    tmp_path: Path,
) -> None:
    client, h = api
    asset_id = _asset_id(deployed)
    url = f"/api/v1/assets/{asset_id}/maintenance"
    fault = (T0 + timedelta(days=1)).isoformat()
    recorded = client.post(url, json=_work(1.5, 2, fault_from=fault), headers=h["eng"])
    assert recorded.status_code == 201, recorded.text
    assert (recorded.json()["recorded_by"], recorded.json()["case_id"]) == ("eng", None)
    assert [e["id"] for e in client.get(url, headers=h["vera"]).json()] == [recorded.json()["id"]]

    preview = client.post("/api/v1/models/training-data", json=_eq1(), headers=h["eng"]).json()
    assert preview["cycles"] == 2 * 1440  # of the three days chosen
    assert [p["start"][:10] for p in preview["maintenance"]] == [fault[:10]]

    saved = client.post("/api/v1/models", json=_eq1(), headers=h["eng"]).json()
    with deployed.session() as s:
        view, _ = start_training(s, ACTOR, "EQ-1", "main", queue=False, confirmed_healthy=True)
    result = run_training(deployed, view.id, tmp_path)
    assert result["status"] == "Validated"
    version = client.get(f"/api/v1/models/{saved['id']}", headers=h["eng"]).json()["versions"][-1]
    assert version["metrics"]["training_cycles"] == 2 * 1440
    assert len(version["training_periods"]) == 1  # as it was chosen
    assert [p["start"][:10] for p in version["maintenance_periods"]] == [fault[:10]]


def test_work_that_changed_what_is_normal_asks_for_a_retrain(
    api: Any,  # noqa: F811
    deployed: Database,  # noqa: F811
) -> None:
    client, h = api
    url = f"/api/v1/assets/{_asset_id(deployed)}/maintenance"

    def asked() -> list[str]:
        with deployed.session() as s:
            return [r.reason for r in list_reviews(s) if r.source.value == "maintenance"]

    under_way = _work(3.5, None, new_baseline=True, description="New impeller")
    event = client.post(url, json=under_way, headers=h["eng"]).json()
    assert asked() == []  # nothing to retrain on yet
    one = f"/api/v1/maintenance/{event['id']}"
    done = {**under_way, "end_at": (T0 + timedelta(days=3.6)).isoformat()}
    assert client.put(one, json=done, headers=h["eng"]).status_code == 200
    client.put(one, json={**done, "description": "New impeller and seal"}, headers=h["eng"])
    assert len(asked()) == 1  # once for the work, however often it is corrected
    day = f"{T0 + timedelta(days=3.6):%d %b %Y}"
    assert asked() == [
        f"Overhaul (New impeller) changed what is normal. Retrain on operation after {day}."
    ]

    blocked = client.post("/api/v1/models/training-data", json=_eq1(), headers=h["eng"]).json()
    assert "nothing of the training period. Choose periods after " + day in blocked["blocked"]
    assert blocked["retained"] == 0
    assert blocked["excluded_removed"] == 0  # nothing was excluded on the trend
    with deployed.session() as s:
        assert get_model(s, "EQ-1", "main").in_service is not None
    client.post("/api/v1/models", json=_eq1(), headers=h["eng"])
    with (
        pytest.raises(ModelError, match="nothing of the training period"),
        deployed.session() as s,
    ):
        start_training(s, ACTOR, "EQ-1", "main", queue=False, confirmed_healthy=True)

    client.put(one, json={**done, "new_baseline": False}, headers=h["eng"])
    assert asked() == []
    client.put(one, json=done, headers=h["eng"])
    assert len(asked()) == 1
    assert client.delete(one, headers=h["eng"]).status_code == 204
    assert asked() == []
    assert client.get(url, headers=h["eng"]).json() == []
    with deployed.session() as s:
        kept = select(AuditLog.action).where(AuditLog.entity == "maintenance").order_by(AuditLog.id)
        assert s.scalars(kept).all()[-6:] == [
            *("create", "update", "update", "update", "update", "delete"),
        ]


def test_only_work_that_happened_is_recorded_by_those_who_may(
    api: Any,  # noqa: F811
    deployed: Database,  # noqa: F811
) -> None:
    client, h = api
    url = f"/api/v1/assets/{_asset_id(deployed)}/maintenance"
    assert client.post(url, json=_work(1, 2), headers=h["vera"]).status_code == 403
    for refused, why in (
        (_work(2, 1), "must end after it starts"),
        (_work(1, 2, fault_from=(T0 + timedelta(days=1.5)).isoformat()), "before the work starts"),
        (_work(1, 2, kind="other"), "Describe the work"),
        (_work(4000, None), "in the future"),
        (_work(1, 4000), "end is in the future"),
    ):
        answer = client.post(url, json=refused, headers=h["eng"])
        assert (answer.status_code, why in answer.text) == (400, True), answer.text
    assert client.post(url, json=_work(1, 2, kind="magic"), headers=h["eng"]).status_code == 400
    assert (
        client.put("/api/v1/maintenance/999", json=_work(1, 2), headers=h["eng"]).status_code == 404
    )
    recorded = client.post(url, json=_work(1, 2), headers=h["eng"]).json()["id"]
    with deployed.session() as s:
        upsert_asset(s, ACTOR, AssetSpec("SITE-Z", "Elsewhere", AssetLevel.SITE))
        elsewhere = find_asset(s, "SITE-Z")
        assert elsewhere is not None
        create_user(
            s,
            ACTOR,
            username="omar",
            display_name="omar",
            password=PASSWORD,
            assignments=[RoleAssignment(Role.MODEL_ENGINEER, elsewhere.id)],
        )
    sign_in = {"username": "omar", "password": PASSWORD}
    token = client.post("/api/v1/auth/token", json=sign_in).json()["access_token"]
    omar = {"Authorization": f"Bearer {token}"}
    # The same answer whether the number belongs to another unit or to nothing.
    for path in (f"/api/v1/maintenance/{recorded}", "/api/v1/maintenance/999999"):
        assert client.put(path, json=_work(1, 2), headers=omar).status_code == 404
        assert client.delete(path, headers=omar).status_code == 404
    with deployed.session() as s:
        plant = find_asset(s, "EQ-1")
        assert plant is not None
        assert plant.parent_id is not None
        with pytest.raises(ModelError, match="on the equipment"):
            record_maintenance(
                s,
                ACTOR,
                plant.parent_id,
                MaintenanceSpec(MaintenanceKind.REPAIR, LIVE, LIVE),
                now=LIVE + timedelta(days=1),
            )
