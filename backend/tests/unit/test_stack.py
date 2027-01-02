"""The settings in deploy/compose.yaml: a service receives only what is named there, so a setting
or a variable of .env.example that is missing there would be ignored without a word. And what the
proxy and `pmpctl` must not let through (`make test-install` runs them with the whole stack)."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tarfile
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


def test_the_proxy_answers_for_metrics_itself() -> None:
    """`respond` outside a `handle` comes after them all, and the last one takes every path."""
    caddyfile = (DEPLOY / "Caddyfile").read_text()
    assert re.search(r"^\thandle /metrics \{\n\t\trespond 404\n\t\}$", caddyfile, re.M)
    assert not re.search(r"^\trespond", caddyfile, re.M)


def test_no_password_is_an_argument_of_a_program() -> None:
    """Every user of the host can read the arguments of a running program."""
    for name in ("iotdb-start.sh", "compose.yaml"):
        text = (DEPLOY / name).read_text()
        assert not re.search(r"--user|-pw (?!root )|-e \"", text), name


def _package(folder: Path, version: str) -> Path:
    """A release of its version file and an image that only says which one it is."""
    files = folder / f"pmp-{version}"
    files.mkdir(parents=True)
    (files / "VERSION").write_text(f"{version}\n")
    (files / ".env.example").write_text("")
    (files / "image.tar.gz").write_text(f"image of {version}")
    package = folder / "pmp-9.0.0.tar"
    with tarfile.open(package, "w") as tar:
        tar.add(files, arcname=files.name)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    (folder / "pmp-9.0.0.tar.sha256").write_text(f"{digest}  {package.name}\n")
    return package


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_the_package_that_was_checked_is_the_one_that_is_loaded(tmp_path: Path) -> None:
    """Also when somebody replaces it while its signature is being checked."""
    openssl = shutil.which("openssl")
    here, tools = tmp_path / "pmp", tmp_path / "tools"
    here.mkdir()
    tools.mkdir()
    for name in ("pmpctl", "compose.yaml", "Caddyfile", "iotdb-start.sh"):
        shutil.copy(DEPLOY / name, here)
    (here / "VERSION").write_text("1.0.0\n")
    (here / ".env.example").write_text("")
    (here / ".env").write_text("COMPOSE_PROJECT_NAME=pmp-x\nPMP_IMAGE=pmp:1.0.0\n")
    wanted = _package(tmp_path / "share", "9.0.0")
    other = _package(tmp_path / "other", "9.9.9")
    key = tmp_path / "key.pem"
    for command in (
        ["genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key)],
        ["pkey", "-in", str(key), "-pubout", "-out", str(here / "release-key.pub")],
        ["dgst", "-sha256", "-sign", str(key), "-out", f"{wanted}.sig", str(wanted)],
    ):
        subprocess.run([str(openssl), *command], check=True, capture_output=True)
    for name, script in {
        "openssl": f'{openssl} "$@" && cp {other} {wanted}',
        "docker": f"""case "$*" in
            load*) cat "${{@: -1}}" >{tmp_path}/loaded ;;
            *upgrade-check*) exit 1 ;;
        esac""",
    }.items():
        (tools / name).write_text(f"#!/bin/bash\n{script}\n")
        (tools / name).chmod(0o755)
    done = subprocess.run(
        ["bash", str(here / "pmpctl"), "upgrade", str(wanted)],
        env={"PATH": f"{tools}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert "The signature is right" in done.stdout
    assert "release 9.0.0 cannot take over" in done.stderr
    assert (tmp_path / "loaded").read_text() == "image of 9.0.0"
    assert not list(here.glob(".upgrade.*"))
