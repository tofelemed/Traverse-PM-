"""Users, sign-in and sessions (FR-SEC-01, UC-17, ARC §9.3).

- Passwords are hashed with Argon2id (argon2-cffi defaults). The rules for new ones are in
  pmp.core.passwords.
- Sign-in fails with the same message, after the same work, whether the username is unknown,
  the password is wrong or the account is locked or inactive, so usernames cannot be
  discovered. After 5 failures in a row from one address the account is locked for that
  address for 15 minutes: whoever guesses does not lock the operator out elsewhere. After
  20 in a row from any addresses it is locked everywhere for 15 minutes.
- A wrong current password when changing it is logged too; the fifth ends the session.
- A session is a random token; only its SHA-256 hash is stored. It ends after 30 minutes
  without use (idle timeout) or 12 hours in all (decision 5.1), on sign-out, and for all
  of a user's sessions when the user is deactivated or their password is reset.
- Roles are read on every request (`resolve_session`), so access changes take effect at
  once (UC-17). Users are deactivated, never deleted, so the audit trail always names a
  real account.

Every administrative change is audited. Sign-in events go to the security log, and those of
a known user to the audit trail as well; attempts with an unknown name only to the log.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    delete,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, Session, mapped_column

from pmp.core.access import Permission, Principal, Role, RoleAssignment, authorize
from pmp.core.audit import Actor, ActorType, audit_change, record_audit
from pmp.core.db import Base
from pmp.core.passwords import weakness

security_log = logging.getLogger("pmp.security")
_hasher = PasswordHasher()  # Argon2id
_DUMMY_HASH = _hasher.hash("pmp-timing-equaliser")
_USERNAME = re.compile(r"^[A-Za-z0-9._@-]{3,100}$")
EVERYWHERE = 4  # times `max_failures`: failures from all addresses that lock the account
MAX_WRONG_CURRENT = 5  # wrong current passwords in one session
TOUCH_EVERY = timedelta(seconds=60)  # how often a session's last-seen time is written


class UserError(ValueError):
    """A user administration request was refused."""


class WrongPasswordError(UserError):
    """The current password is wrong. It was counted: commit the transaction."""


class SignInError(Exception):
    """Sign-in failed. The message is deliberately the same for every cause."""

    def __init__(self) -> None:
        super().__init__("Invalid username or password")


# ------------------------------------------------------------------ tables


class AppUser(Base):
    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    username: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set by an administrator (created or reset): the user chooses their own first (ASVS 2.3.1).
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserRole(Base):
    __tablename__ = "user_role"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(30))
    scope_asset_id: Mapped[int | None] = mapped_column(Integer)


class UserSession(Base):
    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(INET)
    wrong_passwords: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class SignInFailure(Base):
    """Failed sign-ins in a row to one account from one address."""

    __tablename__ = "sign_in_failure"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    address: Mapped[str] = mapped_column(String(45), primary_key=True)  # "": not known
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ------------------------------------------------------------------ views and policy


@dataclass(frozen=True)
class SignInPolicy:
    """ARC §9.3: lockout after 5 failures for 15 minutes; 30-minute idle timeout."""

    max_failures: int = 5
    lockout: timedelta = timedelta(minutes=15)
    idle_timeout: timedelta = timedelta(minutes=30)
    max_age: timedelta = timedelta(hours=12)


@dataclass(frozen=True)
class UserView:
    id: int
    username: str
    display_name: str
    email: str | None
    active: bool
    assignments: tuple[RoleAssignment, ...]
    locked_until: datetime | None
    last_login_at: datetime | None
    must_change_password: bool = False


@dataclass(frozen=True)
class NewSession:
    token: str  # give it to the client once; only its hash is stored
    csrf_token: str
    user: UserView


@dataclass(frozen=True)
class ActiveSession:
    principal: Principal
    csrf_token: str
    session_id: int
    must_change_password: bool = False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _assignments(session: Session, user_id: int) -> tuple[RoleAssignment, ...]:
    rows = session.scalars(
        select(UserRole).where(UserRole.user_id == user_id).order_by(UserRole.id)
    ).all()
    return tuple(RoleAssignment(Role(r.role), r.scope_asset_id) for r in rows)


def _locked_until(session: Session, user: AppUser) -> datetime | None:
    """Until when the account is locked, somewhere or everywhere."""
    here = session.scalar(
        select(func.max(SignInFailure.locked_until)).where(SignInFailure.user_id == user.id)
    )
    return max((t for t in (user.locked_until, here) if t is not None), default=None)


def _view(session: Session, user: AppUser) -> UserView:
    return UserView(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        active=user.active,
        assignments=_assignments(session, user.id),
        locked_until=_locked_until(session, user),
        last_login_at=user.last_login_at,
        must_change_password=user.must_change_password,
    )


def _find(session: Session, username: str) -> AppUser | None:
    return session.scalars(
        select(AppUser).where(func.lower(AppUser.username) == username.strip().lower())
    ).one_or_none()


def _require(session: Session, username: str) -> AppUser:
    user = _find(session, username)
    if user is None:
        raise UserError(f"No user {username!r}")
    return user


def _snapshot(session: Session, user: AppUser) -> dict[str, object]:
    return {
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "active": user.active,
        "roles": [
            f"{a.role.value}@{a.scope_asset_id}" if a.scope_asset_id else a.role.value
            for a in _assignments(session, user.id)
        ],
    }


# ------------------------------------------------------------------ passwords


def check_password(username: str, password: str) -> None:
    """Refuse a new password that is too short or easy to guess (pmp.core.passwords)."""
    reason = weakness(username, password)
    if reason is not None:
        raise UserError(reason)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _verify(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# ------------------------------------------------------------------ administration (UC-17)


def _check_assignments(assignments: Sequence[RoleAssignment]) -> None:
    if not assignments:
        raise UserError("A user needs at least one role")
    if len(set(assignments)) != len(assignments):
        raise UserError("The same role and scope are given twice")


def _set_assignments(session: Session, user_id: int, assignments: Sequence[RoleAssignment]) -> None:
    session.execute(delete(UserRole).where(UserRole.user_id == user_id))
    for a in assignments:
        session.add(UserRole(user_id=user_id, role=a.role.value, scope_asset_id=a.scope_asset_id))
    session.flush()


def create_user(
    session: Session,
    actor: Actor,
    *,
    username: str,
    display_name: str,
    password: str,
    assignments: Sequence[RoleAssignment],
    email: str | None = None,
    temporary: bool = False,
) -> UserView:
    """Create a user. `temporary`: the password was chosen for them, so they must change
    it at their first sign-in."""
    authorize(actor, Permission.ADMINISTRATION, what="create users")
    username = username.strip()
    if not _USERNAME.fullmatch(username):
        raise UserError("Usernames are 3 to 100 letters, digits, '.', '_', '@' or '-'")
    if _find(session, username) is not None:
        raise UserError(f"User {username!r} already exists")
    check_password(username, password)
    _check_assignments(assignments)
    user = AppUser(
        username=username,
        display_name=display_name.strip() or username,
        email=email,
        password_hash=hash_password(password),
        active=True,
        failed_attempts=0,
        must_change_password=temporary,
    )
    session.add(user)
    session.flush()
    _set_assignments(session, user.id, assignments)
    audit_change(
        session,
        actor,
        entity="user",
        entity_id=user.id,
        action="create",
        after=_snapshot(session, user),
    )
    return _view(session, user)


def set_roles(
    session: Session, actor: Actor, username: str, assignments: Sequence[RoleAssignment]
) -> UserView:
    authorize(actor, Permission.ADMINISTRATION, what="change roles")
    user = _require(session, username)
    _check_assignments(assignments)
    before = _snapshot(session, user)
    _set_assignments(session, user.id, assignments)
    audit_change(
        session,
        actor,
        entity="user",
        entity_id=user.id,
        action="set_roles",
        before=before,
        after=_snapshot(session, user),
    )
    return _view(session, user)


def set_details(
    session: Session,
    actor: Actor,
    username: str,
    *,
    display_name: str | None = None,
    email: str | None = None,
) -> UserView:
    """Correct a user's name or e-mail address; None leaves it, a blank address removes it."""
    authorize(actor, Permission.ADMINISTRATION, what="change users")
    user = _require(session, username)
    before = _snapshot(session, user)
    if display_name is not None:
        if not display_name.strip():
            raise UserError("Enter the person's name")
        user.display_name = display_name.strip()
    if email is not None:
        user.email = email.strip() or None
    after = _snapshot(session, user)
    if after != before:
        audit_change(
            session,
            actor,
            entity="user",
            entity_id=user.id,
            action="set_details",
            before=before,
            after=after,
        )
    return _view(session, user)


def set_active(session: Session, actor: Actor, username: str, active: bool) -> UserView:
    """Deactivate (leaver) or reactivate a user. Deactivation ends their sessions."""
    authorize(actor, Permission.ADMINISTRATION, what="activate or deactivate users")
    user = _require(session, username)
    if actor.user_id == user.id and not active:
        raise UserError("You cannot deactivate your own account")
    before = _snapshot(session, user)
    user.active = active
    if not active:
        session.execute(delete(UserSession).where(UserSession.user_id == user.id))
    audit_change(
        session,
        actor,
        entity="user",
        entity_id=user.id,
        action="activate" if active else "deactivate",
        before=before,
        after=_snapshot(session, user),
    )
    return _view(session, user)


def reset_password(session: Session, actor: Actor, username: str, password: str) -> UserView:
    """Set a new, temporary password (administrator): the user must change it at their
    next sign-in. Unlocks the account and ends its sessions."""
    authorize(actor, Permission.ADMINISTRATION, what="reset passwords")
    user = _require(session, username)
    check_password(user.username, password)
    user.password_hash = hash_password(password)
    user.must_change_password = True
    user.password_changed_at = func.now()
    user.failed_attempts, user.locked_until = 0, None
    session.execute(delete(SignInFailure).where(SignInFailure.user_id == user.id))
    session.execute(delete(UserSession).where(UserSession.user_id == user.id))
    audit_change(session, actor, entity="user", entity_id=user.id, action="reset_password")
    return _view(session, user)


def change_own_password(
    session: Session, actor: Actor, current: str, new: str, keep_session_id: int | None = None
) -> None:
    """A signed-in user changes their own password; their other sessions end. The caller
    commits also when WrongPasswordError is raised, so that wrong guesses are counted."""
    if actor.user_id is None:
        raise UserError("Only a signed-in user can change their own password")
    user = session.get_one(AppUser, actor.user_id)
    if not _verify(user.password_hash, current):
        raise WrongPasswordError(_count_wrong_current(session, actor, user, keep_session_id))
    check_password(user.username, new)
    if _verify(user.password_hash, new):
        raise UserError("Choose a password different from the current one")
    user.password_hash = hash_password(new)
    user.must_change_password = False
    user.password_changed_at = func.now()
    query = delete(UserSession).where(UserSession.user_id == user.id)
    if keep_session_id is not None:
        query = query.where(UserSession.id != keep_session_id)
    session.execute(query)
    audit_change(session, actor, entity="user", entity_id=user.id, action="change_password")


def _count_wrong_current(
    session: Session, actor: Actor, user: AppUser, session_id: int | None
) -> str:
    """Someone at an unlocked screen must not be able to guess the password there."""
    _sign_in_event(session, user, actor.ip, "password_check_failed", "wrong current password")
    row = (
        session.get(UserSession, session_id, with_for_update=True, populate_existing=True)
        if session_id is not None
        else None
    )
    if row is None:
        return "The current password is wrong"
    row.wrong_passwords += 1
    if row.wrong_passwords < MAX_WRONG_CURRENT:
        return "The current password is wrong"
    session.delete(row)
    reason = f"{MAX_WRONG_CURRENT} wrong current passwords"
    _sign_in_event(session, user, actor.ip, "session_ended", reason)
    return "The current password is wrong. You are signed out after too many attempts"


def list_users(session: Session, actor: Actor) -> list[UserView]:
    authorize(actor, Permission.ADMINISTRATION, what="users")
    users = session.scalars(select(AppUser).order_by(func.lower(AppUser.username))).all()
    return [_view(session, u) for u in users]


def get_user(session: Session, username: str) -> UserView:
    return _view(session, _require(session, username))


# ------------------------------------------------------------------ sign-in and sessions


def sign_in(
    session: Session,
    username: str,
    password: str,
    now: datetime,
    *,
    ip: str | None = None,
    policy: SignInPolicy = SignInPolicy(),  # noqa: B008  (frozen, never mutated)
) -> NewSession:
    """Check the credentials and start a session, or raise SignInError.

    Runs in the caller's transaction, which must be committed even when SignInError is
    raised, so failed attempts are counted.
    """
    user = _find(session, username)
    checked = user.password_hash if user is not None else _DUMMY_HASH
    # Always the same work, also for an unknown or a locked account: the time tells nothing.
    correct = _verify(checked, password)
    if user is None:
        _log("sign_in_failed", username, ip, "unknown user")
        raise SignInError()
    # The attempts on an account are judged one at a time, so that attempts sent together
    # do not all pass before the first failure is counted.
    session.refresh(user, with_for_update=True)
    here = session.get(SignInFailure, (user.id, ip or ""), populate_existing=True)
    locks = (user.locked_until, here.locked_until if here is not None else None)
    if any(t is not None and t > now for t in locks):
        _sign_in_event(session, user, ip, "sign_in_refused", "account locked")
        raise SignInError()
    if not correct or user.password_hash != checked:
        _count_failure(session, user, here, ip, now, policy)
        raise SignInError()
    if not user.active:
        _sign_in_event(session, user, ip, "sign_in_refused", "inactive account")
        raise SignInError()
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.failed_attempts, user.locked_until, user.last_login_at = 0, None, now
    if here is not None:
        session.delete(here)
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    session.add(
        UserSession(
            token_hash=_hash_token(token),
            user_id=user.id,
            csrf_token=csrf,
            created_at=now,
            last_seen_at=now,
            ip=ip,
        )
    )
    session.flush()
    _sign_in_event(session, user, ip, "sign_in")
    return NewSession(token, csrf, _view(session, user))


def _count_failure(
    session: Session,
    user: AppUser,
    here: SignInFailure | None,
    ip: str | None,
    now: datetime,
    policy: SignInPolicy,
) -> None:
    if here is None:
        here = SignInFailure(user_id=user.id, address=ip or "", attempts=0)
        session.add(here)
    here.attempts += 1
    user.failed_attempts += 1
    until = now + policy.lockout
    if user.failed_attempts >= EVERYWHERE * policy.max_failures:
        user.failed_attempts, user.locked_until = 0, until
        where = "from every address"
    elif here.attempts >= policy.max_failures:
        here.attempts, here.locked_until = 0, until
        where = "from this address"
    else:
        _sign_in_event(session, user, ip, "sign_in_failed", "wrong password")
        return
    _sign_in_event(session, user, ip, "account_locked", f"{where} until {until:%H:%M} UTC")


def resolve_session(
    session: Session,
    token: str,
    now: datetime,
    *,
    policy: SignInPolicy = SignInPolicy(),  # noqa: B008
    touch: bool = True,
) -> ActiveSession | None:
    """The session for a token, with the user's current roles, or None if it does not
    exist, has expired (idle or too old) or its user is inactive. Using a session keeps it
    alive, unless `touch` is False (an open live stream is not user activity)."""
    row = session.scalars(
        select(UserSession).where(UserSession.token_hash == _hash_token(token))
    ).one_or_none()
    if row is None:
        return None
    user = session.get(AppUser, row.user_id)
    expired = now - row.last_seen_at > policy.idle_timeout or now - row.created_at > policy.max_age
    if user is None or not user.active or expired:
        session.delete(row)
        if user is not None and expired:
            _log("session_expired", user.username, None)
        return None
    if touch and now - row.last_seen_at >= TOUCH_EVERY:
        row.last_seen_at = now
    principal = Principal(user.id, user.username, _assignments(session, user.id))
    return ActiveSession(principal, row.csrf_token, row.id, user.must_change_password)


def sign_out(session: Session, token: str) -> None:
    row = session.scalars(
        select(UserSession).where(UserSession.token_hash == _hash_token(token))
    ).one_or_none()
    if row is not None:
        user = session.get(AppUser, row.user_id)
        session.delete(row)
        _log("sign_out", user.username if user else str(row.user_id), None)


def csrf_matches(expected: str, supplied: str | None) -> bool:
    return supplied is not None and hmac.compare_digest(expected, supplied)


def _sign_in_event(
    session: Session, user: AppUser, ip: str | None, event: str, detail: str = ""
) -> None:
    """A known user's sign-in event: in the security log and the audit trail."""
    _log(event, user.username, ip, detail)
    record_audit(
        session,
        actor_type=ActorType.USER,
        user_id=user.id,
        ip=ip,
        entity="user",
        entity_id=user.id,
        action=event,
        after={"reason": detail} if detail else None,
    )


def _log(event: str, username: str, ip: str | None, detail: str = "") -> None:
    level = logging.INFO if event in ("sign_in", "sign_out", "session_expired") else logging.WARNING
    security_log.log(
        level,
        "%s: %s%s",
        event.replace("_", " ").capitalize(),
        username,
        f" ({detail})" if detail else "",
        extra={"event": event, "username": username, "ip": ip},
    )


@dataclass(frozen=True)
class Person:
    """An active user as others see them: to assign work to (cases, plan 8.4)."""

    principal: Principal
    display_name: str
    email: str | None = None


def active_people(session: Session, user_ids: Iterable[int] | None = None) -> list[Person]:
    """Active users with their roles, by display name (no permission needed: callers
    choose whom to show)."""
    query = select(AppUser).where(AppUser.active.is_(True))
    if user_ids is not None:
        query = query.where(AppUser.id.in_(sorted(set(user_ids))))
    users = session.scalars(query.order_by(func.lower(AppUser.display_name))).all()
    return [
        Person(Principal(u.id, u.username, _assignments(session, u.id)), u.display_name, u.email)
        for u in users
    ]


def person_names(session: Session, user_ids: Iterable[int | None]) -> dict[int, str]:
    """Display names by ID, as every list shows people; those who left as well."""
    ids = sorted({i for i in user_ids if i is not None})
    if not ids:
        return {}
    rows = session.execute(
        select(AppUser.id, AppUser.username, AppUser.display_name).where(AppUser.id.in_(ids))
    ).all()
    return {row.id: row.display_name or row.username for row in rows}


def user_names(session: Session, user_ids: Iterable[int]) -> dict[int, str]:
    """Usernames by ID, to say who did what in a history (no permission needed: a name
    is shown wherever the action it took is)."""
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    rows = session.execute(select(AppUser.id, AppUser.username).where(AppUser.id.in_(ids))).all()
    return {row.id: row.username for row in rows}
