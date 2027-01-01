"""What a request may send, and to whom the API describes itself (ASVS 5.2, 2.4, 16)."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from pmp.api import create_app
from pmp.core import (
    Actor,
    ApiKeyScope,
    AuditLog,
    Database,
    Role,
    RoleAssignment,
    Settings,
    create_user,
    issue_api_key,
)
from pmp.registry import AssetLevel, AssetSpec, Criticality, TagSpec, upsert_asset, upsert_tag

pytestmark = pytest.mark.integration
ACTOR = Actor.system()
PASSWORD = "correct horse battery"
V1 = "/api/v1"
MB = 1024 * 1024


@pytest.fixture
def plant(clean_ingestion: Database) -> Database:
    with clean_ingestion.session() as s:
        s.execute(text("TRUNCATE app_user, job RESTART IDENTITY CASCADE"))
        upsert_asset(s, ACTOR, AssetSpec("SITE-A", "Site A", AssetLevel.SITE))
        for code in ("UNIT-1", "UNIT-2"):
            upsert_asset(s, ACTOR, AssetSpec(code, code, AssetLevel.UNIT, "SITE-A"))
        upsert_asset(
            s, ACTOR, AssetSpec("K-1", "K-1", AssetLevel.EQUIPMENT, "UNIT-1", Criticality.A)
        )
        upsert_tag(s, ACTOR, TagSpec("gw-1", "K1.T1", "K-1", "°C", 0, 150, 60))
        for name, role in (("eng", Role.MODEL_ENGINEER), ("vera", Role.VIEWER)):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name,
                password=PASSWORD,
                assignments=[RoleAssignment(role)],
            )
    return clean_ingestion


def _client(plant: Database, folder: Path, **settings: Any) -> TestClient:
    made = Settings(
        database_url="postgresql+psycopg://unused",
        secret_key="t",
        artefact_dir=folder,
        _env_file=None,
        **{"backfill_max_mb": 1, "upload_reserve_mb": 0, **settings},
    )
    app = create_app(settings=made, database=plant)
    return TestClient(app, base_url="https://t", raise_server_exceptions=False)


@pytest.fixture
def client(plant: Database, tmp_path: Path) -> Iterator[TestClient]:
    with _client(plant, tmp_path) as made:
        yield made


def _as(client: TestClient, user: str) -> dict[str, str]:
    answer = client.post(f"{V1}/auth/token", json={"username": user, "password": PASSWORD})
    return {"Authorization": f"Bearer {answer.json()['access_token']}"}


class Body:
    """A body that says how much of it was read."""

    def __init__(self, chunks: int) -> None:
        self.chunks, self.read = chunks, 0

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(self.chunks):
            self.read += 1
            yield b"x" * MB


UPLOADS = (f"{V1}/ingest/backfill", f"{V1}/tags/import", f"{V1}/cases/1/attachments")


@pytest.mark.parametrize("path", UPLOADS)
def test_a_file_from_someone_not_signed_in_is_refused_unread(client: TestClient, path: str) -> None:
    form = {"Content-Type": "multipart/form-data; boundary=x"}
    answer = client.post(path, content=b"x" * 1000, headers=form)
    assert (answer.status_code, answer.json()["code"]) == (401, "unauthorized")
    assert answer.headers["X-Request-ID"]
    assert answer.headers["X-Content-Type-Options"] == "nosniff"


def test_a_viewer_may_not_even_send_an_import(client: TestClient) -> None:
    for path in UPLOADS[:2]:
        answer = client.post(path, headers=_as(client, "vera"), files={"file": ("a.csv", b"x")})
        assert answer.status_code == 403, path


@pytest.mark.parametrize(
    ("path", "most"), [(UPLOADS[0], 2), (UPLOADS[1], 21), (UPLOADS[2], 21), (f"{V1}/cases", 2)]
)
def test_a_body_over_the_limit_is_stopped_declared_or_not(
    client: TestClient, path: str, most: int
) -> None:
    headers = {**_as(client, "eng"), "Content-Type": "multipart/form-data; boundary=x"}
    declared = client.post(path, content=b"x" * (most * MB + 1), headers=headers)
    assert (declared.status_code, declared.json()["code"]) == (413, "payload_too_large")
    # Without a length it is counted as it arrives.
    body = Body(most + 50)
    headers["Content-Type"] = (
        "application/json" if path.endswith("cases") else ("multipart/form-data; boundary=x")
    )
    counted = client.post(path, content=iter(body), headers=headers)
    assert counted.status_code in (400, 413)


def test_an_upload_must_leave_room_on_the_disk(plant: Database, tmp_path: Path) -> None:
    with _client(plant, tmp_path, upload_reserve_mb=10**9) as client:
        answer = client.post(
            UPLOADS[0],
            headers=_as(client, "eng"),
            files={"file": ("h.csv", b"ts,tag,value\n")},
            data={"source": "gw-1"},
        )
        assert (answer.status_code, answer.json()["code"]) == (507, "no_space")
        # Everything else goes on working.
        assert client.get(f"{V1}/assets", headers=_as(client, "eng")).status_code == 200


HISTORY = b"ts,tag,value\n2026-05-01T00:00:00Z,K1.T1,5\n"


def test_a_key_may_add_history_but_not_replace_it(client: TestClient, plant: Database) -> None:
    with plant.session() as s:
        key = issue_api_key(s, ACTOR, name="gateway", scope=ApiKeyScope.INGEST).key
    headers = {"Authorization": f"ApiKey {key}"}

    def send(**data: str) -> Any:
        return client.post(
            UPLOADS[0],
            headers=headers,
            files={"file": ("h.csv", HISTORY)},
            data={"source": "gw-1", **data},
        )

    assert send(mode="overwrite").status_code == 403
    assert send(mode="overwrite", preview="true").status_code == 403
    preview = send(preview="true").json()["upload_id"]
    answer = client.post(
        f"{UPLOADS[0]}/{preview}/load",
        headers=headers,
        json={"source": "gw-1", "mode": "overwrite"},
    )
    assert answer.status_code == 403
    job = send().json()["job_id"]
    with plant.session() as s:
        ours = (AuditLog.entity == "history_import", AuditLog.entity_id == str(job))
        # The log outlives the jobs of earlier tests, whose numbers start again.
        entry = s.scalars(select(AuditLog).where(*ours).order_by(AuditLog.id.desc())).first()
        assert entry is not None
        assert entry.actor_type == "api_key"
        assert entry.before_after["after"]["api_key"].startswith("gateway (")


def _workbook(size: int) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"0" * size)
    return out.getvalue()


@pytest.mark.parametrize(
    ("name", "data", "says"),
    [
        ("tags.csv", "source,unit\ngw-1,°C\n".encode("cp1252"), "CSV UTF-8"),
        ("tags.xlsx", b"not a workbook", "not a readable Excel workbook"),
        ("tags.xlsx", _workbook(1000), "not a readable Excel workbook"),
        ("tags.xlsx", _workbook(201 * MB), "unpacks to more than 200 MB"),
        ("..", b"x", "only .csv and .xlsx"),
        ("a\x00b.csv", b"x", "unknown sheet"),
        ("a" * 400 + ".csv", b"x", "unknown sheet"),
    ],
)
def test_a_registry_file_that_cannot_be_read_says_why(
    client: TestClient, name: str, data: bytes, says: str
) -> None:
    answer = client.post(
        f"{V1}/tags/import", headers=_as(client, "eng"), files={"files": (name, data)}
    )
    assert answer.status_code == 200, answer.text
    assert not answer.json()["committed"]
    assert says in answer.json()["problems"][0]["message"]


def test_two_files_of_one_name_are_both_read(client: TestClient) -> None:
    sheet = b"code,name,level\nSITE-B,B,Site\n"
    answer = client.post(
        f"{V1}/tags/import",
        headers=_as(client, "eng"),
        files=[("files", ("assets.csv", sheet)), ("files", ("assets.csv", sheet))],
    )
    assert "given more than once" in answer.json()["problems"][0]["message"]


def test_the_description_is_for_signed_in_users_and_the_page_is_off(
    client: TestClient, plant: Database, tmp_path: Path
) -> None:
    assert client.get(f"{V1}/openapi.json").status_code == 401
    spec = client.get(f"{V1}/openapi.json", headers=_as(client, "vera"))
    assert "/api/v1/assets" in spec.json()["paths"]
    assert client.get(f"{V1}/docs").status_code == 404
    with _client(plant, tmp_path, api_docs=True) as development:
        page = development.get(f"{V1}/docs")
        assert "swagger-ui" in page.text
        assert "https://cdn.jsdelivr.net" in page.headers["Content-Security-Policy"]
        assert development.get(f"{V1}/openapi.json").status_code == 200
    assert "jsdelivr" not in spec.headers["Content-Security-Policy"]


def test_an_unexpected_error_has_the_security_headers_too(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("pmp.api.app.database_of", broken)
    monkeypatch.setattr("pmp.api.deps.database_of", broken)
    answer = client.get(f"{V1}/assets", headers={"Authorization": "Bearer x"})
    assert (answer.status_code, answer.json()["code"]) == (500, "internal_error")
    assert answer.headers["X-Frame-Options"] == "DENY"
    assert answer.headers["Cache-Control"] == "no-store"
    assert answer.headers["X-Request-ID"]


def test_failed_sign_ins_from_one_address_are_limited(plant: Database, tmp_path: Path) -> None:
    with _client(plant, tmp_path, login_failures_per_minute=3) as client:
        for _ in range(5):
            _as(client, "vera")  # good ones do not count
        names = ["one", "two", "three", "four"]
        codes = [
            client.post(f"{V1}/auth/login", json={"username": n, "password": "x"}).status_code
            for n in names
        ]
        assert codes == [401, 401, 401, 429]
        refused = client.post(f"{V1}/auth/login", json={"username": "vera", "password": PASSWORD})
        assert refused.status_code == 429
        assert 1 <= int(refused.headers["Retry-After"]) <= 20
        assert "Try again in" in refused.json()["detail"]


def test_someone_limited_to_a_unit_manages_their_own_subscriptions(
    client: TestClient, plant: Database
) -> None:
    with plant.session() as s:
        unit = {
            a: s.execute(text("SELECT id FROM asset WHERE code = :c"), {"c": a}).scalar_one()
            for a in ("UNIT-1", "UNIT-2", "K-1")
        }
        create_user(
            s,
            ACTOR,
            username="una",
            display_name="una",
            password=PASSWORD,
            assignments=[RoleAssignment(Role.ANALYST, unit["UNIT-1"])],
        )
    una = _as(client, "una")
    url = f"{V1}/notifications/subscriptions"
    for scope in (None, unit["UNIT-1"], unit["K-1"]):
        body = {"scope_asset_id": scope, "min_priority": "P1", "events": ["alert_raised"]}
        assert client.post(url, headers=una, json=body).status_code == 201, scope
    assert len(client.get(url, headers=una).json()) == 3
    for scope in (unit["UNIT-2"], 999999):  # elsewhere answers as what does not exist
        body = {"scope_asset_id": scope, "min_priority": "P1", "events": ["alert_raised"]}
        assert client.post(url, headers=una, json=body).status_code == 404, scope
    quiet = {"quiet_start": 22, "quiet_end": 6}
    saved = client.put(f"{V1}/notifications/preferences", headers=una, json=quiet)
    assert saved.status_code == 200
    assert client.get(f"{V1}/notifications/preferences", headers=una).json()["quiet_start"] == 22
    # A list narrowed to another unit answers as one that does not exist; the site may be named.
    for path in ("tags", "assets", "alerts", "cases", "sensors/health", "models", "actions"):
        name = "root" if path == "assets" else "asset"
        codes = [
            client.get(f"{V1}/{path}", headers=una, params={name: c}).status_code
            for c in ("UNIT-1", "SITE-A", "UNIT-2", "NOPE")
        ]
        assert codes == [200, 200, 404, 404], path
