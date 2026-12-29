"""One-time codes by e-mail, sessions and cookies (ADR-0028)."""

from __future__ import annotations

import logging
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from _auth import API, SITE, Site, auth_settings, me, sign_in
from kpitree.api.visitor import client_ip
from kpitree.auth.email import (
    ConsoleEmailSender,
    EmailNotSentError,
    ResendEmailSender,
    SMTPEmailSender,
    make_sender,
)
from kpitree.auth.settings import AuthSettings
from kpitree.common.settings import Settings

ANN = "ann@example.com"
ACCESS, REFRESH = "__Host-kpitree_access", "__Host-kpitree_refresh"


@pytest.fixture
def site(api_cfg: Settings, tmp_path: Path) -> Site:
    return Site(api_cfg.model_copy(update={"app_state_db": tmp_path / "state.sqlite"}))


def ask(client: TestClient, email: str = ANN) -> httpx.Response:
    return client.post(f"{API}/auth/otp/request", json={"email": email})


def verify(client: TestClient, code: str, email: str = ANN) -> httpx.Response:
    return client.post(f"{API}/auth/otp/verify", json={"email": email, "code": code})


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 10**6:06d}"


def table(site: Site, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(site.db)) as con:
        return con.execute(sql).fetchall()


# ---- the code --------------------------------------------------------------------------------


def test_a_code_signs_in_and_makes_the_account_once(site: Site) -> None:
    client = site.browser()
    assert me(client) is None
    answer = ask(client, " Ann@Example.com ")
    assert answer.status_code == 202
    assert answer.json() == {"email": ANN, "expires_in_seconds": 600, "resend_after_seconds": 60}
    ((to, code),) = site.outbox.sent
    assert to == ANN and code not in answer.text
    user = sign_in(client, "ANN@example.com", code)
    assert user["email"] == ANN and user["email_verified"] is True
    assert me(client) == user
    assert me(site.browser()) is None
    site.clock.move(minutes=2)
    assert me(site.signed_in(ANN)) == user
    assert table(site, "SELECT count(*) FROM users") == [(1,)]


def test_the_state_file_holds_hashes_only(site: Site) -> None:
    client = site.browser()
    code = site.code_for(client, ANN)
    sign_in(client, ANN, code)
    kept = table(site, "SELECT * FROM email_otp_codes") + table(site, "SELECT * FROM sessions")
    text = "\n".join(str(row) for row in kept)
    assert not re.search(rf"\b{code}\b", text)
    for name in ("email_otp_codes", "sessions"):
        ((ip,),) = table(site, f"SELECT ip_hash FROM {name}")
        assert re.fullmatch("[0-9a-f]{64}", ip)
    for name in (ACCESS, REFRESH):
        assert client.cookies[name] not in text


def test_a_wrong_code_counts_and_the_fifth_ends_it(site: Site) -> None:
    client = site.browser()
    code = site.code_for(client, ANN)
    for left in (4, 3, 2, 1):
        answer = verify(client, wrong(code))
        assert (answer.status_code, answer.json()["code"]) == (422, "invalid_code")
        assert answer.json()["details"] == {"attempts_left": left}
    assert verify(client, wrong(code)).json()["code"] == "code_expired"
    assert verify(client, code).json()["code"] == "code_expired"
    assert me(client) is None and "set-cookie" not in verify(client, code).headers


def test_parallel_guesses_get_no_extra_attempts(site: Site) -> None:
    client = site.browser()
    code = site.code_for(client, ANN)

    def guess(_: int) -> httpx.Response:
        tab = site.browser()
        tab.cookies.update(client.cookies)
        return verify(tab, wrong(code))

    with ThreadPoolExecutor(12) as pool:
        answers = list(pool.map(guess, range(24)))
    assert [a.json()["code"] for a in answers].count("invalid_code") == 4
    assert table(site, "SELECT attempts FROM email_otp_codes") == [(5,)]


def test_a_code_belongs_to_the_browser_that_asked(site: Site) -> None:
    """Somebody else can neither use up its attempts nor replace it, and learns nothing."""
    client, other = site.browser(), site.browser()
    code = site.code_for(client, ANN)
    for _ in range(6):
        assert verify(other, wrong(code)).json()["code"] == "code_expired"
    assert verify(other, code).json()["code"] == "code_expired"
    site.clock.move(seconds=60)
    theirs = site.code_for(other, ANN)
    for _ in range(5):
        verify(other, wrong(theirs))
    assert table(site, "SELECT attempts FROM email_otp_codes ORDER BY created_at") == [(0,), (5,)]
    sign_in(client, ANN, code)


def test_a_code_expires_and_works_once(site: Site) -> None:
    client = site.browser()
    code = site.code_for(client, ANN)
    site.clock.move(minutes=10)
    assert verify(client, code).json()["code"] == "code_expired"
    code = site.code_for(client, ANN)
    site.clock.move(minutes=9, seconds=59)
    sign_in(client, ANN, code)
    assert verify(site.browser(), code).json()["code"] == "code_expired"


def test_a_new_code_replaces_the_old_one_and_belongs_to_one_address(site: Site) -> None:
    client = site.browser()
    old = site.code_for(client, ANN)
    site.clock.move(seconds=60)
    new = site.code_for(client, ANN)
    if old != new:
        assert verify(client, old).json()["code"] == "invalid_code"
    assert verify(client, new, "bob@example.com").json()["code"] == "code_expired"
    sign_in(client, ANN, new)


@pytest.mark.parametrize("code", ["", "12345", "1234567", "12345a", "\uff11" * 6, "123456\n"])
def test_only_six_digits_are_a_code(site: Site, code: str) -> None:
    client = site.browser()
    site.code_for(client, ANN)
    assert verify(client, code).json()["code"] == "validation_error"
    assert table(site, "SELECT attempts FROM email_otp_codes") == [(0,)]


@pytest.mark.parametrize(
    "email",
    ["ann", "ann@", "@example.com", "a@b@example.com", "ann@example.com\nBcc: b@c.de", "a b@c.de"],
)
def test_what_is_no_address_gets_no_code(site: Site, email: str) -> None:
    assert ask(site.browser(), email).json()["code"] == "invalid_email"
    assert site.outbox.sent == [] and not site.db.exists()


# ---- limits ----------------------------------------------------------------------------------


def test_one_code_a_minute_and_five_an_hour_for_an_address(site: Site) -> None:
    client = site.browser()
    for n in range(5):
        assert ask(client).status_code == 202
        site.clock.move(seconds=20)
        early = ask(site.browser())  # another browser makes no difference
        assert (early.status_code, early.json()["code"]) == (429, "otp_rate_limited")
        if n < 4:
            assert early.headers["retry-after"] == "40"
            assert early.json()["details"] == {"retry_after_seconds": 40}
        site.clock.move(seconds=40)
    late = ask(client)
    assert late.status_code == 429 and late.headers["retry-after"] == str(3600 - 300)
    assert ask(client, "bob@example.com").status_code == 202
    site.clock.move(seconds=3300)
    assert ask(client).status_code == 202
    assert len(site.outbox.sent) == 7


def test_the_limits_count_the_network_address_too(api_cfg: Settings, tmp_path: Path) -> None:
    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    site = Site(cfg, auth_settings(otp_ip_resend_seconds=60, otp_ip_max_per_hour=5))
    client = site.browser()
    assert ask(client, "a0@example.com").status_code == 202
    assert ask(client, "a1@example.com").status_code == 429
    for n in range(1, 5):
        site.clock.move(seconds=60)
        assert ask(client, f"a{n}@example.com").status_code == 202
    site.clock.move(seconds=60)
    assert ask(client, "a5@example.com").status_code == 429


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", True),  # one connection has the whole /64
        ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
        ("192.0.2.1", "::ffff:192.0.2.1", True),
        ("192.0.2.1", "192.0.2.2", False),
        ("fe80::1%eth0", "fe80::1", True),
    ],
)
def test_an_ipv6_connection_counts_as_one_address(first: str, second: str, same: bool) -> None:
    def seen(host: str) -> str:
        return client_ip(Request({"type": "http", "client": (host, 1)}))

    assert (seen(first) == seen(second)) is same


def test_parallel_requests_send_one_code(site: Site) -> None:
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: ask(site.browser()).status_code, range(8)))
    assert sorted(answers) == [202] + [429] * 7
    assert len(site.outbox.sent) == 1


def test_a_mail_that_does_not_leave_is_said(site: Site) -> None:
    site.outbox.fails = EmailNotSentError("smtp.secret.example refused")
    answer = ask(site.browser())
    assert (answer.status_code, answer.json()["code"]) == (502, "email_not_sent")
    assert "secret" not in answer.text


# ---- sessions --------------------------------------------------------------------------------


def _set_cookies(answer: httpx.Response) -> dict[str, str]:
    return {c.split("=", 1)[0]: c for c in answer.headers.get_list("set-cookie")}


def test_the_cookies_are_closed_to_scripts_and_other_sites(site: Site) -> None:
    client = site.browser()
    answer = verify(client, site.code_for(client, ANN))
    cookies = _set_cookies(answer)
    dropped = cookies.pop("__Host-kpitree_otp").lower()
    assert "max-age=0" in dropped and "path=/;" in dropped
    assert set(cookies) == {ACCESS, REFRESH}
    for text in cookies.values():
        flags = {f.strip().lower() for f in text.split(";")[1:]}
        assert {"httponly", "secure", "samesite=lax", "path=/"} <= flags
    for value in client.cookies.values():
        assert value not in answer.text
    assert client.get(f"{API}/workspaces").headers["cache-control"] == "private, no-store"


def test_signing_out_ends_the_session_on_the_server(site: Site) -> None:
    client = site.signed_in(ANN)
    stolen = dict(client.cookies)
    answer = client.post(f"{API}/auth/logout")
    assert answer.status_code == 204
    assert all("max-age=0" in c.lower() for c in _set_cookies(answer).values())
    assert me(client) is None and not client.cookies
    thief = site.browser()
    thief.cookies.update(stolen)
    assert me(thief) is None
    site.clock.move(minutes=16)
    late = site.browser()
    late.cookies.update(stolen)
    assert me(late) is None
    assert site.browser().post(f"{API}/auth/logout").status_code == 204


def test_an_old_access_token_is_renewed_without_a_word(site: Site) -> None:
    client = site.signed_in(ANN)
    before = dict(client.cookies)
    site.clock.move(minutes=16)
    # The answer is an error, and still brings the new cookies.
    assert client.get(f"{API}/ingest/jobs/none").status_code == 404
    after = dict(client.cookies)
    assert after[ACCESS] != before[ACCESS]
    assert after[REFRESH] != before[REFRESH]
    assert me(client) is not None and dict(client.cookies) == after


def test_requests_sent_together_share_a_renewal(site: Site) -> None:
    client = site.signed_in(ANN)
    old = dict(client.cookies)
    site.clock.move(minutes=16)

    def ask_me(_: int) -> bool:
        tab = site.browser()
        tab.cookies.update(old)
        return me(tab) is not None

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(ask_me, range(8)))


def test_a_copied_refresh_token_ends_the_session(site: Site) -> None:
    owner = site.signed_in(ANN)
    copy = dict(owner.cookies)
    site.clock.move(minutes=16)
    assert me(owner) is not None and me(owner) is not None  # has a new token now, and uses it
    site.clock.move(minutes=16)
    thief = site.browser()
    thief.cookies.update(copy)
    assert me(thief) is None
    assert me(owner) is None


def test_a_copy_that_was_renewed_twice_ends_the_session_too(site: Site) -> None:
    owner = site.signed_in(ANN)
    thief = site.browser()
    thief.cookies.set(REFRESH, owner.cookies[REFRESH])
    for _ in range(2):
        site.clock.move(minutes=16)
        assert me(thief) is not None
        assert me(thief) is not None
    assert me(owner) is None  # its token was replaced long ago: somebody has a copy
    assert me(thief) is None


def test_a_renewal_that_got_lost_does_not_sign_out(site: Site) -> None:
    client = site.signed_in(ANN)
    for _ in range(3):
        site.clock.move(minutes=16)
        lost = site.browser()  # the answer with the new token never reaches the client
        lost.cookies.update(client.cookies)
        assert me(lost) is not None
        site.clock.move(minutes=2)
        assert me(client) is not None
    # Once the new token has been used, the old one is a copy again.
    old = dict(client.cookies)
    site.clock.move(minutes=16)
    assert me(client) is not None and me(client) is not None
    site.clock.move(minutes=2)
    thief = site.browser()
    thief.cookies.update(old)
    assert me(thief) is None and me(client) is None


@pytest.mark.parametrize("bad", ["code", "next"])
def test_a_refused_request_still_brings_the_new_tokens(site: Site, bad: str) -> None:
    client = site.signed_in(ANN)
    site.clock.move(minutes=16)
    old = client.cookies[REFRESH]
    if bad == "code":
        answer = verify(client, "abc")
    else:
        url = f"{API}/auth/oauth/google/start"
        answer = client.get(url, params={"next": "/" + "x" * 4001})
    assert answer.status_code == 422
    assert client.cookies[REFRESH] != old


def test_a_long_upload_does_not_bring_old_tokens(site: Site) -> None:
    client = site.signed_in(ANN)
    site.clock.move(minutes=16)
    old = dict(client.cookies)
    # An empty upload is refused, but not as one of a guest.
    answer = client.post(f"{API}/ingest/upload", content=b"")
    assert answer.json()["code"] == "invalid_upload" and "set-cookie" not in answer.headers
    assert dict(client.cookies) == old and me(client) is not None
    tab = site.browser()  # the token before is good for an upload too, one of another time is not
    tab.cookies.set(REFRESH, old[REFRESH])
    assert tab.post(f"{API}/ingest/upload", content=b"").status_code == 422
    tab.cookies.set(REFRESH, old[REFRESH] + "x")
    assert tab.post(f"{API}/ingest/upload", content=b"").status_code == 401
    assert me(client) is not None


def test_a_lost_renewal_is_forgiven_for_a_day(site: Site) -> None:
    client = site.signed_in(ANN)
    site.clock.move(minutes=16)
    lost = site.browser()
    lost.cookies.update(client.cookies)
    assert me(lost) is not None
    site.clock.move(days=1, minutes=1)
    assert me(client) is None


def test_a_session_ends_after_thirty_days(site: Site) -> None:
    client = site.signed_in(ANN)
    site.clock.move(days=29)
    assert me(client) is not None
    site.clock.move(days=1, minutes=1)
    assert me(client) is None and not client.cookies


@pytest.mark.parametrize("name", [ACCESS, REFRESH])
@pytest.mark.parametrize("value", ["x", "a.b.c", "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxIn0."])
def test_made_up_tokens_are_no_session(site: Site, name: str, value: str) -> None:
    site.signed_in(ANN)
    client = site.browser()
    client.cookies.set(name, value)
    assert me(client) is None


def test_a_token_for_one_purpose_is_none_for_another(site: Site) -> None:
    client = site.browser()
    client.get(f"{API}/auth/oauth/google/start")
    thief = site.browser()
    thief.cookies.set(ACCESS, client.cookies["__Host-kpitree_oauth"])
    assert me(thief) is None


def test_signing_in_again_ends_the_session_of_this_browser(site: Site) -> None:
    client = site.signed_in(ANN)
    old = dict(client.cookies)
    sign_in(client, "bob@example.com", site.code_for(client, "bob@example.com"))
    assert (me(client) or {})["email"] == "bob@example.com"
    copy = site.browser()
    copy.cookies.update(old)
    assert me(copy) is None


# ---- other sites -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"origin": "http://evil.test", "host": "evil.test"}, 403),
        ({"origin": "http://localhost:9", "host": "localhost:8"}, 403),
        ({"origin": "http://127.0.0.1:8000", "host": "127.0.0.1:8000"}, 202),
        ({"origin": "https://evil.test"}, 403),
        ({"origin": "null"}, 403),
        ({"origin": "http://["}, 403),
        ({"origin": "https://kpi.test.evil.test"}, 403),
        ({"sec-fetch-site": "cross-site"}, 403),
        ({"origin": SITE}, 202),
        ({"origin": "http://localhost:5173"}, 202),
        ({}, 202),
    ],
)
def test_another_site_cannot_send_requests(
    site: Site, headers: dict[str, str], status: int
) -> None:
    answer = site.browser().post(f"{API}/auth/otp/request", json={"email": ANN}, headers=headers)
    assert answer.status_code == status
    if status == 403:
        assert answer.json()["code"] == "cross_site_request" and answer.json()["trace_id"]


def test_the_access_log_does_not_hold_the_code_of_a_provider(site: Site) -> None:
    path = f"{API}/auth/oauth/google/callback"
    args = ("127.0.0.1:1", "GET", f"{path}?state=a&code=secret", "1.1", 302)
    form = '%s - "%s %s HTTP/%s" %d'
    log = logging.getLogger("uvicorn.access")
    record = log.makeRecord(log.name, logging.INFO, "", 0, form, args, None)
    log.filter(record)
    assert path in record.getMessage() and "secret" not in record.getMessage()


def test_guests_leave_no_trace(site: Site) -> None:
    client = site.browser()
    for route in ("/auth/me", "/auth/providers", "/workspaces", "/overview", "/health"):
        assert client.get(f"{API}{route}").status_code == 200
    client.cookies.set(REFRESH, "made-up")
    assert me(client) is None
    assert not site.db.exists()


# ---- senders ---------------------------------------------------------------------------------


def test_the_console_writes_the_code_to_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    outbox = tmp_path / "out" / "codes.jsonl"
    sender = make_sender(auth_settings(email_outbox_file=outbox), httpx.Client())
    assert isinstance(sender, ConsoleEmailSender) and sender.delivery == "console"
    with caplog.at_level(logging.WARNING, "kpitree.auth"):
        sender.send_code(ANN, "012345", 10)
    assert "012345" in caplog.text
    assert '"code": "012345"' in outbox.read_text(encoding="utf-8")


def test_resend_gets_one_request() -> None:
    seen: list[httpx.Request] = []
    status = 200

    def service(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={"id": "1"})

    cfg = auth_settings(
        email_provider="resend", email_from="kpi@example.com", resend_api_key="re_key"
    )
    sender = make_sender(cfg, httpx.Client(transport=httpx.MockTransport(service)))
    assert isinstance(sender, ResendEmailSender)
    sender.send_code(ANN, "123456", 10)
    assert str(seen[0].url) == "https://api.resend.com/emails"
    assert seen[0].headers["authorization"] == "Bearer re_key"
    assert b"123456" in seen[0].content and b"ann@example.com" in seen[0].content
    status = 403
    with pytest.raises(EmailNotSentError):
        sender.send_code(ANN, "123456", 10)


@pytest.mark.parametrize("security", ["starttls", "ssl", "none"])
def test_smtp_logs_in_after_the_line_is_encrypted(
    monkeypatch: pytest.MonkeyPatch, security: str
) -> None:
    steps: list[str] = []

    class Server:
        def __init__(self, host: str, port: int, **options: Any) -> None:
            steps.append(f"connect {host}:{port} {'context' in options}")

        def __enter__(self) -> Server:
            return self

        def __exit__(self, *_: object) -> None:
            steps.append("quit")

        def starttls(self, context: object) -> None:
            assert context is not None
            steps.append("starttls")

        def login(self, user: str, password: str) -> None:
            steps.append(f"login {user} {password}")

        def send_message(self, message: Any) -> None:
            assert message["To"] == ANN and "123456" in message.get_content()
            assert "123456" not in message["Subject"]
            steps.append("send")

    monkeypatch.setattr("smtplib.SMTP", Server)
    monkeypatch.setattr("smtplib.SMTP_SSL", Server)
    cfg = auth_settings(
        email_provider="smtp",
        email_from="kpi@example.com",
        smtp_host="mail",
        smtp_user="u",
        smtp_password="p",
        smtp_security=security,
    )
    SMTPEmailSender(cfg).send_code(ANN, "123456", 10)
    tls = ["starttls"] if security == "starttls" else []
    assert steps == [f"connect mail:587 {security == 'ssl'}", *tls, "login u p", "send", "quit"]


def test_an_unreachable_mail_server_is_an_error() -> None:
    cfg = auth_settings(
        email_provider="smtp", email_from="k@example.com", smtp_host="127.0.0.1", smtp_port=1
    )
    with pytest.raises(EmailNotSentError):
        SMTPEmailSender(cfg).send_code(ANN, "123456", 10)


# ---- settings --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"auth_secret": "short"},
        {"google_client_secret": None},
        {"facebook_client_id": None},
        {"email_provider": "smtp"},
        {"email_provider": "smtp", "email_from": "a@b.de"},
        {"email_provider": "resend", "email_from": "a@b.de"},
        {"public_url": "kpi.example.com"},
        {"public_url": "https://kpi.example.com/app"},
        {"public_url": "javascript://kpi.example.com"},
    ],
)
def test_half_a_configuration_stops_the_start(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        auth_settings(**changes)


def test_secrets_do_not_show_in_a_log() -> None:
    text = repr(auth_settings(smtp_password="hidden-1", resend_api_key="hidden-2"))
    assert "hidden" not in text and "google-secret" not in text and "s" * 40 not in text


def test_a_mistake_in_the_settings_does_not_print_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_SECRET", "too-short")
    monkeypatch.setenv("RESEND_API_KEY", "re_live_1234")
    with pytest.raises(ValidationError) as refused:
        AuthSettings(_env_file=None)  # type: ignore[call-arg]
    assert "AUTH_SECRET needs" in str(refused.value)
    assert "too-short" not in str(refused.value) and "re_live" not in str(refused.value)
