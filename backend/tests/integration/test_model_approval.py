"""A second engineer approves a version before it is deployed (plan step 7)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp import cli
from pmp.api import create_app
from pmp.core import Database, Role, RoleAssignment, Settings, create_user, get_settings
from tests.integration.test_model_lifecycle import (  # noqa: F401  (plant is a fixture)
    ACTOR,
    _trained,
    plant,
)

pytestmark = pytest.mark.integration
PASSWORD = "correct horse battery"
USERS = {"eng": Role.MODEL_ENGINEER, "amy": Role.MODEL_ENGINEER, "vera": Role.VIEWER}
RULES = {"di": {"warning": 95, "alert": 130}, "sensors": []}


class Api:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def __call__(self, user: str, method: str, path: str, status: int, **json: Any) -> Any:
        token = self.client.post(
            "/api/v1/auth/token", json={"username": user, "password": PASSWORD}
        ).json()["access_token"]
        answer = self.client.request(
            method,
            f"/api/v1{path}",
            headers={"Authorization": f"Bearer {token}"},
            json=json or None,
        )
        assert answer.status_code == status, answer.text
        return answer.json()


@pytest.fixture
def users(plant: Database, tmp_path: Path) -> dict[str, int]:  # noqa: F811
    _trained(plant, tmp_path)
    with plant.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        ids = {
            name: create_user(
                s,
                ACTOR,
                username=name,
                display_name=name,
                password=PASSWORD,
                assignments=[RoleAssignment(role)],
            ).id
            for name, role in USERS.items()
        }
    return ids


def _client(db: Database, database_url: str, folder: Path, **settings: Any) -> TestClient:
    made = Settings(
        database_url=database_url,
        artefact_dir=folder,
        _env_file=None,
        **settings,
    )
    return TestClient(create_app(settings=made, database=db), base_url="https://t")


@pytest.fixture
def api(
    plant: Database,  # noqa: F811
    users: dict[str, int],
    database_url: str,
    tmp_path: Path,
) -> Iterator[Api]:
    with _client(plant, database_url, tmp_path) as client:
        yield Api(client)


def _only(api: Api, user: str = "eng") -> tuple[int, int, dict[str, Any]]:
    (model,) = api(user, "GET", "/models", 200)
    detail = api(user, "GET", f"/models/{model['id']}", 200)
    return model["id"], model["latest"]["id"], detail


def test_a_version_is_deployed_with_the_limits_a_second_engineer_approved(api: Api) -> None:
    model_id, version, detail = _only(api)
    assert (detail["approval_required"], detail["approval"]) == (True, "none")
    refused = api("eng", "POST", f"/versions/{version}/deploy", 409)
    assert "approval of a second engineer" in refused["detail"]
    api("amy", "POST", f"/versions/{version}/approval", 400, requested_at="2026-06-01T00:00Z")

    noisy = {"di": {"warning": 0.001, "alert": 0.002}, "sensors": []}
    refused = api("eng", "POST", f"/versions/{version}/approval-request", 400, rules=noisy)
    assert "false alert" in refused["detail"]
    refused = api(
        "eng", "POST", f"/versions/{version}/approval-request", 400, rules={"sensors": []}
    )
    assert "Deviation Index" in refused["detail"]
    api("vera", "POST", f"/versions/{version}/approval-request", 403, rules=RULES)

    path = f"/versions/{version}/approval-request"
    first = api("eng", "POST", path, 200, rules=RULES, note="Trained on May")
    assert first["approval"] == "requested"
    asked = first["versions"][0]["approval"]
    assert (asked["requested_by"], asked["note"]) == ("eng", "Trained on May")
    assert asked["rules"]["di"]["warning"] == 95
    # The model's own limits, which a version in service would use, have not changed.
    assert [r["warning"] for r in first["alert_rules"]] == [90]

    for user, own_request in (("eng", True), ("amy", False)):
        (listed,) = api(user, "GET", "/models", 200)
        assert listed["approval_request"] == {"at": asked["requested_at"], "own": own_request}

    assert "second engineer" in asked["cannot_approve"]
    own = api(
        "eng", "POST", f"/versions/{version}/approval", 400, requested_at=asked["requested_at"]
    )
    assert "you asked for the approval" in own["detail"]
    _, _, seen = _only(api, "vera")
    assert seen["versions"][0]["approval"]["cannot_approve"] == "Your role cannot approve models"
    api("vera", "POST", f"/versions/{version}/approval", 403, requested_at=asked["requested_at"])

    # The request is replaced while the second engineer reads it.
    again = api("eng", "POST", path, 200, rules={**RULES, "di": {"warning": 96, "alert": 131}})
    stale = api(
        "amy", "POST", f"/versions/{version}/approval", 400, requested_at=asked["requested_at"]
    )
    assert "changed since you opened it" in stale["detail"]
    api("eng", "POST", f"/versions/{version}/deploy", 409)

    now = again["versions"][0]["approval"]["requested_at"]
    done = api("amy", "POST", f"/versions/{version}/approval", 200, requested_at=now, note="Agreed")
    assert done["approval"] == "approved"
    given = done["versions"][0]["approval"]
    assert (given["approved_by"], given["approval_note"]) == ("amy", "Agreed")
    api("amy", "POST", f"/versions/{version}/approval", 400, requested_at=now)

    live = api("eng", "POST", f"/versions/{version}/deploy", 200)
    assert live["in_service"]["id"] == version
    assert live["approval"] is None
    assert [(r["warning"], r["alert"]) for r in live["alert_rules"]] == [(96, 131)]
    assert api("eng", "GET", f"/models/{model_id}", 200)["versions"][0]["approval"]


def test_new_limits_for_the_version_in_service_need_the_second_engineer(
    api: Api,
    plant: Database,  # noqa: F811
    users: dict[str, int],
) -> None:
    model_id, version, _ = _only(api)
    request = f"/versions/{version}/approval-request"
    asked = api("eng", "POST", request, 200, rules=RULES)
    at = asked["versions"][0]["approval"]["requested_at"]
    api("amy", "POST", f"/versions/{version}/approval", 200, requested_at=at)
    api("eng", "POST", f"/versions/{version}/deploy", 200)

    # Not directly, whatever the way in; the same limits again are no change.
    quiet = {"di": {"warning": 200, "alert": 300}, "sensors": []}
    refused = api("eng", "PUT", f"/models/{model_id}/alert-rules", 400, **quiet)
    assert "approval of a second engineer" in refused["detail"]
    api("eng", "PUT", f"/models/{model_id}/alert-rules", 200, **RULES)
    assert "in force already" in api("eng", "POST", request, 400, rules=RULES)["detail"]

    asked = api("eng", "POST", request, 200, rules=quiet, note="new seal")
    assert (asked["limits_requested"], asked["approval"]) == (True, None)
    # The list says since when it waits, and who asked is not asked to approve.
    for user, own in (("amy", False), ("eng", True)):
        (listed,) = api(user, "GET", "/models", 200)
        assert (listed["limits_requested"], listed["approval_request"]) == (True, None)
        since = asked["versions"][0]["approval"]["requested_at"]
        assert listed["limits_request"] == {"at": since, "own": own}
    assert [(r["warning"], r["alert"]) for r in asked["alert_rules"]] == [(95, 130)]  # not yet
    at = asked["versions"][0]["approval"]["requested_at"]
    own = api("eng", "POST", f"/versions/{version}/approval", 400, requested_at=at)
    assert "you asked for the approval" in own["detail"]

    # Declined, the limits stay; asked again and approved, they are in force at once.
    declined = api("amy", "DELETE", request, 200)
    assert (declined["limits_requested"], declined["versions"][0]["approval"]) == (False, None)
    assert [(r["warning"], r["alert"]) for r in declined["alert_rules"]] == [(95, 130)]
    api("amy", "DELETE", request, 400)
    asked = api("eng", "POST", request, 200, rules=quiet)
    at = asked["versions"][0]["approval"]["requested_at"]
    done = api("amy", "POST", f"/versions/{version}/approval", 200, requested_at=at)
    assert [(r["warning"], r["alert"]) for r in done["alert_rules"]] == [(200, 300)]
    assert not done["limits_requested"]
    assert done["in_service"]["id"] == version
    api("amy", "DELETE", request, 400)  # approved: nothing waits


def test_the_engineer_who_built_a_version_cannot_approve_it(
    api: Api,
    plant: Database,  # noqa: F811
    users: dict[str, int],
) -> None:
    _, version, _ = _only(api)
    asked = api("eng", "POST", f"/versions/{version}/approval-request", 200, rules=RULES)
    at = asked["versions"][0]["approval"]["requested_at"]
    for column in ("created_by", "healthy_confirmed_by"):
        with plant.session() as s:
            s.execute(
                text("UPDATE model_version SET created_by = NULL, healthy_confirmed_by = NULL")
            )
            s.execute(text(f"UPDATE model_version SET {column} = :u"), {"u": users["amy"]})
        api("amy", "POST", f"/versions/{version}/approval", 400, requested_at=at)


def test_a_new_version_needs_its_own_approval(
    api: Api,
    plant: Database,  # noqa: F811
    tmp_path: Path,
) -> None:
    _, version, _ = _only(api)
    asked = api("eng", "POST", f"/versions/{version}/approval-request", 200, rules=RULES)
    at = asked["versions"][0]["approval"]["requested_at"]
    api("amy", "POST", f"/versions/{version}/approval", 200, requested_at=at)
    api("eng", "POST", f"/versions/{version}/reject", 200)

    _trained(plant, tmp_path)  # the same definition, trained again
    _, again, detail = _only(api)
    assert (again > version, detail["approval"]) == (True, "none")
    api("eng", "POST", f"/versions/{again}/deploy", 409)


def test_a_plant_with_one_engineer_can_switch_the_step_off(
    plant: Database,  # noqa: F811
    users: dict[str, int],
    database_url: str,
    tmp_path: Path,
) -> None:
    with _client(plant, database_url, tmp_path, model_approval=False) as client:
        api = Api(client)
        _, version, detail = _only(api)
        assert (detail["approval_required"], detail["approval"]) == (False, None)
        live = api("eng", "POST", f"/versions/{version}/deploy", 200)
    assert [r["warning"] for r in live["alert_rules"]] == [90]


def test_the_command_line_needs_the_approval_or_records_its_absence(
    plant: Database,  # noqa: F811
    users: dict[str, int],
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PMP_DATABASE_URL", database_url)
    get_settings.cache_clear()

    def deploy(*extra: str) -> int:
        with pytest.raises(SystemExit) as stopped:
            cli.main(["model", "deploy", "EQ-1", "main", *extra])
        return int(stopped.value.code or 0)

    try:
        assert deploy() == 1
        assert "approval of a second engineer" in "".join(capsys.readouterr())
        assert deploy("--without-approval") == 0
    finally:
        get_settings.cache_clear()
    with plant.session() as s:
        actions = s.scalars(
            text("SELECT action FROM audit_log WHERE entity = 'model_version' ORDER BY id DESC")
        ).all()
    assert list(actions[:2]) == ["deploy", "deploy_without_approval"]
