"""Helpers of the sign-in tests: an application whose clock, mail and providers are ours."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from kpitree.api.app import create_app
from kpitree.api.visitor import ACCESS
from kpitree.auth.oauth import Identity
from kpitree.auth.service import AuthService, Visit
from kpitree.auth.settings import AuthSettings
from kpitree.common.settings import Settings

API = "/api/v1"
SITE = "https://kpi.test"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def auth_settings(**changes: Any) -> AuthSettings:
    """Both providers set up, no ``.env``; one IP may ask for as many codes as it likes."""
    values: dict[str, Any] = {
        "public_url": SITE,
        "auth_secret": "s" * 40,
        "google_client_id": "google-client",
        "google_client_secret": "google-secret",
        "facebook_client_id": "facebook-client",
        "facebook_client_secret": "facebook-secret",
        "otp_ip_resend_seconds": 0,
        "otp_ip_max_per_hour": 10_000,
        **changes,
    }
    return AuthSettings(_env_file=None, **values)


@dataclass
class Outbox:
    """Takes the place of the mail service."""

    sent: list[tuple[str, str]] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    delivery: Any = "email"
    fails: Exception | None = None

    def send_code(self, to: str, code: str, minutes: int, mail: str = "otp_login") -> None:
        """Keep the code."""
        if self.fails:
            raise self.fails
        assert minutes == 10 and re.fullmatch(r"\d{6}", code)
        self.sent.append((to, code))
        self.kinds.append(mail)


@dataclass
class Providers:
    """Google and Facebook behind one transport. ``google`` and ``facebook`` are what they say of
    the person; ``token`` changes the claims of the ID token."""

    google: dict[str, Any] = field(
        default_factory=lambda: {
            "sub": "g-1",
            "email": "Ann@gmail.com",
            "email_verified": True,
            "name": "Ann",
            "picture": "https://img.test/ann.png",
        }
    )
    facebook: dict[str, Any] = field(
        default_factory=lambda: {
            "id": "f-1",
            "name": "Ann F",
            "email": "ann@gmail.com",
            "picture": {"data": {"url": "https://img.test/f.png"}},
        }
    )
    token: dict[str, Any] = field(default_factory=dict)
    key: Any = KEY
    kid: str = "k1"
    nonce: str = ""
    status: int = 200
    seen: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "invalid_grant"})
        match request.url.host, request.url.path:
            case "www.googleapis.com", "/oauth2/v3/certs":
                public = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
                return httpx.Response(200, json={"keys": [{**public, "kid": "k1", "use": "sig"}]})
            case "oauth2.googleapis.com", "/token":
                now = datetime.now(UTC)
                claims = {
                    "iss": "https://accounts.google.com",
                    "aud": "google-client",
                    "iat": now,
                    "exp": now + timedelta(hours=1),
                    "nonce": self.nonce,
                    **self.google,
                    **self.token,
                }
                claims = {k: v for k, v in claims.items() if v is not None}
                token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid})
                return httpx.Response(200, json={"id_token": token, "access_token": "x"})
            case "graph.facebook.com", "/v27.0/oauth/access_token":
                return httpx.Response(200, json={"access_token": "fb-token"})
            case "graph.facebook.com", "/v27.0/me":
                assert request.headers["authorization"] == "Bearer fb-token"
                return httpx.Response(200, json=self.facebook)
        raise AssertionError(f"nobody should ask {request.url}")


class Clock:
    """The time, which only the test moves."""

    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now

    def move(self, **delta: float) -> None:
        """Let time pass."""
        self.now += timedelta(**delta)


class Site:
    """One application; :meth:`browser` gives a client with cookies of its own."""

    def __init__(self, cfg: Settings, auth: AuthSettings | None = None) -> None:
        self.cfg = cfg
        self.clock, self.outbox, self.providers = Clock(), Outbox(), Providers()
        self.auth = AuthService(
            auth or auth_settings(),
            cfg.app_state_db,
            transport=httpx.MockTransport(self.providers),
            clock=self.clock,
            later=lambda job: job(),
        )
        self.auth.sender = self.outbox
        self.app = create_app(cfg, self.auth)
        self.db: Path = cfg.app_state_db

    def browser(self) -> TestClient:
        """A browser that shares nothing with the others."""
        return TestClient(self.app, base_url=SITE, follow_redirects=False)

    def code_for(self, client: TestClient, email: str) -> str:
        """Ask for a code and read the mail."""
        answer = client.post(f"{API}/auth/otp/request", json={"email": email})
        assert answer.status_code == 202, answer.text
        return self.outbox.sent[-1][1]

    def signed_in(self, email: str) -> TestClient:
        """A browser in which ``email`` is signed in."""
        client = self.browser()
        sign_in(client, email, self.code_for(client, email))
        return client

    def oauth(
        self, client: TestClient, provider: str, next_path: str = "/", **answer: str
    ) -> httpx.Response:
        """Go to the provider and back; ``answer`` replaces what the provider adds."""
        begun = client.get(f"{API}/auth/oauth/{provider}/start", params={"next": next_path})
        assert begun.status_code == 302, begun.text
        query = {k: v[0] for k, v in parse_qs(urlsplit(begun.headers["location"]).query).items()}
        self.providers.nonce = query["nonce"]
        params = {"state": query["state"], "code": "c-1", **answer}
        return client.get(f"{API}/auth/oauth/{provider}/callback", params=params)


def sign_in(client: TestClient, email: str, code: str) -> dict[str, Any]:
    """Verify a code; the client keeps the cookies."""
    answer = client.post(f"{API}/auth/otp/verify", json={"email": email, "code": code})
    assert answer.status_code == 200, answer.text
    user: dict[str, Any] = answer.json()["user"]
    return user


def as_user(app: FastAPI, name: str = "owner") -> TestClient:
    """A client of ``app`` in which ``name`` is signed in, without a code and its limits."""
    service: AuthService = app.state.auth
    who = Identity("google", name, f"{name}@gmail.com", True, None, None)
    user = service.store.user_of(who, datetime.now(UTC))
    client = TestClient(app)
    client.cookies.set(
        app.state.cookies.name(ACCESS), service.sign_in(user, Visit(), None, "test").access
    )
    return client


def me(client: TestClient) -> dict[str, Any] | None:
    """Who is signed in."""
    answer = client.get(f"{API}/auth/me")
    assert answer.status_code == 200
    user: dict[str, Any] | None = answer.json()["user"]
    return user
