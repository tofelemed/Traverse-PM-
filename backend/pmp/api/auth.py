"""Sign-in, sessions and the signed-in user (FR-SEC-01, ARC §9.3, plan 5.1).

Browsers sign in with POST /auth/login and get a session cookie (HttpOnly, Secure,
SameSite=Lax) and a CSRF token to send in X-CSRF-Token on every change. API clients use
POST /auth/token and send `Authorization: Bearer <token>`. With corporate sign-in configured,
GET /auth/corporate leads through the identity provider to the same session cookie.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

import pmp
from pmp.api.deps import (
    SignedIn,
    client_ip,
    database_of,
    policy_of,
    session_cookie,
    settings_of,
    signed_in,
)
from pmp.api.problems import ProblemError
from pmp.core import (
    CorporateSignIn,
    CorporateSignInError,
    Grant,
    NewSession,
    NoAccountError,
    Permission,
    RemoteError,
    RoleAssignment,
    SignInError,
    UserError,
    change_own_password,
    get_user,
    grants_of,
    sign_in,
    sign_in_corporate,
    sign_out,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=1024)


class RoleOut(BaseModel):
    role: str
    scope_asset_id: int | None


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    email: str | None
    roles: list[RoleOut]
    permissions: dict[Permission, Grant] = Field(
        description="what the roles allow, somewhere in the plant: yes, or assigned (only on "
        "cases assigned to the user); a permission that is not named is not granted",
    )
    must_change_password: bool = Field(
        default=False,
        description="the password was set by an administrator: change it before anything else",
    )
    corporate: bool = Field(
        default=False, description="signs in with a corporate account and has no password here"
    )


class SessionOut(BaseModel):
    user: UserOut
    csrf_token: str
    version: str = Field(default=pmp.__version__, description="the release of PMP that answers")


class SignInOptions(BaseModel):
    corporate: str | None = Field(
        description="the name of the corporate sign-in at /auth/corporate; null: passwords only"
    )


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    idle_timeout_s: int


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


def _roles(assignments: tuple[RoleAssignment, ...]) -> list[RoleOut]:
    return [RoleOut(role=a.role.value, scope_asset_id=a.scope_asset_id) for a in assignments]


def _start(request: Request, body: Credentials) -> NewSession:
    """Sign in; failed attempts are committed (they count towards the lockout)."""
    with database_of(request).session() as session:
        try:
            return sign_in(
                session,
                body.username,
                body.password,
                datetime.now(UTC),
                ip=client_ip(request),
                policy=policy_of(request),
            )
        except SignInError as error:
            failure = error
    raise ProblemError(401, "invalid_credentials", "Sign-in failed", str(failure))


def _user_out(new: NewSession) -> UserOut:
    user = new.user
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        roles=_roles(user.assignments),
        permissions=grants_of(user.assignments),
        must_change_password=user.must_change_password,
        corporate=user.corporate,
    )


def _set_cookie(
    request: Request, response: Response, name: str, value: str, max_age: int | None = None
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=settings_of(request).session_cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/login", response_model=SessionOut, summary="Sign in (browser session cookie)")
def login(request: Request, response: Response, body: Credentials) -> SessionOut:
    new = _start(request, body)
    _set_cookie(request, response, session_cookie(request), new.token)
    return SessionOut(user=_user_out(new), csrf_token=new.csrf_token)


# ------------------------------------------------------------------ corporate accounts


def _corporate(request: Request) -> CorporateSignIn | None:
    settings = settings_of(request)
    if not settings.oidc_issuer:
        return None
    found: CorporateSignIn | None = getattr(request.app.state, "corporate", None)
    if found is None:
        callback = f"{settings.public_url.rstrip('/')}/api/v1/auth/corporate/callback"
        found = request.app.state.corporate = CorporateSignIn(settings, callback)
    return found


def _inside(path: str) -> str:
    """A page of PMP: never an address elsewhere, which would make this an open redirect."""
    inside = path.startswith("/") and not path.startswith("//") and "\\" not in path
    return path if inside and path.isprintable() else "/"


def _back_to_sign_in(problem: str, next_path: str = "/") -> RedirectResponse:
    query = urlencode({"problem": problem, "next": next_path})
    return RedirectResponse(f"/sign-in?{query}", status_code=303)


@router.get("/options", response_model=SignInOptions, summary="The ways to sign in")
def options(request: Request) -> SignInOptions:
    settings = settings_of(request)
    return SignInOptions(corporate=settings.oidc_name if settings.oidc_issuer else None)


@router.get(
    "/corporate",
    status_code=303,
    response_class=RedirectResponse,
    summary="Sign in with a corporate account (sends the browser to the identity provider)",
)
def corporate(request: Request, next: str = "/") -> RedirectResponse:
    provider = _corporate(request)
    if provider is None:
        return _back_to_sign_in("not_configured")
    try:
        attempt = provider.start(_inside(next))
    except RemoteError as error:
        logger.error("Corporate sign-in is not available: %s", error)
        return _back_to_sign_in("unavailable", _inside(next))
    response = RedirectResponse(attempt.url, status_code=303)
    _set_cookie(request, response, _attempt_cookie(request), attempt.cookie, max_age=600)
    return response


@router.get(
    "/corporate/callback",
    status_code=303,
    response_class=RedirectResponse,
    summary="Where the identity provider sends the browser back to",
)
def corporate_callback(
    request: Request,
    state: str = "",
    code: str = "",
    iss: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    response = _finish(request, state, code, iss, error)
    response.delete_cookie(
        _attempt_cookie(request),
        path="/",
        secure=settings_of(request).session_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


def _attempt_cookie(request: Request) -> str:
    return f"{session_cookie(request)}_attempt"


def _finish(
    request: Request, state: str, code: str, issuer: str | None, refusal: str | None
) -> RedirectResponse:
    provider = _corporate(request)
    if provider is None:
        return _back_to_sign_in("not_configured")
    if refusal is not None or not code:
        logger.warning("Corporate sign-in refused by the identity provider: %.200r", refusal)
        return _back_to_sign_in("refused")
    try:
        identity, next_path = provider.finish(
            request.cookies.get(_attempt_cookie(request), ""),
            state=state,
            code=code,
            issuer=issuer,
        )
    except CorporateSignInError as error:
        logger.warning("Corporate sign-in refused: %s", error)
        return _back_to_sign_in("refused")
    except RemoteError as error:
        logger.error("Corporate sign-in failed: %s", error)
        return _back_to_sign_in("unavailable")
    with database_of(request).session() as session:
        try:
            new = sign_in_corporate(session, identity, datetime.now(UTC), ip=client_ip(request))
        except NoAccountError:
            return _back_to_sign_in("no_account")
    response = RedirectResponse(_inside(next_path), status_code=303)
    _set_cookie(request, response, session_cookie(request), new.token)
    return response


@router.post("/token", response_model=TokenOut, summary="Sign in for API use (bearer token)")
def token(request: Request, body: Credentials) -> TokenOut:
    new = _start(request, body)
    idle = int(policy_of(request).idle_timeout.total_seconds())
    return TokenOut(access_token=new.token, idle_timeout_s=idle)


@router.post("/logout", status_code=204, summary="Sign out (ends this session)")
def logout(
    request: Request, response: Response, user: Annotated[SignedIn, Depends(signed_in)]
) -> Response:
    with database_of(request).session() as session:
        sign_out(session, user.token)
    response.status_code = 204
    response.delete_cookie(
        session_cookie(request),
        path="/",
        secure=settings_of(request).session_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/me", response_model=SessionOut, summary="The signed-in user and their roles")
def me(request: Request, user: Annotated[SignedIn, Depends(signed_in)]) -> SessionOut:
    with database_of(request).session() as session:
        view = get_user(session, user.session.principal.username)
    out = UserOut(
        id=view.id,
        username=view.username,
        display_name=view.display_name,
        email=view.email,
        roles=_roles(view.assignments),
        permissions=grants_of(view.assignments),
        must_change_password=view.must_change_password,
        corporate=view.corporate,
    )
    return SessionOut(user=out, csrf_token=user.session.csrf_token)


@router.post("/password", status_code=204, summary="Change your own password")
def change_password(
    request: Request, body: PasswordChange, user: Annotated[SignedIn, Depends(signed_in)]
) -> Response:
    try:
        with database_of(request).session() as session:
            change_own_password(
                session,
                user.actor,
                body.current_password,
                body.new_password,
                keep_session_id=user.session.session_id,
            )
    except UserError as error:
        raise ProblemError(400, "invalid_password", "Password not changed", str(error)) from None
    return Response(status_code=204)
