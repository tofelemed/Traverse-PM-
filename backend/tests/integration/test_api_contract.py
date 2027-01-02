"""The API contract (plan 5.2c; FR-API-01, ARC §7.3).

1. /api/v1/openapi.json is a valid OpenAPI 3.1 document.
2. Every documented operation is called at least once in a realistic flow, and every JSON
   response body matches the schema the document gives for its status code. So the
   document and the API cannot drift apart: an endpoint added without a call here, or a
   response that no longer matches its schema, fails this test.
3. The ARC §9.2 role matrix at every endpoint (FR-SEC-01, AC-07; plan 6.7): every
   operation is classified by the permission it needs, and each call the flow made is
   made again as every role the matrix refuses, which must get 403.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate
from sqlalchemy import text

import pmp
from pmp.api import create_app
from pmp.core import (
    MATRIX,
    Actor,
    Database,
    JobRegistry,
    Permission,
    Role,
    RoleAssignment,
    Settings,
    Worker,
    create_user,
)
from pmp.demo import VALVES, valve_messages
from pmp.ingestion import BACKFILL_JOB, make_backfill_handler
from pmp.loops import handle_message as handle_loop_message
from pmp.modelling import save_comparison
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    RoleSpec,
    create_role,
    find_asset,
    upsert_asset,
    upsert_asset_type,
    upsert_role,
)
from tests.integration.test_alerts import _raise_alert
from tests.integration.test_prognostics import seed_di_ramp
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration
PASSWORD = "correct horse battery"
DATA = Path(__file__).parents[3] / "data" / "demo"


# The permission each operation needs (ARC §9.2); None: any signed-in user or no sign-in
# (reads are VIEW, filtered by scope), "key": an API key.
V, A = Permission.VIEW, Permission.ALERT_ACTIONS
PERMISSIONS: dict[tuple[str, str], Permission | str | None] = {
    ("GET", "/healthz"): None,
    ("GET", "/readyz"): None,
    ("GET", "/metrics"): None,  # internal network only (the proxy blocks it)
    ("POST", "/api/v1/auth/login"): None,
    ("POST", "/api/v1/auth/token"): None,
    ("POST", "/api/v1/auth/logout"): None,
    ("GET", "/api/v1/auth/me"): None,
    ("POST", "/api/v1/auth/password"): None,
    ("GET", "/api/v1/api-keys"): Permission.ADMINISTRATION,
    ("POST", "/api/v1/api-keys"): Permission.ADMINISTRATION,
    ("PATCH", "/api/v1/api-keys/{key_id}"): Permission.ADMINISTRATION,
    ("POST", "/api/v1/api-keys/{key_id}/revoke"): Permission.ADMINISTRATION,
    ("POST", "/api/v1/api-keys/{key_id}/rotate"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/audit"): Permission.AUDIT_LOG,
    ("GET", "/api/v1/audit/entities"): Permission.AUDIT_LOG,
    ("GET", "/api/v1/plant/currency"): V,
    ("PUT", "/api/v1/plant/currency"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/plant/time-zone"): V,
    ("PUT", "/api/v1/plant/time-zone"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/audit.csv"): Permission.AUDIT_LOG,
    ("GET", "/api/v1/retention"): Permission.ADMINISTRATION,
    ("PUT", "/api/v1/retention"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/assets"): V,
    ("POST", "/api/v1/assets"): Permission.REGISTRY,
    ("POST", "/api/v1/equipment"): Permission.REGISTRY,
    ("GET", "/api/v1/reports/indicators"): V,
    ("GET", "/api/v1/reports/breakdown"): V,
    ("GET", "/api/v1/reports/repeated-findings"): V,
    ("GET", "/api/v1/reports/open-risk"): V,
    ("GET", "/api/v1/reports/alert-quality"): V,
    ("GET", "/api/v1/criticality/proposal"): V,
    ("GET", "/api/v1/assets/{asset_id}"): V,
    ("PATCH", "/api/v1/assets/{asset_id}"): Permission.REGISTRY,
    ("GET", "/api/v1/tags"): V,
    ("POST", "/api/v1/tags"): Permission.REGISTRY,
    ("PATCH", "/api/v1/tags/{tag_id}"): Permission.REGISTRY,
    ("DELETE", "/api/v1/tags/{tag_id}"): Permission.REGISTRY,
    ("POST", "/api/v1/tags/import"): Permission.REGISTRY,
    ("GET", "/api/v1/asset-types"): V,
    ("GET", "/api/v1/roles"): V,
    ("GET", "/api/v1/roles.csv"): V,
    ("GET", "/api/v1/gateway-sources"): Permission.REGISTRY,
    ("POST", "/api/v1/gateway-sources"): Permission.REGISTRY,
    ("PATCH", "/api/v1/gateway-sources/{code}"): Permission.REGISTRY,
    ("DELETE", "/api/v1/gateway-sources/{code}"): Permission.REGISTRY,
    ("POST", "/api/v1/asset-types/{type_id}/retire"): Permission.REGISTRY,
    ("POST", "/api/v1/asset-types/{type_id}/restore"): Permission.REGISTRY,
    ("POST", "/api/v1/roles/{code}/retire"): Permission.REGISTRY,
    ("POST", "/api/v1/roles/{code}/restore"): Permission.REGISTRY,
    ("GET", "/api/v1/units"): V,
    ("GET", "/api/v1/reference/iso14224"): V,
    ("GET", "/api/v1/unmapped-tags"): Permission.REGISTRY,
    ("GET", "/api/v1/calculated-values"): V,
    ("GET", "/api/v1/calculated-values/choices"): Permission.REGISTRY,
    ("POST", "/api/v1/calculated-values/preview"): Permission.REGISTRY,
    ("POST", "/api/v1/calculated-values"): Permission.REGISTRY,
    ("PUT", "/api/v1/calculated-values/{tag_id}"): Permission.REGISTRY,
    ("DELETE", "/api/v1/calculated-values/{tag_id}"): Permission.REGISTRY,
    ("GET", "/api/v1/assets/{asset_id}/comparison"): V,
    ("GET", "/api/v1/tags/coverage"): V,
    ("GET", "/api/v1/tags/{tag_id}/trend"): V,
    ("POST", "/api/v1/unmapped-tags/promote"): Permission.REGISTRY,
    ("GET", "/api/v1/sensors/health"): V,
    ("POST", "/api/v1/sensors/{tag_id}/exclusions"): Permission.SENSOR_EXCLUSION,
    ("POST", "/api/v1/sensor-exclusions/{exclusion_id}/end"): Permission.SENSOR_EXCLUSION,
    ("GET", "/api/v1/sensor-exclusions"): V,
    ("GET", "/api/v1/library"): V,
    ("GET", "/api/v1/library/coverage"): V,
    ("GET", "/api/v1/library/{mode_id}/versions"): V,
    ("GET", "/api/v1/library.json"): V,
    ("POST", "/api/v1/library/import"): Permission.FAILURE_MODES,
    ("POST", "/api/v1/library"): Permission.FAILURE_MODES,
    ("PUT", "/api/v1/library"): Permission.FAILURE_MODES,
    ("PUT", "/api/v1/library/{mode_id}/lead-time"): Permission.FAILURE_MODES,
    ("POST", "/api/v1/library/{mode_id}/retire"): Permission.FAILURE_MODES,
    ("GET", "/api/v1/models/{model_id}/diagnostics"): V,
    ("POST", "/api/v1/forecasts"): Permission.RUN_FORECASTS,
    ("GET", "/api/v1/forecasts"): V,
    ("GET", "/api/v1/model-reviews"): V,
    ("POST", "/api/v1/models/{model_id}/reviews"): A,
    ("GET", "/api/v1/models/{model_id}/comparisons"): V,
    ("POST", "/api/v1/model-reviews/{review_id}/resolve"): Permission.MODELS,
    ("GET", "/api/v1/forecasts/{forecast_id}"): V,
    ("GET", "/api/v1/cases"): V,
    ("POST", "/api/v1/cases"): Permission.MANAGE_CASES,
    ("POST", "/api/v1/cases/failures"): Permission.MANAGE_CASES,
    ("GET", "/api/v1/cases/totals"): V,
    ("GET", "/api/v1/cases/{case_id}"): V,
    ("PATCH", "/api/v1/cases/{case_id}"): Permission.MANAGE_CASES,
    ("GET", "/api/v1/cases/{case_id}/effect"): V,
    ("GET", "/api/v1/cases/similar"): V,
    ("GET", "/api/v1/cases/{case_id}/people"): V,
    ("GET", "/api/v1/assets/{asset_id}/people"): V,
    ("GET", "/api/v1/assets/{asset_id}/maintenance"): V,
    ("POST", "/api/v1/assets/{asset_id}/maintenance"): Permission.RECORD_MAINTENANCE,
    ("PUT", "/api/v1/maintenance/{event_id}"): Permission.RECORD_MAINTENANCE,
    ("DELETE", "/api/v1/maintenance/{event_id}"): Permission.RECORD_MAINTENANCE,
    ("GET", "/api/v1/outages"): V,
    ("POST", "/api/v1/assets/{asset_id}/outages"): Permission.PLAN_OUTAGE,
    ("PATCH", "/api/v1/outages/{outage_id}"): Permission.PLAN_OUTAGE,
    ("DELETE", "/api/v1/outages/{outage_id}"): Permission.PLAN_OUTAGE,
    ("POST", "/api/v1/outages/{outage_id}/end"): Permission.PLAN_OUTAGE,
    ("GET", "/api/v1/assets/{asset_id}/loops"): V,
    ("GET", "/api/v1/assets/{asset_id}/loops/choices"): Permission.REGISTRY,
    ("PUT", "/api/v1/assets/{asset_id}/loops"): Permission.REGISTRY,
    ("POST", "/api/v1/cases/{case_id}/transition"): Permission.MANAGE_CASES,
    ("POST", "/api/v1/cases/{case_id}/alerts"): Permission.MANAGE_CASES,
    ("POST", "/api/v1/cases/{case_id}/activities"): Permission.OBSERVE,
    ("POST", "/api/v1/cases/{case_id}/tasks"): Permission.WORK_ON_CASES,
    ("GET", "/api/v1/actions"): V,
    ("PATCH", "/api/v1/cases/{case_id}/actions/{action_id}"): Permission.WORK_ON_CASES,
    ("POST", "/api/v1/cases/{case_id}/actions/{action_id}/done"): Permission.WORK_ON_CASES,
    ("POST", "/api/v1/cases/{case_id}/actions/{action_id}/reopen"): Permission.WORK_ON_CASES,
    ("POST", "/api/v1/cases/{case_id}/attachments"): Permission.WORK_ON_CASES,
    ("GET", "/api/v1/cases/{case_id}/attachments/{attachment_id}"): V,
    ("POST", "/api/v1/cases/{case_id}/close"): Permission.WORK_ON_CASES,
    ("GET", "/api/v1/model-templates"): V,
    ("GET", "/api/v1/model-templates/{template_id}"): V,
    ("POST", "/api/v1/model-templates"): Permission.MODELS,
    ("PUT", "/api/v1/model-templates"): Permission.MODELS,
    ("POST", "/api/v1/model-templates/{template_id}/apply"): Permission.MODELS,
    ("DELETE", "/api/v1/model-templates/{template_id}"): Permission.MODELS,
    ("GET", "/api/v1/equipment-packs/{asset_type}"): V,
    ("POST", "/api/v1/equipment-packs"): Permission.REGISTRY,
    ("GET", "/api/v1/standard-content"): Permission.FAILURE_MODES,
    ("POST", "/api/v1/standard-content"): Permission.FAILURE_MODES,
    ("GET", "/api/v1/versions/{version_id}/template-draft"): V,
    ("GET", "/api/v1/notifications/events"): V,
    ("GET", "/api/v1/notifications/subscriptions"): Permission.OWN_SUBSCRIPTIONS,
    ("POST", "/api/v1/notifications/subscriptions"): Permission.OWN_SUBSCRIPTIONS,
    ("PUT", "/api/v1/notifications/subscriptions/{subscription_id}"): (
        Permission.OWN_SUBSCRIPTIONS
    ),
    ("DELETE", "/api/v1/notifications/subscriptions/{subscription_id}"): (
        Permission.OWN_SUBSCRIPTIONS
    ),
    ("GET", "/api/v1/notifications/log"): Permission.ADMINISTRATION,
    ("POST", "/api/v1/notifications/test"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/alerts/settings"): V,
    ("GET", "/api/v1/models/{model_id}/versions"): V,
    ("GET", "/api/v1/asset-types/{type_id}/roles"): V,
    ("GET", "/api/v1/models"): V,
    ("POST", "/api/v1/models"): Permission.MODELS,
    ("GET", "/api/v1/models/{model_id}"): V,
    ("GET", "/api/v1/models/scores"): V,
    ("GET", "/api/v1/models/{model_id}/scores"): V,
    ("GET", "/api/v1/models/{model_id}/outputs"): V,
    ("GET", "/api/v1/models/{model_id}/status-periods"): V,
    ("GET", "/api/v1/models/{model_id}/latest"): V,
    ("GET", "/api/v1/models/{model_id}/starts"): V,
    ("GET", "/api/v1/models/{model_id}/starts/curve"): V,
    ("POST", "/api/v1/models/training-data"): Permission.MODELS,
    ("PUT", "/api/v1/models/{model_id}/alert-rules"): Permission.MODELS,
    ("POST", "/api/v1/models/{model_id}/versions"): Permission.MODELS,
    ("POST", "/api/v1/versions/{version_id}/{action}"): Permission.MODELS,
    ("POST", "/api/v1/versions/{version_id}/rescore"): Permission.MODELS,
    ("POST", "/api/v1/versions/{version_id}/approval-request"): Permission.MODELS,
    ("DELETE", "/api/v1/versions/{version_id}/approval-request"): Permission.MODELS,
    ("POST", "/api/v1/versions/{version_id}/approval"): Permission.MODELS,
    ("GET", "/api/v1/versions/{version_id}/shadow"): V,
    ("POST", "/api/v1/versions/{version_id}/false-alerts"): V,
    ("POST", "/api/v1/versions/{version_id}/suggested-limits"): V,
    ("GET", "/api/v1/alerts"): V,
    ("GET", "/api/v1/alerts/{alert_id}"): V,
    ("POST", "/api/v1/alerts/ack"): A,
    ("POST", "/api/v1/alerts/judge"): A,
    ("POST", "/api/v1/alerts/shelve"): A,
    ("POST", "/api/v1/alerts/unshelve"): A,
    ("POST", "/api/v1/alerts/{alert_id}/ack"): A,
    ("POST", "/api/v1/alerts/{alert_id}/observations"): Permission.OBSERVE,
    ("POST", "/api/v1/alerts/{alert_id}/shelve"): A,
    ("POST", "/api/v1/alerts/{alert_id}/unshelve"): A,
    ("GET", "/api/v1/priority-matrix"): V,
    ("PUT", "/api/v1/priority-matrix"): Permission.MODELS,  # decision 5.1
    ("GET", "/api/v1/fleet/kpis"): V,
    ("GET", "/api/v1/dq/rules"): V,
    ("POST", "/api/v1/dq/rules/preview"): Permission.DATA_QUALITY_RULES,
    ("PUT", "/api/v1/dq/rules"): Permission.DATA_QUALITY_RULES,
    ("GET", "/api/v1/users"): Permission.ADMINISTRATION,
    ("POST", "/api/v1/users"): Permission.ADMINISTRATION,
    ("PATCH", "/api/v1/users/{user_id}"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/events"): V,
    ("POST", "/api/v1/ingest/samples"): "key",
    ("POST", "/api/v1/ingest/backfill"): Permission.REGISTRY,  # or an ingest key
    ("GET", "/api/v1/ingest/backfill"): Permission.REGISTRY,
    ("POST", "/api/v1/ingest/backfill/{upload_id}/load"): Permission.REGISTRY,
    ("GET", "/api/v1/ingest/history-connections"): Permission.REGISTRY,
    ("POST", "/api/v1/ingest/history-connections/{name}/test"): Permission.REGISTRY,
    ("GET", "/api/v1/ingest/history-connections/{name}/tags"): Permission.REGISTRY,
    ("POST", "/api/v1/ingest/history-connections/{name}/import"): Permission.REGISTRY,
    ("GET", "/api/v1/import-profiles"): Permission.REGISTRY,
    ("GET", "/api/v1/import-profiles/units"): V,
    ("POST", "/api/v1/import-profiles"): Permission.REGISTRY,
    ("PUT", "/api/v1/import-profiles/{profile_id}"): Permission.REGISTRY,
    ("DELETE", "/api/v1/import-profiles/{profile_id}"): Permission.REGISTRY,
    ("GET", "/api/v1/jobs/{job_id}"): V,
    ("GET", "/api/v1/ingest/health"): Permission.REGISTRY,
    ("GET", "/api/v1/ops/alerts"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/results/health"): "key",  # results-read
    ("GET", "/api/v1/results/alerts"): "key",
    ("GET", "/api/v1/results/forecast"): "key",
    ("GET", "/api/v1/ingest/rejects"): Permission.REGISTRY,
    ("POST", "/api/v1/ingest/broker/test"): Permission.ADMINISTRATION,
    ("GET", "/api/v1/notifications/preferences"): V,
    ("PUT", "/api/v1/notifications/preferences"): Permission.OWN_SUBSCRIPTIONS,
}


@dataclass(frozen=True)
class Made:
    """A call the flow made as the signed-in user, to make again as other roles."""

    method: str
    url: str
    template: str
    kwargs: dict[str, Any]


# What changes no configuration or record of the plant, and so leaves no entry in the audit
# log; a case keeps its own history.
NOT_AUDITED = {
    *(
        (method, f"/api/v1/cases/{{case_id}}/{path}")
        for method, path in (
            ("POST", "alerts"),
            ("POST", "attachments"),
            ("POST", "tasks"),
            ("PATCH", "actions/{action_id}"),
            ("POST", "actions/{action_id}/reopen"),
        )
    ),
    ("POST", "/api/v1/calculated-values/preview"),  # calculates, and stores nothing
    # data, recorded as jobs and samples
    ("POST", "/api/v1/ingest/samples"),
    ("POST", "/api/v1/ingest/backfill"),
    # calculations and checks
    ("POST", "/api/v1/dq/rules/preview"),
    ("POST", "/api/v1/forecasts"),
    ("POST", "/api/v1/ingest/broker/test"),
    ("POST", "/api/v1/ingest/history-connections/{name}/test"),
    ("POST", "/api/v1/models/training-data"),
    ("POST", "/api/v1/versions/{version_id}/false-alerts"),
    ("POST", "/api/v1/versions/{version_id}/suggested-limits"),
    ("POST", "/api/v1/auth/logout"),
    # only previewed here: what it creates are models, by the code of POST /models
    ("POST", "/api/v1/model-templates/{template_id}/apply"),
}


class Recorder:
    """Calls the API, remembers which documented operation answered, and checks the body and
    that a change left its entry in the audit log (AC-07)."""

    def __init__(self, client: TestClient, schema: dict[str, Any], db: Database) -> None:
        self.client, self.schema, self.db = client, schema, db
        self.changed: set[tuple[str, str]] = set()
        self.audited: set[tuple[str, str]] = set()
        self.called: set[tuple[str, str]] = set()
        self.made: list[Made] = []
        self.headers: dict[str, str] = {}

    def __call__(self, method: str, url: str, expect: int, **kwargs: Any) -> Any:
        own_headers = kwargs.pop("headers", {})
        headers = {**self.headers, **own_headers}
        entries = self._audit_entries()
        response = self.client.request(method, url, headers=headers, **kwargs)
        assert response.status_code == expect, (method, url, response.text)
        template = self._template(method, url)
        if method != "GET" and expect < 300:
            self.changed.add((method, template))
            if self._audit_entries() > entries:
                self.audited.add((method, template))
        self.called.add((method, template))
        self._check(method, template, response)
        if 200 <= expect < 300 and not own_headers and "Authorization" in self.headers:
            self.made.append(Made(method, url, template, dict(kwargs)))
        return response

    def _audit_entries(self) -> int:
        with self.db.session() as s:
            return int(s.execute(text("SELECT coalesce(max(id), 0) FROM audit_log")).scalar_one())

    def _template(self, method: str, url: str) -> str:
        """The documented path that answers: literal segments win over parameters."""
        path = url.split("?")[0]
        candidates = [
            template
            for template, operations in self.schema["paths"].items()
            if method.lower() in operations
            and re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", template), path)
        ]
        assert candidates, f"No documented operation for {method} {url}"
        return str(min(candidates, key=lambda t: t.count("{")))

    def _check(self, method: str, template: str, response: Any) -> None:
        operation = self.schema["paths"][template][method.lower()]
        documented = operation["responses"].get(str(response.status_code))
        documented = documented or operation["responses"]["default"]
        content_type = response.headers.get("content-type", "").split(";")[0]
        if response.status_code == 204:
            assert not response.content, f"{method} {template}: 204 with a body"
            return
        if content_type not in ("application/json", "application/problem+json"):
            return
        body_schema = documented.get("content", {}).get(content_type, {}).get("schema")
        assert body_schema is not None, f"{method} {template} {response.status_code} undocumented"
        validator = Draft202012Validator({**body_schema, "components": self.schema["components"]})
        errors = sorted(validator.iter_errors(response.json()), key=str)
        assert not errors, f"{method} {template}: {errors[0].message}"


def _history_file(directory: Path) -> Path:
    path = directory / "history.toml"
    path.write_text(
        """
[archive]
kind = "sql"
source = "gw-1"
url_env = "HISTORY_URL"
query = "SELECT now(), 1.0 WHERE :tag = '' AND now() BETWEEN :start AND :end"
find_query = "SELECT 'EQ1.T1', 'bar' WHERE 'EQ1.T1' LIKE :pattern"
"""
    )
    return path


@pytest.fixture
def api(
    request: pytest.FixtureRequest,
    database_url: str,
    application_url: str,
    application: Database,
    tmp_path: Path,
) -> Iterator[tuple[Recorder, Database, Path]]:
    """Every route is served with the application's own database account (SEC-10)."""
    db: Database = request.getfixturevalue("deployed")
    with db.session() as s:
        s.execute(text("TRUNCATE app_user, api_key RESTART IDENTITY CASCADE"))
        s.execute(text("TRUNCATE unmapped_tag, ingest_source"))
        create_user(
            s,
            ACTOR,
            username="root",
            display_name="Root",
            password=PASSWORD,
            assignments=[RoleAssignment(Role.ADMINISTRATOR), RoleAssignment(Role.MODEL_ENGINEER)],
        )
    settings = Settings(
        database_url=application_url,
        artefact_dir=tmp_path,
        history_file=_history_file(tmp_path),
        api_docs=True,
        login_failures_per_minute=100,
        _env_file=None,
    )
    request.getfixturevalue("monkeypatch").setenv("HISTORY_URL", database_url)
    app = create_app(settings=settings, database=application)
    with TestClient(app, base_url="https://t") as client:
        schema = client.get("/api/v1/openapi.json").json()
        yield Recorder(client, schema, db), db, tmp_path


def test_the_document_is_valid_openapi_3_1(api: tuple[Recorder, Database, Path]) -> None:
    call, _, _ = api
    assert call.schema["openapi"].startswith("3.1")
    validate(call.schema)
    for path in call.schema["paths"].values():
        for operation in path.values():
            assert "422" not in operation["responses"]  # the API answers 400 (problem details)


# What belongs to the user or to no part of the plant: open to a role for one unit.
NOT_ABOUT_EQUIPMENT = {
    "/metrics",  # not through the proxy
    "/api/v1/notifications/subscriptions",
    "/api/v1/notifications/subscriptions/{subscription_id}",
    "/api/v1/notifications/preferences",
}
PLANT = re.compile(r"EQ-?1|SITE-A|gw-1")  # the equipment, its tags, its site and its gateway


def _nothing_leaks_to_another_unit(call: Recorder, db: Database) -> None:
    """Every call again, by someone with every role for one other unit: refused, unknown, or
    an answer that names nothing of this part of the plant (FR-SEC-02)."""
    with db.session() as s:
        upsert_asset(s, ACTOR, AssetSpec("ELSEWHERE", "Elsewhere", AssetLevel.SITE))
        elsewhere = find_asset(s, "ELSEWHERE")
        assert elsewhere is not None
        create_user(
            s,
            ACTOR,
            username="limited",
            display_name="Limited",
            password=PASSWORD,
            assignments=[RoleAssignment(role, elsewhere.id) for role in Role],
        )
    answer = call.client.post(
        "/api/v1/auth/token", json={"username": "limited", "password": PASSWORD}
    )
    headers = {"Authorization": f"Bearer {answer.json()['access_token']}"}
    open_to_them, leaks = set(), []
    for made in call.made:
        if "/auth/" in made.template or made.template == "/api/v1/events":
            continue
        response = call.client.request(made.method, made.url, headers=headers, **made.kwargs)
        if response.status_code in (403, 404):
            continue
        open_to_them.add(made.template)
        read_only = made.method == "GET" and response.status_code == 200
        if made.template in NOT_ABOUT_EQUIPMENT or (read_only and not PLANT.search(response.text)):
            continue
        leaks.append((made.method, made.url, response.status_code, response.text[:200]))
    assert not leaks, leaks
    own = ("subscriptions", "preferences")  # what such a user must be able to do
    assert {f"/api/v1/notifications/{x}" for x in own} <= open_to_them


def test_every_operation_is_exercised_and_matches_its_schema(
    api: tuple[Recorder, Database, Path],
) -> None:
    call, db, tmp_path = api
    v1 = "/api/v1"
    call("GET", "/healthz", 200)
    call("GET", "/readyz", 200)

    # sign in: cookie, then token (used from here on)
    login = call("POST", f"{v1}/auth/login", 200, json={"username": "root", "password": PASSWORD})
    csrf = login.json()["csrf_token"]
    token = call("POST", f"{v1}/auth/token", 200, json={"username": "root", "password": PASSWORD})
    call.client.cookies.clear()
    call.headers = {"Authorization": f"Bearer {token.json()['access_token']}"}
    assert csrf
    call("GET", f"{v1}/auth/me", 200)
    call("GET", f"{v1}/assets", 401, headers={"Authorization": "Bearer nonsense"})

    # API keys and ingestion
    issued = call("POST", f"{v1}/api-keys", 201, json={"name": "gw", "scope": "ingest"}).json()
    rotated = call("POST", f"{v1}/api-keys/{issued['id']}/rotate", 201).json()
    call("POST", f"{v1}/api-keys/{issued['id']}/revoke", 204)
    call("GET", f"{v1}/api-keys", 200)
    mine = f"{v1}/api-keys/{rotated['id']}"
    assert call("PATCH", mine, 200, json={"sources": ["GW-1"]}).json()["sources"] == ["gw-1"]
    call("PATCH", mine, 400, json={"sources": ["unknown"]})
    call("PATCH", mine, 200, json={"sources": None})
    key = {"Authorization": f"ApiKey {rotated['key']}"}
    now = datetime.now(UTC).replace(microsecond=0)
    batch = {
        "source": "gw-1",
        "samples": [
            {"tag": "EQ1.T1", "ts": now.isoformat(), "v": 100.0},
            {"tag": "EQ1.NEW", "ts": now.isoformat(), "v": 1.0},
        ],
    }
    call("POST", f"{v1}/ingest/samples", 202, json=batch, headers=key)
    csv = f"ts,tag,value\n{(now - timedelta(days=1)).isoformat()},EQ1.T1,99\n"
    upload = call(
        "POST",
        f"{v1}/ingest/backfill",
        202,
        headers=key,
        files={"file": ("h.csv", csv.encode(), "text/csv")},
        data={"source": "gw-1", "preview": "true"},
    ).json()
    queued = call(
        "POST",
        f"{v1}/ingest/backfill/{upload['upload_id']}/load",
        202,
        headers=key,
        json={"source": "gw-1"},
    ).json()
    profile = {
        "name": "DCS export",
        "source": "gw-1",
        "settings": {"ts_column": "Time", "delimiter": ";", "timezone": "Asia/Dubai"},
        "aliases": {"EQ1_TEMP": "EQ1.T1"},
        "units": {"EQ1.T1": {"scale": 1, "offset": 0}},
    }
    created = call("POST", f"{v1}/import-profiles", 201, json=profile).json()
    call("POST", f"{v1}/import-profiles", 400, json=profile)  # the name is taken
    call("PUT", f"{v1}/import-profiles/{created['id']}", 200, json={**profile, "description": "x"})
    call("PUT", f"{v1}/import-profiles/999999", 404, json={**profile, "name": "other"})
    assert [p["name"] for p in call("GET", f"{v1}/import-profiles", 200).json()] == ["DCS export"]
    assert "psi" in call("GET", f"{v1}/import-profiles/units", 200).json()
    dcs = f"Time;tag;value\n{(now - timedelta(days=2)).strftime('%Y-%m-%dT%H:%M:%S')};EQ1_TEMP;98\n"
    profiled = call(
        "POST",
        f"{v1}/ingest/backfill",
        202,
        headers=key,
        files={"file": ("dcs.csv", dcs.encode(), "text/csv")},
        data={
            "source": "gw-1",
            "preview": "true",
            "ts_column": "Time",
            "delimiter": ";",
            "timezone": "Asia/Dubai",
            "profile_id": str(created["id"]),
        },
    ).json()
    call(
        "POST",
        f"{v1}/ingest/backfill/{profiled['upload_id']}/load",
        202,
        headers=key,
        json={"source": "gw-1", "ts_column": "Time", "delimiter": ";", "profile_id": created["id"]},
    )
    call(
        "POST",
        f"{v1}/ingest/backfill/{profiled['upload_id']}/load",
        400,
        headers=key,
        json={"source": "gw-2", "ts_column": "Time", "delimiter": ";", "profile_id": created["id"]},
    )  # the profile's tags are not registered under gw-2
    call("DELETE", f"{v1}/import-profiles/{created['id']}", 204)
    call("DELETE", f"{v1}/import-profiles/{created['id']}", 404)
    registry = JobRegistry()
    registry.register(BACKFILL_JOB, make_backfill_handler(db, tmp_path / "uploads"))
    while Worker(db, registry, name="t").run_once():
        pass
    call("GET", f"{v1}/jobs/{queued['job_id']}", 200, headers=key)
    call("GET", f"{v1}/jobs/{queued['job_id']}", 200)  # as a user
    health = call("GET", f"{v1}/ingest/health", 200).json()
    call("GET", f"{v1}/ingest/rejects", 200)
    assert call("POST", f"{v1}/ingest/broker/test", 200).json()["ok"] is False  # none set
    call("GET", f"{v1}/ops/alerts", 200)
    metrics = call("GET", "/metrics", 200)
    assert 'pmp_ingest_samples_accepted_total{source="gw-1"} 1' in metrics.text
    assert f'pmp_build_info{{version="{pmp.__version__}"' in metrics.text
    assert [x["source"] for x in health["sources"]] == ["gw-1"]
    reader = call("POST", f"{v1}/api-keys", 201, json={"name": "dcs", "scope": "results-read"})
    results_key = {"Authorization": f"ApiKey {reader.json()['key']}"}
    call("GET", f"{v1}/results/health", 403, headers=key)  # an ingest key reads no results
    call("GET", f"{v1}/results/health", 404, headers=results_key, params={"scope": "NOPE"})

    # registry
    call("GET", f"{v1}/asset-types", 200)
    call("GET", f"{v1}/units", 200)
    iso = call("GET", f"{v1}/reference/iso14224", 200).json()
    assert {"PU", "CO"} <= {c["code"] for c in iso["equipment_classes"]}
    # Types and roles come from the equipment library (G14); here a pump type stands in.
    with db.session() as s:
        for code, name, quantity, unit in (
            ("flow", "Flow", "volume_flow", "m³/h"),
            ("p_suc", "Suction pressure", "pressure_gauge", "barg"),
            ("current", "Motor current", "current", "A"),
        ):
            create_role(s, Actor.system(), code=code, name=name, quantity=quantity, unit=unit)
        upsert_asset_type(s, Actor.system(), code="pump", name="Pump", iso_class="PU")
        for code in ("flow", "p_suc", "current"):
            upsert_role(s, Actor.system(), "pump", RoleSpec(code, ""))
    pump = next(t for t in call("GET", f"{v1}/asset-types", 200).json() if t["code"] == "pump")
    assert pump["iso_class"] == "PU"
    # nothing creates, edits or deletes a type or role over the API
    for method, path in (
        ("POST", f"{v1}/asset-types"),
        ("PATCH", f"{v1}/asset-types/{pump['id']}"),
        ("DELETE", f"{v1}/asset-types/{pump['id']}"),
        ("POST", f"{v1}/roles"),
        ("PATCH", f"{v1}/roles/flow"),
        ("DELETE", f"{v1}/roles/flow"),
    ):
        gone = call.client.request(method, path, json={}, headers=call.headers)
        assert gone.status_code in (404, 405), (method, path)
    # Gateway sources (G3): registered once, a near-miss spelling is refused.
    assert "gw-1" in {x["code"] for x in call("GET", f"{v1}/gateway-sources", 200).json()}
    call("POST", f"{v1}/gateway-sources", 201, json={"code": "gw-3", "name": "Gateway 3"})
    call("POST", f"{v1}/gateway-sources", 400, json={"code": "GW_03", "name": "Again"})
    renamed = {"name": "Gateway three", "description": "spare"}
    assert call("PATCH", f"{v1}/gateway-sources/gw-3", 200, json=renamed).json()["tags"] == 0
    call("DELETE", f"{v1}/gateway-sources/gw-3", 204)
    # Retiring (G8): a plant hides what it does not use
    call("POST", f"{v1}/roles/p_suc/retire", 200)
    assert call("POST", f"{v1}/roles/p_suc/restore", 200).json()["retired"] is False
    call("POST", f"{v1}/asset-types/{pump['id']}/retire", 200)
    assert call("POST", f"{v1}/asset-types/{pump['id']}/restore", 200).json()["retired"] is False
    assert {r["code"] for r in call("GET", f"{v1}/roles", 200).json()} >= {"flow", "p_suc"}
    roles = call("GET", f"{v1}/asset-types/{pump['id']}/roles", 200).json()
    assert sorted(r["code"] for r in roles) == ["current", "flow", "p_suc"]
    mode = call(
        "PUT",
        f"{v1}/library",
        200,
        json={
            "asset_type": "pump",
            "code": "blockage",
            "name": "Blockage",
            "iso_code": "PLU",
            "symptoms": [
                {"role": "flow", "direction": "down", "weight": 1},
                {"role": "p_suc", "direction": "down", "weight": 1, "need": "extra"},
            ],
            "tasks": [
                {"description": "Check the strainer", "by": "Operator", "needs": "Running"},
                "Clean the strainer",
            ],
        },
    ).json()
    checking, cleaning = mode["tasks"]
    assert (checking["by"], checking["needs"], cleaning["by"]) == ("Operator", "Running", None)
    wrong = {**mode, "tasks": [{"description": "Check", "by": "Nobody"}]}
    call("PUT", f"{v1}/library", 400, json=wrong)
    assert [s["need"] for s in mode["symptoms"]] == ["usual", "extra"]
    unheard = [{"role": "flow", "direction": "down", "weight": 1, "need": "sometimes"}]
    call("PUT", f"{v1}/library", 400, json={**mode, "symptoms": unheard})
    # A new mode never replaces one of that name or code, and a change not one made meanwhile.
    for taken in ({"name": " BLOCKAGE", "code": "other"}, {"name": "Other"}):
        refused_mode = call("POST", f"{v1}/library", 409, json={**mode, **taken}).json()
        assert refused_mode["code"] == "exists"
        assert "Pump already has a failure mode" in refused_mode["title"]
    other = call("POST", f"{v1}/library", 201, json={**mode, "name": "Wear", "code": "wear"}).json()
    call("PUT", f"{v1}/library", 409, json={**other, "name": "Blockage"})
    changed = {**other, "description": "By the first", "seen": 1}
    assert call("PUT", f"{v1}/library", 200, json=changed).json()["version"] == 2
    late = call("PUT", f"{v1}/library", 409, json={**changed, "description": "Late"}).json()
    assert late["detail"] == (
        "Wear was changed meanwhile, to: version 2. Save again to replace it."
    )
    call("POST", f"{v1}/library/{other['id']}/retire", 200)
    gone = call("POST", f"{v1}/library", 409, json={**other, "code": "wear_2"}).json()
    assert "Wear (retired)" in gone["title"]
    call("GET", f"{v1}/library", 200, params={"asset_type": "pump"})
    template = call(
        "PUT",
        f"{v1}/model-templates",
        200,
        json={
            "asset_type": "pump",
            "name": "standard",
            "definition": {
                "sensors": [
                    {"role": "flow", "required": True},
                    {"role": "p_suc", "required": True},
                    {"role": "current", "required": True},
                ],
                "training_periods": [{"start": "-90d", "end": "-30d"}],
                "validation_period": {"start": "-30d", "end": "-10d"},
            },
        },
    ).json()
    call("PUT", f"{v1}/model-templates", 400, json={**template, "definition": {"sensors": []}})
    call("POST", f"{v1}/model-templates", 400, json=template)  # there is one of that name
    second = call("POST", f"{v1}/model-templates", 201, json={**template, "name": "second"}).json()
    begun = {**second, "seen": second["updated_at"]}
    call("PUT", f"{v1}/model-templates", 200, json=begun)
    call("PUT", f"{v1}/model-templates", 409, json=begun)
    call("DELETE", f"{v1}/model-templates/{second['id']}", 204)
    call("GET", f"{v1}/model-templates", 200, params={"asset_type": "pump"})
    call("GET", f"{v1}/model-templates/{template['id']}", 200)
    report = call(
        "POST", f"{v1}/model-templates/{template['id']}/apply", 200, json={"preview": True}
    ).json()
    assert report == []  # no pump in the registry yet
    call("GET", f"{v1}/versions/999999/template-draft", 404)
    pack = call("GET", f"{v1}/equipment-packs/pump", 200).json()
    checked = call("POST", f"{v1}/equipment-packs", 200, params={"preview": True}, json=pack)
    assert checked.json()["imported"] is False
    own = {**pack, "failure_modes": [{**pack["failure_modes"][0], "code": "blockage_site"}]}
    assert call("POST", f"{v1}/equipment-packs", 200, json=own).json()["imported"] is True
    call("POST", f"{v1}/equipment-packs", 400, json={**pack, "format": 99})
    call("GET", f"{v1}/equipment-packs/nothing", 404)

    standard = call("GET", f"{v1}/standard-content", 200).json()["items"][0]
    # Both versions, to lay beside each other.
    assert {"name", "symptoms", "tasks"} <= standard["standard"].keys()
    assert standard["plant"] is None  # this installation has other equipment
    decision = {"decision": "keep_own", "items": [standard]}
    kept = call("POST", f"{v1}/standard-content", 200, json=decision).json()["items"][0]
    assert (kept["code"], kept["state"]) == (standard["code"], "own")
    unknown = {"decision": "take_over", "items": [{**standard, "code": "nothing"}]}
    call("POST", f"{v1}/standard-content", 400, json=unknown)
    catalogue = call("GET", f"{v1}/roles.csv", 200).text
    assert catalogue.splitlines()[0] == "code,name,quantity,unit,description"
    library_file = call("GET", f"{v1}/library.json", 200, params={"asset_type": "pump"}).json()
    assert [m["code"] for m in library_file["modes"]] == ["blockage", "blockage_site"]
    checked = call(
        "POST", f"{v1}/library/import", 200, params={"preview": True}, json=library_file
    ).json()
    assert (checked["imported"], checked["items"][0]["action"]) == (False, "unchanged")
    library_file["modes"] = [{**library_file["modes"][0], "code": "blockage_unit"}]
    assert call("POST", f"{v1}/library/import", 200, json=library_file).json()["imported"] is True
    call("POST", f"{v1}/library/import", 400, json={"kind": "pmp.equipment-pack", "modes": []})
    call("DELETE", f"{v1}/model-templates/{template['id']}", 204)
    call("DELETE", f"{v1}/model-templates/{template['id']}", 404)
    call("GET", f"{v1}/library/{mode['id']}/versions", 200)
    lead = call("PUT", f"{v1}/library/{mode['id']}/lead-time", 200, json={"days": 6}).json()
    assert (lead["lead_days"], lead["version"]) == (6, mode["version"])  # no new version
    call("PUT", f"{v1}/library/{mode['id']}/lead-time", 400, json={"days": -1})
    call("POST", f"{v1}/library/{mode['id']}/retire", 200)
    site = call(
        "POST", f"{v1}/assets", 201, json={"code": "SITE-C", "name": "Site C", "level": "site"}
    ).json()
    call("POST", f"{v1}/assets", 409, json={"code": "SITE-C", "name": "x", "level": "site"})
    call("PATCH", f"{v1}/assets/{site['id']}", 200, json={"name": "Site C (new)"})
    pump_tag = {
        "source": "gw-1",
        "source_name": "P9.FLOW",
        "asset": "P-9",
        "unit": "m3/h",
        "range_lo": 0,
        "range_hi": 100,
        "interval_s": 60,
        "alarm_lo": 5,
        "role": "flow",
    }
    pump_9 = {
        "code": "P-9",
        "name": "Pump 9",
        "level": "equipment",
        "parent": "SITE-C",
        "criticality": "B",
        "asset_type": "pump",
    }
    refused = {**pump_tag, "source_name": "P9.BAD", "alarm_lo": 500}
    call("POST", f"{v1}/equipment", 400, json={"asset": pump_9, "tags": [pump_tag, refused]})
    call("GET", f"{v1}/assets/{site['id']}", 200)
    added = call("POST", f"{v1}/equipment", 201, json={"asset": pump_9, "tags": [pump_tag]}).json()
    assert [(t["role"], t["alarm_lo"]) for t in added["tags"]] == [("flow", 5)]
    call("POST", f"{v1}/equipment", 409, json={"asset": pump_9, "tags": []})
    severe = {"safety": "Low", "production": "High", "spare_installed": False}
    proposal = f"{v1}/criticality/proposal"
    assert call("GET", proposal, 200, params=severe).json() == {"criticality": "A"}
    call("GET", proposal, 400, params={"safety": "Severe"})
    pump_url = f"{v1}/assets/{added['asset']['id']}"
    call("PATCH", pump_url, 400, json={"criticality_basis": severe})  # B needs its reason
    explained = {"criticality_basis": severe, "criticality_reason": "Runs two days a month"}
    stored = call("PATCH", pump_url, 200, json=explained).json()["criticality_basis"]
    assert (stored["proposed"], stored["reason"]) == ("A", "Runs two days a month")
    assert call("PATCH", pump_url, 200, json={"description": "Duty"}).json()["criticality_basis"]
    call("PATCH", pump_url, 400, json={"criticality": "C"})  # the reason was for B
    call("GET", f"{v1}/assets/{site['id']}", 200)
    call("GET", f"{v1}/assets", 200, params={"tree": "true"})
    tag = call(
        "POST",
        f"{v1}/tags",
        201,
        json={
            "source": "gw-1",
            "source_name": "EQ1.T9",
            "asset": "EQ-1",
            "unit": "count",
            "range_lo": 0,
            "range_hi": 10,
            "interval_s": 60,
        },
    ).json()
    call("PATCH", f"{v1}/tags/{tag['id']}", 200, json={"unit": "bar"})
    patched = call("PATCH", f"{v1}/tags/{tag['id']}", 200, json={"alarm_hi": 8}).json()
    assert (patched["alarm_lo"], patched["alarm_hi"]) == (None, 8)
    limits = call("PATCH", f"{v1}/tags/{tag['id']}", 200, json={"trip_hi": 9}).json()
    assert (limits["alarm_hi"], limits["trip_hi"]) == (8, 9)
    call("PATCH", f"{v1}/tags/{tag['id']}", 400, json={"trip_hi": 7})
    call("PATCH", f"{v1}/tags/{tag['id']}", 400, json={"zone_cd": 7})  # not a vibration
    call("PATCH", f"{v1}/tags/{tag['id']}", 400, json={"alarm_lo": 9})  # not below alarm high
    listed = call("GET", f"{v1}/tags", 200, params={"asset": "EQ-1"}).json()["items"]
    used = next(t for t in listed if t["source_name"] != "EQ1.T9")
    assert (used["has_history"], patched["has_history"]) == (True, False)
    refused = call("DELETE", f"{v1}/tags/{used['id']}", 400)  # in a model, with history
    assert "cannot be removed" in refused.json()["detail"]
    wrong = call(
        "POST",
        f"{v1}/tags",
        201,
        json={
            "source": "gw-1",
            "source_name": "REGISTERED-BY-MISTAKE",
            "asset": "EQ-1",
            "unit": "bar",
            "range_lo": 0,
            "range_hi": 10,
            "interval_s": 60,
        },
    ).json()
    call("DELETE", f"{v1}/tags/{wrong['id']}", 204)
    call("DELETE", f"{v1}/tags/{wrong['id']}", 404)
    refused = call("PATCH", f"{v1}/tags/{used['id']}", 400, json={"unit": "bar"})
    assert "has history stored in" in refused.json()["detail"]
    call("GET", f"{v1}/tags", 200, params={"asset": "EQ-1"})
    heat = {}
    for name, unit in (("FLOW", "t/h"), ("IN", "degC"), ("OUT", "degC")):
        sensor = {
            "source": "gw-1",
            "source_name": f"EQ1.{name}",
            "asset": "EQ-1",
            "unit": unit,
            "range_lo": 0,
            "range_hi": 200,
            "interval_s": 60,
        }
        heat[name] = call("POST", f"{v1}/tags", 201, json=sensor).json()["id"]
    choices = call("GET", f"{v1}/calculated-values/choices", 200, params={"asset": "EQ-1"}).json()
    assert set(heat.values()) <= {t["id"] for t in choices["tags"]}
    setup: dict[str, object] = {
        "asset": "EQ-1",
        "formula": "heat_duty",
        "inputs": {
            "flow": heat["FLOW"],
            "inlet_temp": heat["IN"],
            "outlet_temp": heat["OUT"],
        },
        "constants": {"heat_capacity": 4.2, "running_above": 5},
    }
    call("POST", f"{v1}/calculated-values/preview", 200, json=setup)
    call("POST", f"{v1}/calculated-values/preview", 400, json={**setup, "formula": "none"})
    saved = {**setup, "name": "EQ1.DUTY", "range_lo": 0, "range_hi": 5000}
    value = call("POST", f"{v1}/calculated-values", 201, json=saved).json()["tag"]["id"]
    call("POST", f"{v1}/calculated-values", 400, json=saved)  # the name is taken
    call("GET", f"{v1}/calculated-values", 200, params={"asset": "EQ-1"})
    setup["constants"] = {"heat_capacity": 4.0, "running_above": 5}
    call("PUT", f"{v1}/calculated-values/{value}", 200, json=setup)
    call("PUT", f"{v1}/calculated-values/999999", 404, json=setup)
    call("DELETE", f"{v1}/calculated-values/{value}", 204)
    call("DELETE", f"{v1}/calculated-values/{value}", 404)
    with (DATA / "registry" / "registry.xlsx").open("rb") as workbook:
        call(
            "POST",
            f"{v1}/tags/import",
            200,
            params={"dry_run": "true"},
            files=[
                (
                    "files",
                    ("registry.xlsx", io.BytesIO(workbook.read()), "application/octet-stream"),
                )
            ],
        )
    site_d = b"code,name,level\nSITE-D,Site D,site\n"
    files = [("files", ("assets.csv", io.BytesIO(site_d), "text/csv"))]
    assert call("POST", f"{v1}/tags/import", 200, files=files).json()["committed"] is True
    call("GET", f"{v1}/unmapped-tags", 200)
    call("GET", f"{v1}/tags/coverage", 200)
    call(
        "GET",
        f"{v1}/tags/{tag['id']}/trend",
        200,
        params={"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"},
    )
    call("GET", f"{v1}/ingest/backfill", 200)
    archive = f"{v1}/ingest/history-connections/archive"
    listed = call("GET", f"{v1}/ingest/history-connections", 200).json()
    assert listed == [{"name": "archive", "kind": "sql", "source": "gw-1"}]
    assert call("POST", f"{archive}/test", 200).json()["ok"] is True
    call("POST", f"{v1}/ingest/history-connections/none/test", 404)
    found = call("GET", f"{archive}/tags", 200, params={"pattern": "EQ1*"}).json()
    assert found[0]["unit"] == "bar"
    period = {"start": "2026-01-01T00:00:00Z", "end": "2026-02-01T00:00:00Z"}
    call("POST", f"{archive}/import", 202, json=period)
    call("POST", f"{archive}/import", 400, json={**period, "end": period["start"]})
    call(
        "POST",
        f"{v1}/unmapped-tags/promote",
        201,
        json={
            "source": "gw-1",
            "source_name": "EQ1.NEW",
            "asset": "EQ-1",
            "unit": "count",
            "range_lo": 0,
            "range_hi": 10,
            "interval_s": 60,
        },
    )
    call("GET", f"{v1}/sensors/health", 200, params={"scope": "EQ-1"})
    until = (datetime.now(UTC) + timedelta(hours=8)).isoformat()
    excluded = call(
        "POST",
        f"{v1}/sensors/{tag['id']}/exclusions",
        201,
        json={"kind": "exclude", "reason": "calibration", "until": until},
    ).json()
    call("GET", f"{v1}/sensor-exclusions", 200)
    call("POST", f"{v1}/sensor-exclusions/{excluded['id']}/end", 200)

    # models
    (model,) = call("GET", f"{v1}/models", 200).json()
    detail = call("GET", f"{v1}/models/{model['id']}", 200).json()
    period = {"from": LIVE.isoformat(), "to": (LIVE + timedelta(hours=1)).isoformat()}
    call("GET", f"{v1}/models/{model['id']}/scores", 200, params=period)
    call("GET", f"{v1}/models/scores", 200, params={"under": "EQ-1", **period})
    call("GET", f"{v1}/assets/{added['asset']['id']}/comparison", 200, params=period)
    call("GET", f"{v1}/models/{model['id']}/outputs", 200, params=period)
    call("GET", f"{v1}/models/{model['id']}/status-periods", 200, params=period)
    call("GET", f"{v1}/models/{model['id']}/latest", 200)
    starts = call("GET", f"{v1}/models/{model['id']}/starts", 200).json()
    assert (starts["learnt"], starts["starts"]) == (0, [])  # it has no settling time
    curve = f"{v1}/models/{model['id']}/starts/curve"
    call("GET", curve, 404, params={"at": LIVE.isoformat(), "tag_id": 1})
    call("GET", curve, 400, params={"at": "yesterday", "tag_id": 1})
    call("GET", f"{v1}/models/{model['id']}/diagnostics", 200)
    sensor_ids = [s["tag_id"] for s in detail["versions"][0]["sensors"]]
    call("GET", f"{v1}/library/coverage", 200, params={"asset": "EQ-1", "tag_id": sensor_ids})
    call("GET", f"{v1}/library/coverage", 404, params={"asset": "NO-SUCH"})
    assert call("GET", f"{v1}/models/{model['id']}/versions", 200).json() == detail["versions"]
    call("GET", f"{v1}/alerts/settings", 200)
    rules = {"di": {"warning": 15, "alert": 25}, "sensors": [{"tag": "EQ1.T1"}]}
    deployed_version = detail["in_service"]["id"]
    # New limits for a model in service go through a second engineer (FR-MDL-08)
    call("PUT", f"{v1}/models/{model['id']}/alert-rules", 200, json=rules)  # no change
    higher = {"di": {"warning": 200, "alert": 300}, "sensors": []}
    call("PUT", f"{v1}/models/{model['id']}/alert-rules", 400, json=higher)
    wanted = {"rules": higher, "note": "quiet on the hold-out"}
    call("POST", f"{v1}/versions/{deployed_version}/approval-request", 200, json=wanted)
    read = {"requested_at": LIVE.isoformat()}
    call("POST", f"{v1}/versions/{deployed_version}/approval", 400, json=read)
    call("DELETE", f"{v1}/versions/{deployed_version}/approval-request", 200)
    # One false-alert estimate (PHI-001 §7.6), rule by rule, and limits suggested from it
    estimate = call("POST", f"{v1}/versions/{deployed_version}/false-alerts", 200, json=rules)
    estimate = estimate.json()
    assert [r["kind"] for r in estimate["rules"]] == ["di", "sensor"]
    assert estimate["rules"][1]["source_name"] == "EQ1.T1"
    assert estimate["allowed_per_week"] == 1.0
    suggested = call(
        "POST", f"{v1}/versions/{deployed_version}/suggested-limits", 200, json=rules
    ).json()
    assert suggested["before"] == estimate
    assert suggested["rules"]["di"]["warning"] >= 15
    stranger = {"di": {"warning": 15, "alert": 25}, "sensors": [{"tag": "NOT.A.SENSOR"}]}
    call("POST", f"{v1}/versions/{deployed_version}/false-alerts", 400, json=stranger)
    call("POST", f"{v1}/versions/999999/false-alerts", 404, json=rules)
    call("POST", f"{v1}/versions/{deployed_version}/pause", 200)
    call("POST", f"{v1}/versions/{deployed_version}/pause", 409)
    call("POST", f"{v1}/versions/{deployed_version}/resume", 200)
    call("POST", f"{v1}/versions/{deployed_version}/deploy", 409)  # already in service
    assert call("GET", f"{v1}/versions/{deployed_version}/shadow", 200).json() is None
    call("GET", f"{v1}/models/999999/comparisons", 404)
    trail = call(
        "GET",
        f"{v1}/audit",
        200,
        params={"entity": "model_version", "entity_id": str(deployed_version)},
    ).json()["items"]
    assert trail[0]["action"] == "deploy_refused"
    assert "model_version" in call("GET", f"{v1}/audit/entities", 200).json()
    assert call("GET", f"{v1}/plant/currency", 200).json() == {"currency": None}
    call("PUT", f"{v1}/plant/currency", 400, json={"currency": "A1"})
    assert call("PUT", f"{v1}/plant/currency", 200, json={"currency": "aed"}).json() == {
        "currency": "AED"
    }
    call("PUT", f"{v1}/plant/time-zone", 400, json={"time_zone": "Mars/Olympus"})
    call("PUT", f"{v1}/plant/time-zone", 200, json={"time_zone": "Europe/Berlin"})
    assert call("GET", f"{v1}/plant/time-zone", 200).json() == {"time_zone": "Europe/Berlin"}
    call("PUT", f"{v1}/plant/time-zone", 200, json={"time_zone": "Asia/Dubai"})
    period = {"start": LIVE.isoformat(), "end": (LIVE + timedelta(minutes=10)).isoformat()}
    call("POST", f"{v1}/versions/{deployed_version}/rescore", 202, json=period)
    late = {"start": LIVE.isoformat(), "end": (datetime.now(UTC) + timedelta(days=1)).isoformat()}
    call("POST", f"{v1}/versions/{deployed_version}/rescore", 400, json=late)
    results = call(
        "GET", f"{v1}/results/health", 200, headers=results_key, params={"scope": "EQ-1"}
    )
    assert [m["asset"] for m in results.json()["models"]] == ["EQ-1"]
    call("GET", f"{v1}/results/alerts", 200, headers=results_key, params={"scope": "EQ-1"})
    call("GET", f"{v1}/results/forecast", 200, headers=results_key, params={"asset": "EQ-1"})
    definition = {
        "asset": "EQ-1",
        "name": "second",
        "algorithm": "median",  # the API is under test, not the algorithm
        "sensors": [{"tag": "EQ1.T1", "required": True}, "EQ1.T2", "EQ1.T3"],
        "training_periods": [{"start": "2026-06-01T00:00Z", "end": "2026-06-04T00:00Z"}],
        "validation_period": {"start": "2026-06-04T00:00Z", "end": "2026-06-05T00:00Z"},
        "alert_rules": {"di": {"warning": 15, "alert": 25}},
    }
    call("POST", f"{v1}/models/training-data", 200, json=definition, params={"px": 20})
    second = call("POST", f"{v1}/models", 201, json=definition).json()
    call("PUT", f"{v1}/models/{second['id']}/alert-rules", 200, json=higher)
    call("POST", f"{v1}/models/{second['id']}/versions", 400)  # healthy period not confirmed
    call("POST", f"{v1}/models/{second['id']}/versions", 202, json={"confirm_healthy": True})

    # alerts
    alert_id = _raise_alert(db)
    call("GET", f"{v1}/alerts", 200)
    call("GET", f"{v1}/alerts/{alert_id}", 200)
    model_id = seed_di_ramp(db)
    forecast = call(
        "POST",
        f"{v1}/forecasts",
        201,
        json={
            "model_id": model_id,
            "threshold_kind": "custom",
            "threshold": 30,
            "alert_id": alert_id,
        },
    ).json()
    assert forecast["alert_id"] is None  # a limit of one's own is a trial
    assert forecast["urgency"] == "Immediate"  # as of now: its data is of long ago
    call("POST", f"{v1}/forecasts", 400, json={"model_id": model_id, "target": "actual"})
    call("GET", f"{v1}/forecasts", 200, params={"model_id": model_id})
    light = call("GET", f"{v1}/forecasts", 200, params={"model_id": model_id, "series": "false"})
    assert [f["series"] for f in light.json()] == [[]]
    call("GET", f"{v1}/forecasts/{forecast['id']}", 200)
    review = call(
        "POST", f"{v1}/models/{model_id}/reviews", 201, json={"reason": "Retrain after overhaul"}
    ).json()
    assert review["source"] == "user"
    assert [r["id"] for r in call("GET", f"{v1}/model-reviews", 200).json()] == [review["id"]]
    call("POST", f"{v1}/model-reviews/{review['id']}/resolve", 400, json={"resolution": " "})
    resolved = call(
        "POST",
        f"{v1}/model-reviews/{review['id']}/resolve",
        200,
        json={"resolution": "Retrained as version 2"},
    ).json()
    assert resolved["resolved_at"] is not None
    call("POST", f"{v1}/model-reviews/999999/resolve", 404, json={"resolution": "x"})
    # totals over every compared model, single faults only of the model's own equipment
    reading = {"found": 1, "median_lead_h": 30.0, "false_per_model_week": 0.2}
    values = {"algorithm": "pca", "label": "pca", "nrmse": 0.02, "equal_false": None}
    record = {
        "target_false_per_model_week": 0.5,
        "faults": [
            {"asset": "ELSEWHERE", "description": "not theirs"},
            {"asset": review["asset_code"], "description": "bearing"},
        ],
        "candidates": [
            {
                **values,
                "di_only": {**reading, "lead_h": [30.0, None]},
                "with_sensor_rules": {**reading, "lead_h": [None, 30.0]},
            }
        ],
    }
    with db.session() as s:
        save_comparison(s, [model_id, 999999], LIVE, LIVE, record)
    (compared,) = call("GET", f"{v1}/models/{model_id}/comparisons", 200).json()
    assert (compared["models"], compared["fault_count"]) == (2, 2)
    assert compared["faults"] == ["bearing"]
    assert compared["candidates"][0]["with_sensor_rules"]["lead_h"] == [30.0]
    assert compared["candidates"][0]["di_only"]["lead_h"] == [None]
    # filters and sorts by urgency, linked case and persistence (FR-ALM-03, plan 9.4); what was
    # forecast High is Immediate four days later
    for days, urgency in ((0, "High"), (4, "Immediate")):
        with db.session() as s:
            s.execute(
                text(
                    "UPDATE forecast SET alert_id = :a, target = 'corrected',"
                    " threshold_kind = 'alarm', at = now() - :d * interval '1 day'"
                ),
                {"a": alert_id, "d": days},
            )
        listed = call("GET", f"{v1}/alerts", 200).json()["items"]
        shown = {a["id"]: a for a in listed}[alert_id]
        assert (shown["forecast_id"], shown["forecast_urgency"]) == (forecast["id"], urgency)
        assert shown["forecast_lower_h"] == pytest.approx(forecast["lower_h"] - 24 * days, abs=0.1)
        assert shown["limit_at"] is not None
        ranked = {"urgency": urgency, "sort": "urgency"}
        found = call("GET", f"{v1}/alerts", 200, params=ranked).json()["items"]
        assert [a["id"] for a in found] == [alert_id]
    assert call("GET", f"{v1}/alerts", 200, params={"urgency": "High"}).json()["items"] == []
    call("GET", f"{v1}/alerts", 200, params={"sort": "persistence"})
    # a results-read key reads the active alerts (UC-18 step 3)
    active = call("GET", f"{v1}/alerts", 200, headers=results_key, params={"state": "active"})
    assert alert_id in [a["id"] for a in active.json()["items"]]
    call("GET", f"{v1}/alerts", 403, headers=key)  # an ingest key does not

    # cases (8.4)
    call("POST", f"{v1}/alerts/{alert_id}/observations", 200, json={"text": "Noise at the pump"})
    call("POST", f"{v1}/alerts/{alert_id}/ack", 200, json={"comment": "seen"})
    # all of a new case or nothing: this one names a failure mode that does not exist
    call("POST", f"{v1}/cases", 404, json={"alert_ids": [alert_id], "mode_id": 999999})
    assert call("GET", f"{v1}/cases", 200).json()["items"] == []
    body = {"alert_ids": [alert_id], "priority": "P1", "due": "2027-02-01"}
    case = call("POST", f"{v1}/cases", 201, json=body).json()
    assert (case["priority"], case["due"]) == ("P1", "2027-02-01")
    case_url = f"{v1}/cases/{case['id']}"
    call("POST", f"{v1}/cases", 409, json={"alert_ids": [alert_id]})
    call("GET", f"{v1}/cases", 200, params={"open_only": "true"})
    assert call("GET", f"{v1}/cases/totals", 200).json()["open"] == 1
    assert call("GET", f"{v1}/cases/similar", 200, params={"case_id": case["id"]}).json() == []
    call("GET", f"{v1}/cases/similar", 200, params={"asset_id": case["asset_id"]})
    call("GET", f"{v1}/cases/similar", 400)
    call("GET", f"{v1}/cases/similar", 404, params={"case_id": 999999})
    call("GET", f"{v1}/cases/similar", 404, params={"asset_id": 999999})
    (me,) = call("GET", f"{case_url}/people", 200).json()
    call("GET", f"{v1}/assets/{case['asset_id']}/people", 200)

    fleet = VALVES[:1]
    with db.session() as s:
        for m in valve_messages(fleet, datetime.now(UTC), 1, 1):
            handle_loop_message(s, m["topic"], json.dumps(m["value"]), datetime.now(UTC), site="T")
    loops = f"{v1}/assets/{case['asset_id']}/loops"
    choices = call("GET", f"{loops}/choices", 200).json()
    links = {
        name: [{k: x[k] for k in ("site", key)} for x in choices[name]]
        for name, key in (("loops", "loop_id"), ("instruments", "device_id"))
    }
    call("PUT", loops, 200, json=links)
    shown = call("GET", loops, 200).json()
    assert len(shown["loops"][0]["results"]) in (12, 13)
    assert [i["status"] for i in shown["instruments"]] == ["Good", "Good"]
    call("PUT", loops, 400, json={"loops": [{"site": "T", "loop_id": "NONE"}]})
    call("GET", f"{v1}/assets/999999/loops", 404)
    maintained = f"{v1}/assets/{case['asset_id']}/maintenance"
    work = {"kind": "realignment", "start_at": "2026-05-01T06:00:00Z", "end_at": None}
    event = call("POST", maintained, 201, json=work).json()
    assert [e["id"] for e in call("GET", maintained, 200).json()] == [event["id"]]
    one = f"{v1}/maintenance/{event['id']}"
    ended = {**work, "end_at": "2026-05-01T18:00:00Z"}
    assert call("PUT", one, 200, json=ended).json()["end_at"] is not None
    call("PUT", one, 400, json={**work, "end_at": "2026-04-30T18:00:00Z"})
    call("DELETE", one, 204)
    call("DELETE", one, 404)
    planned = f"{v1}/assets/{case['asset_id']}/outages"

    def outage(start: float, end: float) -> dict[str, str]:
        times = {"start_at": start, "end_at": end}  # in days from now
        return {
            "reason": "Overhaul",
            **{k: (now + timedelta(days=d)).isoformat() for k, d in times.items()},
        }

    coming = call("POST", planned, 201, json=outage(1, 3)).json()
    call("POST", planned, 400, json=outage(2, 4))  # one is planned for then
    call("GET", f"{v1}/outages", 200)
    call("GET", f"{v1}/outages", 200, params={"asset_id": case["asset_id"]})
    call("GET", f"{v1}/outages", 400, params={"since": "2026-01-01T00:00:00"})
    one = f"{v1}/outages/{coming['id']}"
    call("PATCH", one, 200, json={"end_at": outage(1, 5)["end_at"]})
    call("POST", f"{one}/end", 400)  # it has not begun
    call("DELETE", one, 204)
    call("DELETE", one, 404)
    begun = call("POST", planned, 201, json=outage(-0.01, 1)).json()
    call("POST", f"{v1}/outages/{begun['id']}/end", 200)
    call("PATCH", case_url, 200, json={"assignee_id": me["id"], "due": "2026-12-01"})
    call("POST", f"{case_url}/alerts", 200, json={"alert_ids": [alert_id]})
    call("POST", f"{case_url}/activities", 201, json={"type": "comment", "body": "Oil sample"})
    acting = call(
        "POST",
        f"{case_url}/activities",
        201,
        json={"type": "action", "body": "Reduce load", "by": "Operator", "hours": 1.5},
    ).json()
    assert (acting["actions"][0]["by"], acting["actions"][0]["hours"]) == ("Operator", 1.5)
    assert acting["status"] == "Action required"
    tasks = call("POST", f"{case_url}/tasks", 200, json={"mode_id": mode["id"]}).json()
    assert [a["description"] for a in tasks["actions"]] == [
        "Reduce load",
        "Check the strainer",
        "Clean the strainer",
    ]
    assert tasks["lead_days"] == 6  # the mode's, as the case had none
    shorter = call("PATCH", case_url, 200, json={"lead_days": 4, "seen": {"lead_days": 6}}).json()
    assert shorter["lead_days"] == 4
    again = call("POST", f"{case_url}/tasks", 200, json={"mode_id": mode["id"]}).json()
    assert len(again["actions"]) == 3  # copied once
    strainer = tasks["actions"][1]["id"]
    planned = call(
        "PATCH",
        f"{case_url}/actions/{strainer}",
        200,
        json={"owner_id": me["id"], "due": "2026-11-20", "hours": 2},
    ).json()
    assert planned["actions"][1]["due"] == "2026-11-20"
    call("PATCH", f"{case_url}/actions/{strainer}", 400, json={"needs": "Off"})
    first, second, _ = call("GET", f"{v1}/actions", 200, params={"mine": "true"}).json()
    assert (first["by"], first["needs"], first["hours"]) == ("Operator", "Running", 2)
    assert (first["description"], first["due_of_case"]) == ("Check the strainer", False)
    assert (second["due"], second["due_of_case"]) == ("2026-12-01", True)  # the case's date
    call("POST", f"{case_url}/actions/{strainer}/done", 200)
    call("POST", f"{case_url}/actions/{strainer}/reopen", 200)
    call("POST", f"{case_url}/actions/{strainer}/done", 200)  # the rest of the flow
    call("POST", f"{case_url}/actions/{tasks['actions'][2]['id']}/done", 200)
    assert call("GET", f"{v1}/alerts", 200, params={"has_case": "true"}).json()["items"]
    assert call("GET", f"{v1}/alerts", 200, params={"has_case": "false"}).json()["items"] == []
    call("GET", f"{v1}/alerts", 200, params={"sort": "case"})
    attached = call(
        "POST",
        f"{case_url}/attachments",
        201,
        files=[("file", ("oil.txt", io.BytesIO(b"iron 40 ppm"), "text/plain"))],
        data={"comment": "lab report"},
    ).json()
    download = call("GET", f"{case_url}/attachments/{attached['attachments'][0]['id']}", 200)
    assert download.content == b"iron 40 ppm"
    call("POST", f"{case_url}/actions/{acting['actions'][0]['id']}/done", 200)
    call("POST", f"{case_url}/transition", 409, json={"status": "Investigating"})
    call("POST", f"{case_url}/transition", 200, json={"status": "Action required"})
    call("POST", f"{case_url}/close", 409, json={"outcome": "false_alert"})  # not monitoring
    call("POST", f"{case_url}/transition", 200, json={"status": "Monitoring"})
    call("POST", f"{case_url}/close", 400, json={"outcome": "true_finding"})
    closed = call("POST", f"{case_url}/close", 200, json={"outcome": "false_alert"}).json()
    assert closed["status"] == "Closed"
    assert closed["review_requested"]
    assert call("GET", case_url, 200).json()["snapshot"] == case["snapshot"]
    effect = call("GET", f"{case_url}/effect", 200).json()
    assert effect["first_done"] <= effect["last_done"] <= effect["until"]
    assert effect["active_alerts"] == [alert_id]
    judgement = {"ids": [alert_id], "judgement": "real"}
    refused = call("POST", f"{v1}/alerts/judge", 409, json=judgement).json()
    assert case["number"] in refused["detail"]  # its outcome has judged the alert
    assert call("GET", f"{v1}/alerts/{alert_id}", 200).json()["judgement"] == "false"
    assert call("GET", f"{v1}/fleet/kpis", 200).json()["open_cases"] == 0
    since = {"start": (LIVE - timedelta(days=1)).isoformat()}  # when the test's alert was raised
    indicators = call("GET", f"{v1}/reports/indicators", 200, params=since).json()
    assert (indicators["cases_closed"], indicators["false_alerts"]) == (1, 1)
    call("GET", f"{v1}/reports/indicators", 200, params={"scope": "SITE-A"})
    call("GET", f"{v1}/reports/indicators", 404, params={"scope": "NOPE"})
    for by in ("month", "unit", "type"):
        parts = call("GET", f"{v1}/reports/breakdown", 200, params={"by": by, **since}).json()
        assert sum(p["indicators"]["false_alerts"] for p in parts) == 1
    assert call("GET", f"{v1}/reports/repeated-findings", 200).json() == []
    call("GET", f"{v1}/reports/open-risk", 200, params={"scope": "SITE-A"})
    call("GET", f"{v1}/reports/open-risk", 404, params={"scope": "NOPE"})
    quality = call("GET", f"{v1}/reports/alert-quality", 200, params=since).json()
    assert [f["asset_code"] for f in quality["frequent"]] == ["EQ-1"]
    call("GET", f"{v1}/reports/alert-quality", 404, params={"scope": "NOPE"})
    failure = {"asset": case["asset_code"], "failed_at": datetime.now(UTC).isoformat()}
    missed = call("POST", f"{v1}/cases/failures", 201, json=failure).json()
    assert missed["snapshot"]["alerts"] == []
    ahead = {**failure, "failed_at": "2999-01-01T00:00:00Z"}
    call("POST", f"{v1}/cases/failures", 400, json=ahead)
    call("GET", f"{v1}/reports/indicators", 400, params={"start": "2026-01-01T00:00:00"})

    # notifications (8.5)
    call("GET", f"{v1}/notifications/events", 200)
    sub = call(
        "POST",
        f"{v1}/notifications/subscriptions",
        201,
        json={"min_priority": "P1", "events": ["alert_raised"]},
    ).json()
    call("GET", f"{v1}/notifications/subscriptions", 200)
    changed = {"min_priority": "P2", "events": ["alert_raised", "case_assigned"]}
    call("PUT", f"{v1}/notifications/subscriptions/{sub['id']}", 200, json=changed)
    call("POST", f"{v1}/notifications/subscriptions", 400, json={"events": []})
    call("GET", f"{v1}/notifications/log", 200)
    call("POST", f"{v1}/notifications/test", 409, json={"to": "root@plant.test"})  # no relay
    call("GET", f"{v1}/notifications/preferences", 200)
    call("PUT", f"{v1}/notifications/preferences", 200, json={"quiet_start": 22, "quiet_end": 6})
    call("DELETE", f"{v1}/notifications/subscriptions/{sub['id']}", 204)
    call("POST", f"{v1}/alerts/{alert_id}/shelve", 200, json={"reason": "work", "minutes": 30})
    call("POST", f"{v1}/alerts/{alert_id}/unshelve", 200)
    call("POST", f"{v1}/alerts/ack", 200, json={"ids": [alert_id]})
    call("POST", f"{v1}/alerts/shelve", 200, json={"ids": [alert_id], "reason": "w", "minutes": 5})
    call("POST", f"{v1}/alerts/unshelve", 200, json={"ids": [alert_id]})
    call("POST", f"{v1}/alerts/ack", 200, json={"ids": [alert_id]})
    call("POST", f"{v1}/alerts/ack", 409, json={"ids": [alert_id]})  # already acknowledged
    call("GET", f"{v1}/priority-matrix", 200)
    cell = {"criticality": "C", "severity": "Warning", "priority": "P4"}
    call("PUT", f"{v1}/priority-matrix", 200, json=cell)
    call("GET", f"{v1}/fleet/kpis", 200)
    stream = call("GET", f"{v1}/events", 200, params={"timeout_s": 0.5})
    assert stream.headers["content-type"].startswith("text/event-stream")

    # data quality
    call("GET", f"{v1}/dq/rules", 200, params={"scope": "global"})
    change = {"scope": "global", "overrides": {"spike_pct": 30}, "days": 1, "confirm": True}
    call("POST", f"{v1}/dq/rules/preview", 200, json=change)
    call("PUT", f"{v1}/dq/rules", 200, json=change)

    # users and audit
    new = call(
        "POST",
        f"{v1}/users",
        201,
        json={"username": "vera", "password": PASSWORD, "roles": [{"role": "viewer"}]},
    ).json()
    call("PATCH", f"{v1}/users/{new['id']}", 200, json={"roles": [{"role": "analyst"}]})
    call("GET", f"{v1}/users", 200)
    call("GET", f"{v1}/audit", 200, params={"entity": "user"})
    call("GET", f"{v1}/audit.csv", 200)
    call("GET", f"{v1}/retention", 200)
    call("PUT", f"{v1}/retention", 200, json={"raw_months": 24, "aggregate_months": 60})
    call("PUT", f"{v1}/retention", 400, json={"raw_months": 24, "aggregate_months": 12})

    # every role the matrix refuses gets 403 for every call made above (AC-07)
    tokens = {}
    with db.session() as s:
        for role in Role:
            create_user(
                s,
                ACTOR,
                username=f"as-{role.value}",
                display_name=role.value,
                password=PASSWORD,
                assignments=[RoleAssignment(role)],
            )
    for role in Role:
        answer = call.client.post(
            f"{v1}/auth/token", json={"username": f"as-{role.value}", "password": PASSWORD}
        )
        tokens[role] = {"Authorization": f"Bearer {answer.json()['access_token']}"}
    refusals = 0
    for made in call.made:
        needed = PERMISSIONS[(made.method, made.template)]
        if not isinstance(needed, Permission) or needed is Permission.VIEW:
            continue
        for role in Role:
            if role in MATRIX[needed]:
                continue
            response = call.client.request(
                made.method, made.url, headers=tokens[role], **made.kwargs
            )
            assert response.status_code == 403, (role, made.method, made.url, response.text)
            refusals += 1
    assert refusals > 50

    _nothing_leaks_to_another_unit(call, db)

    # own password, then sign out
    change_pw = {"current_password": PASSWORD, "new_password": "another long passphrase"}
    call("POST", f"{v1}/auth/password", 204, json=change_pw)
    call("POST", f"{v1}/auth/logout", 204)

    documented = {
        (method.upper(), path)
        for path, operations in call.schema["paths"].items()
        for method in operations
    }
    assert documented - call.called == set(), "documented but never called"
    assert documented == set(PERMISSIONS), "classify every operation by its permission"
    assert call.called - documented == set()
    assert call.changed - call.audited == NOT_AUDITED, "a change leaves an audit entry"
