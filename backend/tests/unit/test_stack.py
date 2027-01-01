"""The settings in deploy/compose.yaml: a service receives only what is named there, so a setting
or a variable of .env.example that is missing there would be ignored without a word."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from pmp.core.config import Settings
from pmp.ingestion import SECRET_VARIABLES

DEPLOY = Path(__file__).parents[3] / "deploy"
# Fixed by the image (Dockerfile): the stack relies on these values.
FIXED = {
    "PMP_WEB_HOST",
    "PMP_WEB_PORT",
    "PMP_ARTEFACT_DIR",
    "PMP_BACKUP_DIR",
    "PMP_FRONTEND_DIR",
}
PMP_ROLES = {"migrate", "web", "worker", "backup"}


@pytest.fixture(scope="module")
def services() -> dict[str, dict[str, object]]:
    loaded: dict[str, dict[str, object]] = yaml.safe_load((DEPLOY / "compose.yaml").read_text())[
        "services"
    ]
    return loaded


def _receive(services: dict[str, dict[str, object]], variable: str) -> set[str]:
    return {name for name, service in services.items() if variable in _environment(service)}


def _environment(service: dict[str, object]) -> dict[str, str | None]:
    environment = service.get("environment", {})
    assert isinstance(environment, dict)
    return environment


def test_every_setting_reaches_the_stack(services: dict[str, dict[str, object]]) -> None:
    settings = {f"PMP_{name.upper()}" for name in Settings.model_fields} - FIXED
    assert {name for name in settings if not _receive(services, name)} == set()


def test_every_variable_of_the_example_is_used() -> None:
    compose = (DEPLOY / "compose.yaml").read_text()
    example = (DEPLOY / ".env.example").read_text()
    named = set(re.findall(r"^(?:# )?([A-Z][A-Z0-9_]+)=", example, re.M))
    used = set(re.findall(r"[A-Z][A-Z0-9_]+", compose)) | {
        "COMPOSE_PROJECT_NAME",
        "COMPOSE_PROFILES",
    }
    assert named - used == set()


def test_no_service_has_secrets_it_does_not_use(services: dict[str, dict[str, object]]) -> None:
    holders = {name: _receive(services, name) for name in ("PMP_OWNER_DATABASE_URL",)}
    holders["the owner's password"] = {
        name
        for name, service in services.items()
        if any("POSTGRES_PASSWORD" in str(v) for v in _environment(service).values())
    }
    assert holders == {
        "PMP_OWNER_DATABASE_URL": {"migrate"},
        "the owner's password": {"db", "migrate", "backup"},
    }
    for variable in ("PMP_MQTT_PASSWORD", "PMP_KAFKA_PASSWORD", *SECRET_VARIABLES):
        assert _receive(services, variable) == {"worker"}, variable
    assert _receive(services, "PMP_SMTP_PASSWORD") == {"web", "worker"}
    assert _receive(services, "PMP_IOTDB_PASSWORD") == {"iotdb", *PMP_ROLES}
    assert not any("env_file" in service for service in services.values())


def test_every_container_is_confined(services: dict[str, dict[str, object]]) -> None:
    for name, service in services.items():
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert "mem_limit" in service, name
        assert "pids_limit" in service, name
        image = service["image"]
        assert name in PMP_ROLES or "@sha256:" in str(image), f"{name} is not pinned by digest"
    assert {name for name, service in services.items() if not service["read_only"]} == {"iotdb"}
    assert services["db"]["networks"] == services["iotdb"]["networks"] == ["data"]
