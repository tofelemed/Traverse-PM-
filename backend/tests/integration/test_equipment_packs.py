"""Equipment packs: an equipment-library type's templates, failure modes and data-quality
rules, exported from one site and imported at another; previewed first, all or nothing.
The type and its roles are named, never created (G14)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp.api import create_app
from pmp.core import Database, Role, RoleAssignment, Settings, create_user
from pmp.dataquality import RuleScope, ScopeKind, save_rule_set
from pmp.diagnostics import mode_from_dict, save_mode
from pmp.modelling import save_template
from tests.integration.test_templates import ACTOR, TEMPLATE, pumps  # noqa: F401  (a fixture)

pytestmark = pytest.mark.integration
PASSWORD = "correct-horse-battery"
MODE = {
    "asset_type": "pump",
    "code": "brg_wear",
    "name": "Drive-end bearing wear",
    "iso_code": "BRD",
    "symptoms": [
        {"role": "de_bearing_temp", "direction": "up", "weight": 2},
        {"role": "de_vibration", "direction": "up", "weight": 1},
    ],
    "tasks": ["Check the lubrication"],
}


@pytest.fixture
def api(pumps: Database, database_url: str, tmp_path: Path) -> Iterator[dict[str, Any]]:  # noqa: F811
    with pumps.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        s.execute(text("TRUNCATE failure_mode RESTART IDENTITY CASCADE"))
        s.execute(text("DELETE FROM dq_rule"))
        for name, role in (("vera", Role.VIEWER), ("eng", Role.MODEL_ENGINEER)):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name,
                password=PASSWORD,
                assignments=[RoleAssignment(role, None)],
            )
        save_template(s, ACTOR, "pump", "standard", TEMPLATE, model_name="tpl")
        save_mode(s, ACTOR, *mode_from_dict(MODE))
        save_rule_set(
            s, ACTOR, RuleScope(ScopeKind.ROLE, "pump/de_bearing_temp"), {"spike_pct": 30}
        )
    settings = Settings(
        database_url=database_url, secret_key="t", artefact_dir=tmp_path, _env_file=None
    )
    with TestClient(create_app(settings=settings, database=pumps), base_url="https://t") as client:
        headers = {}
        for name in ("vera", "eng"):
            token = client.post(
                "/api/v1/auth/token", json={"username": name, "password": PASSWORD}
            ).json()["access_token"]
            headers[name] = {"Authorization": f"Bearer {token}"}
        yield {"client": client, "h": headers}


def call(api: dict[str, Any], method: str, path: str, user: str, **kwargs: Any) -> Any:
    return api["client"].request(method, path, headers=api["h"][user], **kwargs)


def actions(report: dict[str, Any]) -> dict[tuple[str, str], str]:
    return {(i["section"], i["item"]): i["action"] for i in report["items"]}


def _second_site(db: Database) -> None:
    """The same equipment library, none of the first site's work."""
    with db.session() as s:
        s.execute(text("DELETE FROM model_template"))
        s.execute(text("TRUNCATE failure_mode RESTART IDENTITY CASCADE"))
        s.execute(text("DELETE FROM dq_rule"))


def test_a_type_travels_as_a_pack(api: dict[str, Any], pumps: Database) -> None:  # noqa: F811
    pack = call(api, "GET", "/api/v1/equipment-packs/pump", "vera").json()
    assert pack["kind"] == "pmp.equipment-pack"
    assert [r["code"] for r in pack["roles"]] == [
        "de_bearing_temp",
        "de_vibration",
        "flow",
        "motor_current",
    ]
    assert [t["name"] for t in pack["templates"]] == ["standard"]
    assert pack["failure_modes"][0]["code"] == "brg_wear"
    assert pack["dq_rules"] == [{"role": "de_bearing_temp", "overrides": {"spike_pct": 30.0}}]

    _second_site(pumps)
    preview = call(api, "POST", "/api/v1/equipment-packs?preview=true", "eng", json=pack).json()
    assert (preview["preview"], preview["imported"]) == (True, False)
    found = actions(preview)
    # the type and its roles are the library's at both sites: named, not created
    assert {a for (section, _), a in found.items() if section in ("type", "role")} == {"unchanged"}
    assert {a for (section, _), a in found.items() if section not in ("type", "role")} == {
        "created"
    }

    imported = call(api, "POST", "/api/v1/equipment-packs", "eng", json=pack).json()
    assert imported["imported"] is True
    copy = call(api, "GET", "/api/v1/equipment-packs/pump", "eng").json()
    for section in ("roles", "templates", "failure_modes", "dq_rules"):
        assert copy[section] == pack[section]
    again = call(api, "POST", "/api/v1/equipment-packs", "eng", json=pack).json()
    assert set(actions(again).values()) == {"unchanged"}


def test_a_pack_cannot_bring_a_type_or_role_outside_the_library(api: dict[str, Any]) -> None:
    pack = call(api, "GET", "/api/v1/equipment-packs/pump", "eng").json()
    other = {**pack, "asset_type": {**pack["asset_type"], "code": "pump_b", "name": "Pump B"}}
    report = call(api, "POST", "/api/v1/equipment-packs", "eng", json=other).json()
    assert report["imported"] is False
    assert actions(report)[("type", "pump_b")] == "refused"
    assert call(api, "GET", "/api/v1/equipment-packs/pump_b", "eng").status_code == 404

    pack["roles"].append({"code": "oil_sep_dp", "name": "Oil separator dP", "unit": "bar"})
    report = call(api, "POST", "/api/v1/equipment-packs", "eng", json=pack).json()
    assert report["imported"] is False
    (refused,) = [i for i in report["items"] if i["action"] == "refused"]
    assert "not a role of pump in the equipment library" in refused["problem"]


def test_a_pack_is_all_or_nothing(api: dict[str, Any]) -> None:
    pack = call(api, "GET", "/api/v1/equipment-packs/pump", "eng").json()
    pack["templates"][0]["definition"]["sensors"].append({"role": "rod_drop"})
    pack["failure_modes"][0]["name"] = "Renamed mode"
    report = call(api, "POST", "/api/v1/equipment-packs", "eng", json=pack).json()
    assert report["imported"] is False
    found = actions(report)
    assert found[("failure_mode", "brg_wear")] == "updated"
    assert found[("template", "standard")] == "refused"
    (refused,) = [i for i in report["items"] if i["action"] == "refused"]
    assert "no role 'rod_drop'" in refused["problem"]
    unchanged = call(api, "GET", "/api/v1/equipment-packs/pump", "eng").json()
    assert unchanged["failure_modes"][0]["name"] != "Renamed mode"  # nothing was saved

    assert call(api, "POST", "/api/v1/equipment-packs", "vera", json=unchanged).status_code == 403

    wrong = call(api, "POST", "/api/v1/equipment-packs", "eng", json={**pack, "kind": "other"})
    assert wrong.status_code == 400


def test_the_preview_says_what_an_update_changes_and_whom_it_reaches(
    api: dict[str, Any],
) -> None:
    pack = call(api, "GET", "/api/v1/equipment-packs/pump", "eng").json()
    assert {"iso_class"} <= set(pack["asset_type"])
    assert all({"quantity", "unit"} <= set(r) for r in pack["roles"])
    pack["failure_modes"][0]["name"] = "Bearing wear, drive end"
    pack["dq_rules"][0]["overrides"] = {"spike_pct": 40}
    report = call(api, "POST", "/api/v1/equipment-packs?preview=true", "eng", json=pack).json()
    items = {(i["section"], i["item"]): i for i in report["items"]}
    mode = items[("failure_mode", "brg_wear")]
    assert mode["changes"] == ["name: Drive-end bearing wear → Bearing wear, drive end"]
    assert mode["reaches"].startswith("diagnosis on ")
    rule = items[("dq_rule", "de_bearing_temp")]
    assert rule["changes"] == ["spike_pct: 30 → 40"]
    assert "mapped to de_bearing_temp" in rule["reaches"]
    assert items[("template", "standard")]["reaches"] is None  # unchanged


def test_a_pack_from_another_library_release_is_refused(api: dict[str, Any]) -> None:
    pack = call(api, "GET", "/api/v1/equipment-packs/pump", "eng").json()
    pack["asset_type"]["iso_class"] = "ZZ"
    pack["roles"][0]["quantity"] = "pressure"
    report = call(api, "POST", "/api/v1/equipment-packs?preview=true", "eng", json=pack).json()
    problems = [i["problem"] for i in report["items"] if i["action"] == "refused"]
    assert len(problems) == 2
    assert all("different library releases" in p for p in problems)
