"""Machine credentials for the OT gateway and other systems (FR-SEC-02, UC-17, ARC §9.3).

A key is shown once when issued; only its SHA-256 hash is stored. Keys are random
(256 bits), so a fast hash is enough, unlike passwords, which need Argon2id. Each key
has one scope: `ingest` (write samples) or `results-read` (read results). Keys can be
revoked, and rotated by issuing a replacement while the old key still works. An ingest key
may be limited to named gateway sources, so that a key taken from one gateway cannot write for
another.

Key format: pmp_<prefix>_<secret>. The prefix is stored in clear to find the row.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Identity, Integer, String, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, Session, mapped_column

from pmp.core.access import Permission, authorize
from pmp.core.audit import Actor, audit_change
from pmp.core.db import Base


class ApiKeyScope(StrEnum):
    INGEST = "ingest"
    RESULTS_READ = "results-read"


class ApiKeyError(Exception):
    """An API key operation was refused."""


class ApiKey(Base):
    __tablename__ = "api_key"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    prefix: Mapped[str] = mapped_column(String(16), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    scope: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sources: Mapped[list[str] | None] = mapped_column(ARRAY(String(100)))  # None: all


@dataclass(frozen=True)
class IssuedKey:
    id: int
    key: str  # the full key: show it once, never store or log it
    prefix: str


@dataclass(frozen=True)
class ApiKeyView:
    id: int
    prefix: str
    name: str
    scope: ApiKeyScope
    created_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    sources: tuple[str, ...] | None = None  # gateway sources; None: all of them

    @property
    def active(self) -> bool:
        return self.revoked_at is None

    def may_send_for(self, source: str) -> bool:
        """Codes of sources are the same whatever their capitals, as in the registry."""
        name = source.strip().lower()
        return self.sources is None or name in {s.lower() for s in self.sources}


def _hash(secret_key: str) -> str:
    return hashlib.sha256(secret_key.encode()).hexdigest()


def generate_key() -> tuple[str, str]:
    """Return (full key, prefix)."""
    prefix = secrets.token_hex(6)  # 12 hex characters
    return f"pmp_{prefix}_{secrets.token_urlsafe(32)}", prefix


def parse_prefix(key: str) -> str | None:
    parts = key.split("_", 2)
    if len(parts) != 3 or parts[0] != "pmp" or len(parts[1]) != 12:
        return None
    return parts[1]


def _view(row: ApiKey) -> ApiKeyView:
    return ApiKeyView(
        id=row.id,
        prefix=row.prefix,
        name=row.name,
        scope=ApiKeyScope(row.scope),
        created_at=row.created_at,
        revoked_at=row.revoked_at,
        last_used_at=row.last_used_at,
        sources=None if row.sources is None else tuple(row.sources),
    )


def _checked_sources(scope: ApiKeyScope, sources: Sequence[str] | None) -> list[str] | None:
    if sources is None:
        return None
    if scope is not ApiKeyScope.INGEST:
        raise ApiKeyError("Only a key that sends data can be limited to gateway sources")
    if not sources:
        raise ApiKeyError("Choose at least one gateway source, or all sources")
    return sorted(set(sources))


def issue_api_key(
    session: Session,
    actor: Actor,
    *,
    name: str,
    scope: ApiKeyScope,
    sources: Sequence[str] | None = None,
) -> IssuedKey:
    """`sources`: the gateway sources an ingest key may send for, as they are registered; None:
    all of them."""
    authorize(actor, Permission.ADMINISTRATION, what="API keys")
    name = name.strip()
    if not name:
        raise ApiKeyError("A key needs a name, e.g. 'Site A gateway'")
    # Two keys of one name invite revoking the one a gateway still uses.
    same = func.lower(ApiKey.name) == name.lower()
    if session.scalar(select(ApiKey.id).where(same, ApiKey.revoked_at.is_(None)).limit(1)):
        raise ApiKeyError(f"An active key is already named {name!r}. Give this one another name")
    return _issue(session, actor, name, scope, _checked_sources(scope, sources))


def _issue(
    session: Session, actor: Actor, name: str, scope: ApiKeyScope, sources: list[str] | None
) -> IssuedKey:
    key, prefix = generate_key()
    row = ApiKey(
        prefix=prefix,
        key_hash=_hash(key),
        name=name,
        scope=scope.value,
        created_by=actor.user_id,
        sources=sources,
    )
    session.add(row)
    session.flush()
    audit_change(
        session,
        actor,
        entity="api_key",
        entity_id=row.id,
        action="issue",
        after={"name": name, "scope": scope.value, "prefix": prefix, "sources": sources},
    )
    return IssuedKey(id=row.id, key=key, prefix=prefix)


def set_key_sources(
    session: Session, actor: Actor, key_id: int, sources: Sequence[str] | None
) -> ApiKeyView:
    """Change what an ingest key may send for; None: all sources. It holds from the next
    request on."""
    authorize(actor, Permission.ADMINISTRATION, what="API keys")
    row = session.get(ApiKey, key_id, with_for_update=True)
    if row is None or row.revoked_at is not None:
        raise ApiKeyError(f"API key {key_id} does not exist or is revoked")
    new, old = _checked_sources(ApiKeyScope(row.scope), sources), row.sources
    if new != old:
        row.sources = new
        session.flush()
        audit_change(
            session,
            actor,
            entity="api_key",
            entity_id=key_id,
            action="update",
            before={"sources": old},
            after={"sources": new},
        )
    return _view(row)


def verify_api_key(session: Session, key: str) -> ApiKeyView | None:
    """The key's details if it is valid and not revoked; None otherwise."""
    prefix = parse_prefix(key)
    if prefix is None:
        return None
    row = session.scalars(select(ApiKey).where(ApiKey.prefix == prefix)).one_or_none()
    if row is None or not hmac.compare_digest(row.key_hash, _hash(key)):
        return None
    if row.revoked_at is not None:
        return None
    row.last_used_at = func.now()
    session.flush()
    session.refresh(row)
    return _view(row)


def revoke_api_key(session: Session, actor: Actor, key_id: int) -> None:
    authorize(actor, Permission.ADMINISTRATION, what="API keys")
    row = session.get(ApiKey, key_id)
    if row is None:
        raise ApiKeyError(f"API key {key_id} does not exist")
    if row.revoked_at is not None:
        return
    row.revoked_at = func.now()
    session.flush()
    audit_change(
        session,
        actor,
        entity="api_key",
        entity_id=key_id,
        action="revoke",
        before={"active": True},
        after={"active": False},
    )


def rotate_api_key(session: Session, actor: Actor, key_id: int) -> IssuedKey:
    """Issue a replacement with the same name, scope and sources. Revoke the old key once the
    system using it has switched over."""
    authorize(actor, Permission.ADMINISTRATION, what="API keys")  # before saying it exists
    row = session.get(ApiKey, key_id)
    if row is None or row.revoked_at is not None:
        raise ApiKeyError(f"API key {key_id} does not exist or is revoked")
    issued = _issue(session, actor, row.name, ApiKeyScope(row.scope), row.sources)
    audit_change(
        session,
        actor,
        entity="api_key",
        entity_id=key_id,
        action="rotate",
        after={"replacement_id": issued.id},
    )
    return issued


def list_api_keys(session: Session, actor: Actor) -> list[ApiKeyView]:
    authorize(actor, Permission.ADMINISTRATION, what="API keys")
    return [_view(r) for r in session.scalars(select(ApiKey).order_by(ApiKey.id)).all()]
