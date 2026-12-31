"""Configuration from PMP_* environment variables (ARC-001 §10.2, NFR-MAIN-02).

Values come from the environment, or for local development from `backend/.env`
(found wherever a command is run from) or a `.env` in the working directory, which wins.
A relative PMP_ARTEFACT_DIR is taken relative to the backend folder. Secrets are held
as SecretStr so they never appear in logs or reprs.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class LogFormat(StrEnum):
    JSON = "json"
    TEXT = "text"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PMP_",
        env_file=(BACKEND_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: SecretStr
    secret_key: SecretStr
    artefact_dir: Path = Path("/data/artefacts")
    scoring_grace_s: int = Field(default=3, ge=0)  # per source in `pmp ingest grace`
    late_data_days: int = Field(default=7, ge=0)
    ingest_rate_limit: float = Field(default=50.0, gt=0)  # requests per second per API key
    backfill_max_mb: int = Field(default=2048, ge=1)  # largest history file accepted
    # A second engineer approves a model version before it is deployed (pmp.alerting.approval).
    # False for a plant with a single model engineer.
    model_approval: bool = True
    retention_months: int = Field(default=24, ge=1)
    # Live data (PHI-001 §5.1): PMP subscribes to the plant's MQTT broker. mqtts://host:8883
    # for TLS; no URL means the subscriber is not configured (REST ingest still works).
    mqtt_url: str | None = None
    # batch: <prefix>/<source>/samples with the REST JSON. traverse: the production OT
    # gateway, one value per message on OT/<site>/<area>/<line>/<device>/<group>/<item>.
    mqtt_format: Literal["batch", "traverse"] = "batch"
    mqtt_topic_prefix: str = "pmp/v1"  # batch only
    mqtt_topics: str = "OT/+/+/+/+/PIDParams/+"  # traverse only; comma-separated
    mqtt_ignore_items: str = "P,I,D,GW"  # traverse only: items acknowledged, not stored
    mqtt_username: str | None = None
    mqtt_password: SecretStr | None = None
    mqtt_ca_file: Path | None = None  # the broker's CA; the system's trust store if unset
    mqtt_client_id: str = "pmp-subscriber"
    # Direct history retrieval: a TOML file of connections (docs/gateway-icd.md §4.1). None:
    # no historian, history arrives as uploaded files and from the live feed.
    history_file: Path | None = None
    # Time series are kept in Apache IoTDB (ADR-0001), reached through its REST service, e.g.
    # https://iotdb.example:18080.
    iotdb_url: str
    iotdb_username: str = "root"
    iotdb_password: SecretStr | None = None
    iotdb_database: str = "root.pmp"  # PMP's own; never a database another system writes
    iotdb_ca_file: Path | None = None
    iotdb_allow_http: bool = False  # True only on a trusted network: sends the password
    backup_dir: Path = Path("/data/backups")  # pg_dump files and artefact archives (9.1)
    backup_keep_daily: int = Field(default=14, ge=1)
    backup_keep_weekly: int = Field(default=8, ge=0)
    alert_max_shelve_days: int = Field(default=7, ge=1)  # UCS §6.6: configurable maximum
    # UCS §6.8 urgency bands: upper bounds in hours of the forecast's lower interval bound
    # Notifications (UCS §6.10, ARC §10): the SMTP relay; no host means none are sent
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "pmp@localhost"
    smtp_starttls: bool = True  # port 587 STARTTLS (ARC §9.1 C3); off for a local catcher
    notify_per_alert_minutes: int = Field(default=30, ge=1)  # one e-mail per alert per period
    plant_timezone: str = "Asia/Dubai"  # until an administrator chooses one (pmp.core.plant)
    public_url: str = "http://localhost:8000"  # the base of deep links in notifications
    forecast_immediate_h: float = Field(default=24, gt=0)
    forecast_high_h: float = Field(default=24 * 7, gt=0)
    forecast_medium_h: float = Field(default=24 * 30, gt=0)
    # sign-in (ARC §9.3): lockout after 5 failures for 15 min, 30-minute idle timeout
    login_max_failures: int = Field(default=5, ge=1)
    login_lockout_minutes: int = Field(default=15, ge=1)
    session_idle_minutes: int = Field(default=30, ge=1)
    session_max_hours: int = Field(default=12, ge=1)
    # Sign-in with corporate accounts (pmp.core.corporate): the OpenID Connect provider of the
    # customer, e.g. Microsoft Entra ID, AD FS or Keycloak. No issuer: passwords only.
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_name: str = "your corporate account"  # the button says "Sign in with ..."
    oidc_scopes: str = "openid profile email"
    oidc_username_claim: str = "preferred_username"  # matched with the user name in PMP
    oidc_require_mfa: bool = False  # refuse unless the ID token says amr = mfa (RFC 8176)
    oidc_prompt: str | None = None  # "login" on shared workstations: always ask who it is
    oidc_ca_file: Path | None = None
    session_cookie_secure: bool = True  # False only for plain-HTTP development
    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.JSON
    web_host: str = "127.0.0.1"
    web_port: int = Field(default=8000, ge=1, le=65535)
    web_workers: int = Field(default=1, ge=1, le=8)  # ARC §10.1: 2 x vCPU, at most 8
    # The built front end (frontend/dist); the web role serves it when the folder exists.
    frontend_dir: Path | None = None

    @model_validator(mode="after")
    def _corporate_sign_in_is_complete(self) -> Settings:
        if self.oidc_issuer and not (self.oidc_client_id and self.oidc_client_secret):
            raise ValueError("PMP_OIDC_ISSUER needs PMP_OIDC_CLIENT_ID and PMP_OIDC_CLIENT_SECRET")
        return self

    @field_validator("artefact_dir", "frontend_dir", "backup_dir", "history_file")
    @classmethod
    def _anchor_relative_dir(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        return value if value.is_absolute() else BACKEND_DIR / value


@lru_cache
def get_settings() -> Settings:
    """Settings for this process, read once."""
    return Settings()  # values come from the environment
