"""Google and Facebook, with the providers replaced (ADR-0028)."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from _auth import API, OTHER_KEY, SITE, Site, auth_settings, me
from kpitree.auth.oauth import Google, ProviderError, challenge
from kpitree.auth.service import safe_next, with_error
from kpitree.common.settings import Settings


@pytest.fixture
def site(api_cfg: Settings, tmp_path: Path) -> Site:
    return Site(api_cfg.model_copy(update={"app_state_db": tmp_path / "state.sqlite"}))


def landed(answer: httpx.Response) -> str:
    """The page of the application the browser ends on."""
    assert answer.status_code == 302, answer.text
    target = answer.headers["location"]
    assert target.startswith(f"{SITE}/")
    return str(target.removeprefix(SITE))


def users(site: Site) -> int:
    with closing(sqlite3.connect(site.db)) as con:
        return int(con.execute("SELECT count(*) FROM users").fetchone()[0])


def test_only_what_is_set_up_is_offered(site: Site, api_cfg: Settings, tmp_path: Path) -> None:
    answer = site.browser().get(f"{API}/auth/providers").json()
    assert [p["id"] for p in answer["providers"]] == ["google", "facebook", "email_otp"]
    assert answer["email_delivery"] == "email" and answer["resend_after_seconds"] == 60
    none = dict.fromkeys(
        ("google_client_id", "google_client_secret", "facebook_client_id", "facebook_client_secret")
    )
    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "bare.sqlite"})
    bare = Site(cfg, auth_settings(**none)).browser()
    offered = bare.get(f"{API}/auth/providers").json()["providers"]
    assert [p["id"] for p in offered] == ["email_otp"]
    for provider in ("google", "email_otp", "none"):
        refused = bare.get(f"{API}/auth/oauth/{provider}/start")
        assert (refused.status_code, refused.json()["code"]) == (404, "unknown_provider")
        page = landed(bare.get(f"{API}/auth/oauth/{provider}/callback"))
        assert page == "/?auth_error=sign_in_expired"


@pytest.mark.parametrize("provider", ["google", "facebook"])
def test_the_start_sends_state_and_challenge_but_not_the_verifier(
    site: Site, provider: str
) -> None:
    client = site.browser()
    answer = client.get(f"{API}/auth/oauth/{provider}/start")
    url = urlsplit(answer.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.scheme == "https" and url.hostname in ("accounts.google.com", "www.facebook.com")
    assert query["redirect_uri"] == f"{SITE}/api/v1/auth/oauth/{provider}/callback"
    assert query["code_challenge_method"] == "S256" and len(query["state"]) >= 43
    assert "secret" not in url.query and "verifier" not in url.query
    (cookie,) = answer.headers.get_list("set-cookie")
    flags = {f.strip().lower() for f in cookie.split(";")[1:]}
    assert {"httponly", "secure", "samesite=lax", "max-age=600"} <= flags
    assert "path=/" in flags


@pytest.mark.parametrize("provider", ["google", "facebook"])
def test_the_exchange_proves_the_challenge(site: Site, provider: str) -> None:
    client = site.browser()
    begun = client.get(f"{API}/auth/oauth/{provider}/start")
    query = parse_qs(urlsplit(begun.headers["location"]).query)
    site.providers.nonce = query["nonce"][0]
    params = {"state": query["state"][0], "code": "c-9"}
    client.get(f"{API}/auth/oauth/{provider}/callback", params=params)
    sent = site.providers.seen[0]
    body = parse_qs(sent.content.decode() or sent.url.query.decode())
    assert challenge(body["code_verifier"][0]) == query["code_challenge"][0]
    assert body["client_secret"] == [f"{provider}-secret"] and body["code"] == ["c-9"]
    assert body["redirect_uri"] == query["redirect_uri"]


def test_google_signs_in(site: Site) -> None:
    client = site.browser()
    assert landed(site.oauth(client, "google", "/quality?profile=ws_1")) == "/quality?profile=ws_1"
    user = me(client)
    assert user is not None
    assert user["email"] == "ann@gmail.com" and user["display_name"] == "Ann"
    assert user["avatar_url"] == "https://img.test/ann.png"
    again = site.browser()
    site.oauth(again, "google")
    assert me(again) == user and users(site) == 1


def test_google_leads_to_the_account_of_the_same_confirmed_address(site: Site) -> None:
    first = me(site.signed_in("ann@gmail.com"))
    client = site.browser()
    site.oauth(client, "google")
    assert (me(client) or {})["id"] == (first or {})["id"]


@pytest.mark.parametrize(
    "claims",
    [
        {"email_verified": False},
        {"email_verified": "true"},
        {"email": "ann@example.com"},  # confirmed once, but not a mailbox of Google
    ],
)
def test_an_address_google_does_not_vouch_for_leads_to_no_account(
    site: Site, claims: dict[str, Any]
) -> None:
    site.providers.google |= claims
    first = me(site.signed_in(site.providers.google["email"].lower()))
    client = site.browser()
    site.oauth(client, "google")
    user = me(client)
    assert user is not None and first is not None
    assert user["id"] != first["id"] and user["email_verified"] is False


def test_facebook_signs_in_and_never_takes_over_an_account(site: Site) -> None:
    first = me(site.signed_in("ann@gmail.com"))
    client = site.browser()
    assert landed(site.oauth(client, "facebook")) == "/"
    user = me(client)
    assert user is not None and first is not None
    assert user["id"] != first["id"]
    assert user["email"] == "ann@gmail.com" and user["email_verified"] is False
    assert user["display_name"] == "Ann F" and user["avatar_url"] == "https://img.test/f.png"
    # And the other way round: the owner of the mailbox does not get the Facebook account.
    site.clock.move(minutes=2)
    assert me(site.signed_in("ann@gmail.com")) == first


def test_facebook_without_an_address_works(site: Site) -> None:
    site.providers.facebook = {"id": "f-2", "name": "Bo"}
    client = site.browser()
    site.oauth(client, "facebook")
    user = me(client)
    assert user is not None and user["email"] is None and user["display_name"] == "Bo"


@pytest.mark.parametrize("provider", ["google", "facebook"])
def test_the_answer_of_another_sign_in_is_refused(site: Site, provider: str) -> None:
    client = site.browser()
    for wrong in ("", "x", "é"):
        page = landed(site.oauth(client, provider, "/tree?a=1", state=wrong))
        assert page == "/tree?a=1&auth_error=sign_in_expired"
    assert me(client) is None and site.providers.seen == []


def test_a_callback_needs_the_cookie_of_the_same_browser_and_provider(site: Site) -> None:
    client = site.browser()
    begun = client.get(f"{API}/auth/oauth/google/start")
    state = parse_qs(urlsplit(begun.headers["location"]).query)["state"][0]
    cookie = client.cookies["__Host-kpitree_oauth"]
    params = {"state": state, "code": "c"}
    for provider, value in (("google", None), ("facebook", cookie)):
        other = site.browser()
        if value:
            other.cookies.set("__Host-kpitree_oauth", value)
        page = landed(other.get(f"{API}/auth/oauth/{provider}/callback", params=params))
        assert page == "/?auth_error=sign_in_expired"
    site.clock.move(minutes=11)
    page = landed(client.get(f"{API}/auth/oauth/google/callback", params=params))
    assert page == "/?auth_error=sign_in_expired"
    assert site.providers.seen == []


def test_the_cookie_works_once(site: Site) -> None:
    client = site.browser()
    answer = site.oauth(client, "google")
    dropped = [
        c for c in answer.headers.get_list("set-cookie") if c.startswith("__Host-kpitree_oauth=")
    ]
    assert len(dropped) == 1 and "max-age=0" in dropped[0].lower()
    assert "__Host-kpitree_oauth" not in client.cookies


def test_a_person_may_change_their_mind(site: Site) -> None:
    client = site.browser()
    answer = site.oauth(client, "google", "/quality", code="", error="access_denied")
    assert landed(answer) == "/quality?auth_error=access_denied"
    answer = site.oauth(client, "google", "/quality", code="", error="<script>")
    assert landed(answer) == "/quality?auth_error=provider_error"


def _past() -> dict[str, Any]:
    now = datetime.now(UTC)
    return {"iat": now - timedelta(hours=2), "exp": now - timedelta(hours=1)}


@pytest.mark.parametrize(
    "bad",
    [
        {"token": {"aud": "another-client"}},
        {"token": {"iss": "https://evil.test"}},
        {"token": {"nonce": "another"}},
        {"token": {"nonce": None}},
        {"token": _past()},
        {"token": {"sub": None}},
        {"key": OTHER_KEY},
        {"kid": "unknown"},
        {"status": 400},
        {"status": 500},
    ],
    ids=["aud", "iss", "nonce", "no-nonce", "old", "no-sub", "key", "kid", "400", "500"],
)
def test_an_id_token_that_is_not_right_signs_nobody_in(site: Site, bad: dict[str, Any]) -> None:
    for name, value in bad.items():
        setattr(site.providers, name, value)
    if "nonce" in bad.get("token", {}):
        site.providers.token = bad["token"]
    client = site.browser()
    assert landed(site.oauth(client, "google")) == "/?auth_error=provider_error"
    assert me(client) is None and not site.db.exists()


def test_a_provider_that_does_not_answer(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(self: object, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no answer", request=request)

    monkeypatch.setattr(type(site.providers), "__call__", down)
    for provider in ("google", "facebook"):
        assert landed(site.oauth(site.browser(), provider)) == "/?auth_error=provider_error"


def test_no_secret_reaches_the_log(site: Site, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        site.oauth(site.browser(), "facebook")
        site.providers.status = 400
        site.oauth(site.browser(), "facebook")
    assert "facebook-secret" not in caplog.text and "fb-token" not in caplog.text


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.test",
        "//evil.test",
        "/\\evil.test",
        "\\/evil.test",
        "/a\n",
        "evil",
        "",
        "/api/v1/auth/logout",
        "/" + "a" * 3000,
    ],
    ids=range(9),
)
def test_the_return_path_stays_in_the_application(site: Site, path: str) -> None:
    assert safe_next(path) == "/"
    assert landed(site.oauth(site.browser(), "google", path)) == "/"


def test_the_error_joins_the_query() -> None:
    assert with_error("/a?b=1&auth_error=old&c=", "x") == "/a?b=1&c=&auth_error=x"


def test_the_keys_of_google_are_kept_while_it_does_not_answer(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    monkeypatch.setattr("kpitree.auth.oauth.time.monotonic", lambda: now[0])
    google = site.auth.providers["google"]
    assert isinstance(google, Google)
    assert google._key("k1")
    site.providers.status = 503
    now[0] += 7200
    assert google._key("k1")
    asked = len(site.providers.seen)
    assert google._key("k1") and len(site.providers.seen) == asked  # not at every sign-in
    now[0] += 86400
    with pytest.raises(ProviderError):
        google._key("k1")
    site.providers.status = 200
    now[0] += 61
    assert google._key("k1")
