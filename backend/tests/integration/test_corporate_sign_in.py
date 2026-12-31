"""Sign-in with corporate accounts against a small identity provider made here."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import text

from pmp.api.app import create_app
from pmp.core import Actor, Database, Role, RoleAssignment, Settings, create_user

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"
V1 = "/api/v1"


class Provider:
    """Issues one code per authorization, and redeems it as RFC 6749 and RFC 7636 ask."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.key_id = "k1"
        self.claims: dict[str, Any] = {"sub": "s-1", "preferred_username": "Aisha@plant.example"}
        self.sign_with: Any = None  # another key: a forged token
        self.asked: dict[str, str] = {}
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                pass

            def _json(self, body: object, status: int = 200) -> None:
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self) -> None:
                if self.path == "/keys":
                    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(
                        provider.key.public_key(), as_dict=True
                    )
                    self._json({"keys": [{**jwk, "kid": provider.key_id, "use": "sig"}]})
                else:
                    self._json(
                        {
                            "issuer": provider.issuer,
                            "authorization_endpoint": f"{provider.issuer}/authorize",
                            "token_endpoint": f"{provider.issuer}/token",
                            "jwks_uri": f"{provider.issuer}/keys",
                        }
                    )

            def do_POST(self) -> None:
                body = dict(
                    parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode())
                )
                digest = hashlib.sha256(body["code_verifier"].encode()).digest()
                expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
                basic = base64.b64encode(b"pmp:s%2Fcret").decode()
                if (
                    self.headers["Authorization"] != f"Basic {basic}"
                    or body["code"] != "the-code"
                    or body["redirect_uri"] != provider.asked["redirect_uri"]
                    or expected != provider.asked["code_challenge"]
                ):
                    self._json({"error": "invalid_grant"}, 400)
                    return
                now = int(time.time())
                claims = {
                    "iss": provider.issuer,
                    "aud": "pmp",
                    "iat": now,
                    "exp": now + 300,
                    "nonce": provider.asked["nonce"],
                    **provider.claims,
                }
                token = jwt.encode(
                    claims,
                    provider.sign_with or provider.key,
                    algorithm="RS256",
                    headers={"kid": provider.key_id},
                )
                self._json({"id_token": token, "access_token": "x", "token_type": "Bearer"})

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.issuer = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def provider() -> Iterator[Provider]:
    made = Provider()
    yield made
    made.server.shutdown()
    made.server.server_close()


@pytest.fixture
def client(provider: Provider, settings: Settings, db: Database) -> Iterator[TestClient]:
    configured = settings.model_copy(
        update={
            "oidc_issuer": provider.issuer,
            "oidc_client_id": "pmp",
            "oidc_client_secret": type(settings.secret_key)("s/cret"),
            "oidc_name": "Plant account",
            "public_url": "https://t",
        }
    )
    with db.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        for name, password in (("root", PASSWORD), ("aisha@plant.example", None)):
            create_user(
                s,
                Actor.system(),
                username=name,
                display_name=name,
                password=password,
                assignments=[
                    RoleAssignment(Role.ADMINISTRATOR if password else Role.ANALYST, None)
                ],
            )
    with TestClient(
        create_app(settings=configured, database=db),
        base_url="https://t",
        follow_redirects=False,
    ) as made:
        yield made


def _authorize(client: TestClient, provider: Provider, next_path: str = "/cases?mine=1") -> str:
    """The first step; returns the state the provider would send back."""
    sent = client.get(f"{V1}/auth/corporate", params={"next": next_path})
    assert sent.status_code == 303
    url = urlparse(sent.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{provider.issuer}/authorize"
    provider.asked = {k: v[0] for k, v in parse_qs(url.query).items()}
    return provider.asked["state"]


def _sign_in(client: TestClient, provider: Provider, **kwargs: str) -> str:
    """Both steps; returns where the browser ends up."""
    state = _authorize(client, provider, **kwargs)
    back = client.get(f"{V1}/auth/corporate/callback", params={"code": "the-code", "state": state})
    assert back.status_code == 303
    return str(back.headers["location"])


REFUSED = "/sign-in?problem=refused&next=%2F"
NO_ACCOUNT = "/sign-in?problem=no_account&next=%2F"


def test_a_corporate_account_opens_a_session_with_the_roles_given_in_pmp(
    client: TestClient, provider: Provider, db: Database
) -> None:
    assert client.get(f"{V1}/auth/options").json() == {"corporate": "Plant account"}
    assert _sign_in(client, provider) == "/cases?mine=1"
    assert provider.asked["redirect_uri"] == f"https://t{V1}/auth/corporate/callback"
    assert provider.asked["code_challenge_method"] == "S256"
    me = client.get(f"{V1}/auth/me").json()
    assert me["user"]["username"] == "aisha@plant.example"
    assert me["user"]["corporate"] is True
    assert [r["role"] for r in me["user"]["roles"]] == ["analyst"]
    refused = client.post(
        f"{V1}/auth/password",
        json={"current_password": "!", "new_password": "another long password"},
        headers={"X-CSRF-Token": me["csrf_token"]},
    )
    assert refused.status_code == 400
    with db.session() as s:
        audited = s.execute(
            text("SELECT after FROM audit_log WHERE action = 'sign_in' ORDER BY id DESC LIMIT 1")
        ).scalar_one()
    assert audited == {"reason": "corporate account"}


def test_the_account_is_known_by_its_identifier_not_by_its_name(
    client: TestClient, provider: Provider
) -> None:
    assert _sign_in(client, provider) == "/cases?mine=1"
    provider.claims = {"sub": "s-1", "preferred_username": "married@plant.example"}
    assert _sign_in(client, provider) == "/cases?mine=1"
    provider.claims = {"sub": "s-2", "preferred_username": "aisha@plant.example"}  # name reused
    client.cookies.clear()
    assert _sign_in(client, provider) == NO_ACCOUNT


def test_no_user_no_access_and_a_password_user_is_not_taken_over(
    client: TestClient, provider: Provider
) -> None:
    for name in ("stranger@plant.example", "root"):
        provider.claims = {"sub": f"s-{name}", "preferred_username": name}
        assert _sign_in(client, provider) == NO_ACCOUNT
        assert client.get(f"{V1}/auth/me").status_code == 401


def test_a_user_with_a_corporate_account_has_no_password(client: TestClient) -> None:
    for tried in ("!", "", PASSWORD):
        answer = client.post(
            f"{V1}/auth/login", json={"username": "aisha@plant.example", "password": tried or "x"}
        )
        assert answer.status_code == 401


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-application"},
        {"iss": "https://elsewhere.example"},
        {"exp": 1},
        {"nonce": "of another sign-in"},
        {"aud": ["pmp", "other"], "azp": "other"},
        {"preferred_username": ""},
    ],
)
def test_an_id_token_that_is_not_for_this_sign_in_is_refused(
    client: TestClient, provider: Provider, claims: dict[str, Any]
) -> None:
    provider.claims |= claims
    assert _sign_in(client, provider) == REFUSED


def test_a_forged_signature_is_refused_and_a_new_key_is_fetched(
    client: TestClient, provider: Provider
) -> None:
    provider.sign_with = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert _sign_in(client, provider) == REFUSED
    provider.key, provider.key_id, provider.sign_with = provider.sign_with, "k2", None
    assert _sign_in(client, provider) == "/cases?mine=1"


def test_the_answer_must_belong_to_a_sign_in_of_this_browser(
    client: TestClient, provider: Provider
) -> None:
    callback = f"{V1}/auth/corporate/callback"
    state = _authorize(client, provider)
    params = {"code": "the-code", "state": state}
    wrong = client.get(callback, params={**params, "state": "x"})
    assert wrong.headers["location"] == REFUSED
    assert client.get(callback, params=params).headers["location"] == REFUSED  # cookie is spent
    state = _authorize(client, provider)
    denied = client.get(callback, params={"error": "access_denied", "state": state})
    assert denied.headers["location"] == REFUSED
    state = _authorize(client, provider)
    mixed = client.get(callback, params={**params, "state": state, "iss": "https://evil.example"})
    assert mixed.headers["location"] == REFUSED


def test_it_leads_only_to_pages_of_pmp(client: TestClient, provider: Provider) -> None:
    for outside in ("https://evil.example", "//evil.example", "/\\evil.example"):
        assert _sign_in(client, provider, next_path=outside) == "/"


def test_a_second_factor_can_be_required(
    provider: Provider, client: TestClient, settings: Settings
) -> None:
    client.app.state.settings.oidc_require_mfa = True  # type: ignore[attr-defined]
    assert _sign_in(client, provider) == REFUSED
    provider.claims["amr"] = ["pwd", "mfa"]
    assert _sign_in(client, provider) == "/cases?mine=1"


def test_a_provider_that_cannot_be_reached_is_said_so(
    client: TestClient, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pmp.core.jsonhttp.BACK_OFF_S", 0)
    provider.server.shutdown()
    provider.server.server_close()
    sent = client.get(f"{V1}/auth/corporate")
    assert sent.headers["location"] == "/sign-in?problem=unavailable&next=%2F"
    signed_in = client.post(f"{V1}/auth/login", json={"username": "root", "password": PASSWORD})
    assert signed_in.status_code == 200  # an administrator with a password still gets in


def test_an_administrator_moves_a_user_between_the_two_ways(
    client: TestClient, provider: Provider
) -> None:
    root = client.post(f"{V1}/auth/login", json={"username": "root", "password": PASSWORD}).json()
    headers = {"X-CSRF-Token": root["csrf_token"]}
    made = client.post(
        f"{V1}/users",
        json={"username": "omar", "password": PASSWORD, "roles": [{"role": "viewer"}]},
        headers=headers,
    ).json()
    assert made["corporate"] is False
    moved = client.patch(f"{V1}/users/{made['id']}", json={"corporate": True}, headers=headers)
    assert moved.json()["corporate"] is True
    back = client.patch(f"{V1}/users/{made['id']}", json={"password": PASSWORD}, headers=headers)
    assert back.json()["corporate"] is False
    own = client.patch(
        f"{V1}/users/{root['user']['id']}", json={"corporate": True}, headers=headers
    )
    assert own.status_code == 400  # nobody locks themselves out
