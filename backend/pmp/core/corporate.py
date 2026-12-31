"""Sign-in with corporate accounts: OpenID Connect, authorization code flow with PKCE
(OpenID Connect Core 1.0, RFC 7636, RFC 9700).

The identity provider checks the person, with a second factor where its policy asks for one.
PMP learns who it was from the signed ID token and decides itself what they may do: an
administrator creates the user and gives the roles (pmp.core.users).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urlparse

import jwt

from pmp.core.config import Settings
from pmp.core.jsonhttp import JsonClient, RemoteError

ALGORITHMS = ["RS256", "PS256", "ES256"]
ATTEMPT_S = 600  # how long a person may take at the identity provider
KEEP_METADATA_S = 3600
LEEWAY_S = 60
TIMEOUT_S = 10
_LOOPBACK = ("localhost", "127.0.0.1", "::1")


class CorporateSignInError(Exception):
    """The identity provider's answer cannot be accepted. The message is for the log."""


@dataclass(frozen=True)
class CorporateIdentity:
    id: str  # issuer and subject: never reused, unlike a name or an e-mail address
    username: str


@dataclass(frozen=True)
class Attempt:
    """What starts a sign-in: where to send the browser, and what it must bring back."""

    url: str
    cookie: str


class CorporateSignIn:
    def __init__(self, settings: Settings, redirect_uri: str) -> None:
        if not (settings.oidc_issuer and settings.oidc_client_id and settings.oidc_client_secret):
            raise ValueError("corporate sign-in is not configured")
        self._settings = settings
        self._issuer = settings.oidc_issuer
        self._client_id = settings.oidc_client_id
        self._client_secret = settings.oidc_client_secret.get_secret_value()
        self._cookie_key = hmac.digest(
            settings.secret_key.get_secret_value().encode(), b"corporate sign-in", "sha256"
        )
        self._redirect_uri = redirect_uri
        self._lock = threading.Lock()
        self._metadata: dict[str, Any] = {}
        self._keys: dict[str, jwt.PyJWK] = {}
        self._read_at = 0.0

    # ---------------------------------------------------------------- the two steps

    def start(self, next_path: str) -> Attempt:
        endpoint = self._endpoint("authorization_endpoint")
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        params = {
            "response_type": "code",
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "scope": self._settings.oidc_scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        if self._settings.oidc_prompt:
            params["prompt"] = self._settings.oidc_prompt
        cookie = jwt.encode(
            {
                "state": state,
                "nonce": nonce,
                "verifier": verifier,
                "next": next_path,
                "exp": int(time.time()) + ATTEMPT_S,
            },
            self._cookie_key,
            algorithm="HS256",
        )
        return Attempt(f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(params)}", cookie)

    def finish(
        self, cookie: str, *, state: str, code: str, issuer: str | None = None
    ) -> tuple[CorporateIdentity, str]:
        """Who signed in, and the page they were on their way to."""
        try:
            attempt = jwt.decode(cookie, self._cookie_key, algorithms=["HS256"])
        except jwt.InvalidTokenError as error:
            raise CorporateSignInError(f"no sign-in under way: {error}") from None
        if not hmac.compare_digest(attempt["state"].encode(), state.encode()):
            raise CorporateSignInError("the answer belongs to another sign-in (state)")
        if issuer is not None and issuer != self._issuer:  # RFC 9207
            raise CorporateSignInError(f"the answer comes from another issuer: {issuer}")
        claims = self._claims(self._redeem(code, attempt["verifier"]))
        if not hmac.compare_digest(
            str(claims.get("nonce", "")).encode(), attempt["nonce"].encode()
        ):
            raise CorporateSignInError("the ID token belongs to another sign-in (nonce)")
        if self._settings.oidc_require_mfa and "mfa" not in (claims.get("amr") or []):
            raise CorporateSignInError(f"no second factor (amr: {claims.get('amr')})")
        username = claims.get(self._settings.oidc_username_claim)
        if not isinstance(username, str) or not username.strip():
            raise CorporateSignInError(
                f"the ID token has no claim {self._settings.oidc_username_claim!r}"
            )
        return CorporateIdentity(f"{claims['iss']} {claims['sub']}", username.strip()), attempt[
            "next"
        ]

    # ---------------------------------------------------------------- the provider

    def _client(self, url: str, username: str = "", password: str | None = None) -> JsonClient:
        ca_file = self._settings.oidc_ca_file
        return JsonClient(
            "The identity provider",
            url,
            username=username,
            password=password,
            ca_file=str(ca_file) if ca_file else None,
            allow_http=urlparse(url).hostname in _LOOPBACK,
            timeout_s=TIMEOUT_S,
        )

    def _read(self) -> None:
        base = self._issuer.rstrip("/")
        metadata = self._client(f"{base}/.well-known/openid-configuration").get("")
        if metadata.get("issuer") != self._issuer:
            raise RemoteError(
                f"PMP_OIDC_ISSUER is {self._issuer}, but the provider calls itself "
                f"{metadata.get('issuer')}"
            )
        found = jwt.PyJWKSet.from_dict(self._client(metadata["jwks_uri"]).get(""))
        self._metadata = metadata
        self._keys = {key.key_id: key for key in found.keys if key.key_id}
        self._read_at = time.monotonic()

    def _endpoint(self, name: str) -> str:
        with self._lock:
            if not self._metadata or time.monotonic() - self._read_at > KEEP_METADATA_S:
                self._read()
            return str(self._metadata[name])

    def _key(self, key_id: str | None) -> jwt.PyJWK:
        with self._lock:
            if key_id not in self._keys:
                self._read()  # the provider has changed its keys
            if key_id not in self._keys:
                raise CorporateSignInError(f"the ID token is signed with an unknown key {key_id}")
            return self._keys[key_id]

    def _redeem(self, code: str, verifier: str) -> str:
        endpoint = self._endpoint("token_endpoint")
        fields = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._redirect_uri,
            "code_verifier": verifier,
        }
        methods = self._metadata.get("token_endpoint_auth_methods_supported")
        if methods is None or "client_secret_basic" in methods:
            client = self._client(endpoint, quote(self._client_id), quote(self._client_secret))
        else:
            client = self._client(endpoint)
            fields |= {"client_id": self._client_id, "client_secret": self._client_secret}
        token = client.post_form("", fields).get("id_token")
        if not isinstance(token, str):
            raise CorporateSignInError("the provider gave no ID token")
        return token

    def _claims(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                self._key(header.get("kid")),
                algorithms=ALGORITHMS,
                audience=self._client_id,
                issuer=self._issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as error:
            raise CorporateSignInError(f"the ID token is not valid: {error}") from None
        if claims.get("azp", self._client_id) != self._client_id:
            raise CorporateSignInError("the ID token was made for another application (azp)")
        return claims
