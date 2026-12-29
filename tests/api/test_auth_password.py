"""Accounts with a password: sign up, sign in, reset, and what nobody may learn (ADR-0029)."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from statistics import median
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from _auth import API, SITE, Site, auth_settings, me, sign_in
from _ingest import csv_bytes, ingest_settings, loaded, rows
from kpitree.api import visitor
from kpitree.auth import passwords
from kpitree.auth.email import EmailNotSentError, ResendEmailSender
from kpitree.auth.errors import AuthError
from kpitree.auth.oauth import Identity
from kpitree.auth.service import AuthService, Visit
from kpitree.auth.store import AuthStore
from kpitree.common.settings import Settings

ANN, BOB = "ann@gmail.com", "bob@example.com"
FIRST, SECOND = "correct horse battery", "Another-Secret-42"


@pytest.fixture
def site(api_cfg: Settings, tmp_path: Path) -> Site:
    return Site(api_cfg.model_copy(update={"app_state_db": tmp_path / "state.sqlite"}))


def post(client: TestClient, route: str, **body: Any) -> httpx.Response:
    return client.post(f"{API}/auth/{route}", json=body)


def register(
    client: TestClient, email: str = ANN, password: str = FIRST, **more: Any
) -> httpx.Response:
    return post(client, "register", email=email, password=password, **more)


def confirm(client: TestClient, code: str, email: str = ANN) -> httpx.Response:
    return post(client, "register/verify", email=email, code=code)


def login(client: TestClient, email: str = ANN, password: str = FIRST) -> httpx.Response:
    return post(client, "login", email=email, password=password)


def forgot(client: TestClient, email: str = ANN) -> httpx.Response:
    return post(client, "password/forgot", email=email)


def reset(
    client: TestClient, code: str, password: str = SECOND, email: str = ANN
) -> httpx.Response:
    return post(client, "password/reset", email=email, code=code, new_password=password)


def error(answer: httpx.Response) -> tuple[int, str]:
    return answer.status_code, answer.json()["code"]


def without_trace(answer: httpx.Response) -> dict[str, Any]:
    body: dict[str, Any] = answer.json()
    body.pop("trace_id", None)
    return body


def last(site: Site) -> str:
    """The code of the newest mail."""
    return site.outbox.sent[-1][1]


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 10**6:06d}"


def member(site: Site, email: str = ANN, password: str = FIRST) -> TestClient:
    """A browser whose user has just registered."""
    client = site.browser()
    assert register(client, email, password).status_code == 202
    assert confirm(client, last(site), email).status_code == 200
    return client


def at(site: Site, host: str) -> TestClient:
    """A browser with this network address."""
    return TestClient(site.app, base_url=SITE, client=(host, 1))


def table(site: Site, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(site.db)) as con:
        return con.execute(sql).fetchall()


# ---- signing up ------------------------------------------------------------------------------


def test_the_whole_way_of_an_account(site: Site) -> None:
    client = site.browser()
    answer = register(
        client, " Ann@Gmail.com ", display_name="  Ann \N{RIGHT-TO-LEFT OVERRIDE} Example "
    )
    assert answer.status_code == 202
    assert answer.json() == {"email": ANN, "expires_in_seconds": 600, "resend_after_seconds": 60}
    ((to, code),) = site.outbox.sent
    assert to == ANN and site.outbox.kinds == ["register_verify"] and code not in answer.text

    # Nobody is a user yet, and the right password says what is missing.
    assert me(client) is None and table(site, "SELECT count(*) FROM users") == [(0,)]
    assert error(login(client)) == (403, "email_not_verified")
    assert error(login(client, password=SECOND)) == (401, "invalid_credentials")
    assert me(client) is None

    assert confirm(client, wrong(code)).json()["details"] == {"attempts_left": 4}
    done = confirm(client, code)
    assert done.status_code == 200
    user = done.json()["user"]
    assert user["email"] == ANN and user["email_verified"] is True
    assert user["display_name"] == "Ann Example"
    assert me(client) == user
    assert error(confirm(client, code)) == (422, "code_expired")

    assert client.post(f"{API}/auth/logout").status_code == 204
    assert me(client) is None
    again = login(client, "ANN@gmail.com")
    assert again.status_code == 200 and again.json()["user"] == user == me(client)


def test_every_cookie_is_closed_and_of_this_host_only(site: Site) -> None:
    """A neighbour under the same domain could otherwise plant a registration of his own, whose
    code the owner of the address then confirms."""
    client = site.browser()
    answers = [register(client), confirm(client, last(site)), forgot(client)]
    answers.append(client.get(f"{API}/auth/oauth/google/start"))
    names = set()
    for text in (c for a in answers for c in a.headers.get_list("set-cookie")):
        names.add(text.split("=", 1)[0])
        flags = {f.strip().lower() for f in text.split(";")[1:]}
        assert {"httponly", "secure", "samesite=lax", "path=/"} <= flags
        assert not any(f.startswith("domain") for f in flags)
    kinds = ("access", "refresh", "register", "device", "reset", "oauth")
    assert names == {f"__Host-kpitree_{kind}" for kind in kinds}
    assert "__Host-kpitree_register" not in client.cookies  # it is used
    planted = site.browser()
    planted.cookies.set("kpitree_reset", client.cookies["__Host-kpitree_reset"])
    assert error(reset(planted, last(site))) == (422, "code_expired")


def test_a_registration_belongs_to_the_browser_that_began_it(site: Site) -> None:
    client, other = site.browser(), site.browser()
    register(client)
    code = last(site)
    assert error(confirm(other, code)) == (422, "code_expired")
    assert error(confirm(client, code, BOB)) == (422, "code_expired")
    assert confirm(client, code).status_code == 200


def test_a_code_of_a_registration_expires_and_has_five_attempts(site: Site) -> None:
    client = site.browser()
    register(client)
    code = last(site)
    for _ in range(4):
        assert error(confirm(client, wrong(code))) == (422, "invalid_code")
    assert error(confirm(client, wrong(code))) == (422, "code_expired")
    assert error(confirm(client, code)) == (422, "code_expired")
    site.clock.move(minutes=1)
    register(client)
    site.clock.move(minutes=10)
    assert error(confirm(client, last(site))) == (422, "code_expired")


def test_registering_again_sends_another_code_and_the_last_password_counts(site: Site) -> None:
    client = site.browser()
    register(client)
    old = last(site)
    early = register(client, password=SECOND)
    assert error(early) == (429, "otp_rate_limited") and early.headers["retry-after"] == "60"
    site.clock.move(minutes=1)
    register(client, password=SECOND)
    if old != last(site):
        assert error(confirm(client, old)) == (422, "invalid_code")
    assert error(login(client)) == (401, "invalid_credentials")
    assert error(login(client, password=SECOND)) == (403, "email_not_verified")
    assert confirm(client, last(site)).status_code == 200
    assert login(site.browser(), password=SECOND).status_code == 200


def test_a_registration_is_forgotten_after_a_day(site: Site) -> None:
    register(site.browser())
    site.clock.move(days=1, seconds=1)
    assert error(login(site.browser())) == (401, "invalid_credentials")
    register(site.browser(), BOB)
    assert table(site, "SELECT email FROM pending_registrations") == [(BOB,)]


def test_a_mail_that_does_not_leave_is_said(site: Site) -> None:
    site.outbox.fails = EmailNotSentError("refused")
    assert error(register(site.browser())) == (502, "email_not_sent")


# ---- the password ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("password", "text"),
    [
        ("123456789", "at least 10"),
        (
            "e\N{COMBINING ACUTE ACCENT}" * 9,
            "at least 10",
        ),  # nine letters, however they are written
        ("x1y2z3" * 22, "at most 128"),
        (
            "\N{ARABIC LIGATURE SALLALLAHOU ALAYHE WASALLAM}" * 20,
            "at most 128",
        ),  # one sign that becomes eighteen
        ("a" * 12, "too easy"),
        (" " * 12, "too easy"),
        ("Password123", "too easy"),
        ("Ann@Gmail.com", "e-mail address"),
    ],
)
def test_a_password_that_is_not_accepted(site: Site, password: str, text: str) -> None:
    answer = register(site.browser(), password=password)
    assert error(answer) == (422, "weak_password") and text in answer.json()["message"]
    assert password not in answer.text
    assert site.outbox.sent == [] and not site.db.exists()


@pytest.mark.parametrize("password", ["", "x" * 1025, None, 1234567890123])
def test_what_is_no_password_is_refused_without_repeating_it(site: Site, password: object) -> None:
    client = site.browser()
    for route in ("register", "login"):
        answer = client.post(
            f"{API}/auth/{route}",
            content=json.dumps({"email": ANN, "password": password}),
            headers={"content-type": "application/json"},
        )
        assert error(answer) == (422, "validation_error")
        assert "xxxx" not in answer.text and "1234567890123" not in answer.text


def test_half_a_sign_is_no_failure_of_the_server(site: Site) -> None:
    """JSON can hold a surrogate alone, which no encoding of a text can."""
    client = site.browser()
    for route in ("register", "login"):
        body = '{"email": "ann@gmail.com", "password": "Secret-12345-\\ud800"}'
        headers = {"content-type": "application/json"}
        answer = client.post(f"{API}/auth/{route}", content=body, headers=headers)
        assert answer.status_code == (202 if route == "register" else 403)


@pytest.mark.parametrize("length", [10, 128])
def test_both_ends_of_the_length_are_accepted(site: Site, length: int) -> None:
    password = ("aB3-" * 32)[:length]
    member(site, password=password)
    assert login(site.browser(), password=password).status_code == 200


def test_the_same_password_from_another_keyboard(site: Site) -> None:
    member(site, password="Cafe\N{COMBINING ACUTE ACCENT} au lait 42")
    assert (
        login(site.browser(), password="Café\N{NO-BREAK SPACE}au\N{EM SPACE}lait 42").status_code
        == 200
    )
    assert login(site.browser(), password=" Café au lait 42").status_code == 401


def test_a_password_is_stored_as_argon2id_with_its_own_salt(site: Site) -> None:
    member(site)
    member(site, BOB)
    kept = [h for (h,) in table(site, "SELECT password_hash FROM password_credentials")]
    assert len(set(kept)) == 2
    form = r"\$argon2id\$v=19\$m=19456,t=2,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}"
    assert all(re.fullmatch(form, text) for text in kept)
    with closing(sqlite3.connect(site.db)) as con:
        assert FIRST not in "\n".join(con.iterdump())


def test_no_password_reaches_the_log(site: Site, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        member(site)
        login(site.browser(), password=SECOND)
    assert FIRST not in caplog.text and SECOND not in caplog.text


# ---- signing in ------------------------------------------------------------------------------


def test_a_wrong_password_and_an_unknown_address_look_the_same(site: Site) -> None:
    member(site)
    by_code = "code@example.com"
    client = site.browser()
    sign_in(client, by_code, site.code_for(client, by_code))
    answers = [
        login(site.browser(), password=SECOND),
        login(site.browser(), "nobody@example.com"),
        login(site.browser(), by_code),  # an account without a password
        login(site.browser(), password="x" * 200),
    ]
    for answer in answers:
        assert error(answer) == (401, "invalid_credentials")
        assert without_trace(answer) == without_trace(answers[0])
        assert "set-cookie" not in answer.headers


def test_every_failure_costs_the_same_hashes(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    member(site)
    register(site.browser(), BOB)
    seen: list[str | None] = []
    real = passwords.matches

    def counted(password: str, stored: str | None) -> bool:
        seen.append(stored)
        return real(password, stored)

    monkeypatch.setattr(passwords, "matches", counted)
    for email in (ANN, BOB, "nobody@example.com"):
        seen.clear()
        assert login(site.browser(), email, "wrong password 1").status_code == 401
        assert len(seen) == 2, email


def test_a_missing_hash_takes_as_long_as_a_wrong_one() -> None:
    stored = passwords.make_hash(FIRST)

    def cost(against: str | None) -> float:
        times = []
        for _ in range(15):
            begun = time.perf_counter()
            assert not passwords.matches(SECOND, against)
            times.append(time.perf_counter() - begun)
        return median(times)

    assert 0.25 < cost(None) / cost(stored) < 4  # without the work it would be thousands


def test_ten_failures_block_an_address_known_or_not(site: Site) -> None:
    member(site)
    answers: dict[str, list[tuple[int, str]]] = {}
    for email in (ANN, "nobody@example.com"):
        tries = [login(site.browser(), email, "wrong password 1") for _ in range(11)]
        answers[email] = [error(a) for a in tries]
        assert tries[-1].headers["retry-after"] == "900"
        assert tries[-1].json()["details"] == {"retry_after_seconds": 900}
    assert answers[ANN] == answers["nobody@example.com"]
    assert answers[ANN] == [(401, "invalid_credentials")] * 10 + [(429, "login_rate_limited")]
    assert error(login(site.browser())) == (429, "login_rate_limited")  # the right one as well
    assert me(site.signed_in(ANN)) is not None  # the other ways stay open
    site.clock.move(minutes=15)
    assert login(site.browser()).status_code == 200


def test_a_success_takes_back_its_own_attempt_only(site: Site) -> None:
    member(site)
    for _ in range(9):
        login(site.browser(), password=SECOND)
    for _ in range(3):
        assert login(site.browser()).status_code == 200
    assert login(site.browser(), password=SECOND).status_code == 401
    assert error(login(site.browser())) == (429, "login_rate_limited")


def test_nobody_can_lock_the_owner_out_of_a_known_browser(site: Site) -> None:
    owner = member(site)
    owner.post(f"{API}/auth/logout")
    attacker = member(site, BOB)  # has a device token too, for his own address
    for _ in range(10):
        assert login(attacker, password=SECOND).status_code == 401
    for client in (attacker, site.browser()):
        assert error(login(client)) == (429, "login_rate_limited")
    assert login(owner).status_code == 200
    # A copy of the token is worth ten attempts, not more.
    for _ in range(10):
        assert login(owner, password=SECOND).status_code == 401
    assert error(login(owner)) == (429, "login_rate_limited")


def test_a_known_browser_is_forgotten_with_its_password(site: Site) -> None:
    """Somebody who knew the old password may have collected many such tokens."""
    thief = member(site)
    site.clock.move(minutes=2)
    client = site.browser()
    forgot(client)
    assert reset(client, last(site)).status_code == 200
    for _ in range(10):
        login(site.browser(), password="wrong password 1")
    assert error(login(thief, password=SECOND)) == (429, "login_rate_limited")
    assert login(client, password=SECOND).status_code == 200


def test_ended_sessions_take_no_place(site: Site) -> None:
    phone = member(site)
    for _ in range(25):
        site.clock.move(seconds=1)
        client = site.browser()
        login(client)
        client.post(f"{API}/auth/logout")
    assert me(phone) is not None


def test_logins_that_work_are_limited_too(api_cfg: Settings, tmp_path: Path) -> None:
    """Each costs a hash and a session."""
    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    site = Site(cfg, auth_settings(login_ip_max_failures=6))
    first = member(site)
    codes = []
    for _ in range(25):
        site.clock.move(seconds=1)
        codes.append(login(site.browser()).status_code)
    assert codes == [200] * 24 + [429]
    assert table(site, "SELECT count(*) FROM sessions") == [(20,)]
    assert me(first) is None  # the oldest ones went


def test_parallel_guesses_get_no_extra_attempts(site: Site) -> None:
    member(site)
    with ThreadPoolExecutor(12) as pool:
        tries = pool.map(lambda _: login(site.browser(), password=SECOND).status_code, range(24))
        codes = list(tries)
    assert codes.count(401) == 10 and codes.count(429) == 14


def test_failures_count_for_an_ipv6_network(api_cfg: Settings, tmp_path: Path) -> None:
    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    site = Site(cfg, auth_settings(login_ip_max_failures=3))
    for n in range(3):
        client = at(site, f"2001:db8:1:2::{n}")
        assert login(client, f"a{n}@example.com").status_code == 401
    assert login(at(site, "2001:db8:1:2:ffff::9"), "a9@example.com").status_code == 429
    assert login(at(site, "2001:db8:1:3::1"), "a9@example.com").status_code == 401


def test_codes_for_all_purposes_share_the_hour(api_cfg: Settings, tmp_path: Path) -> None:
    """The pause is per purpose, the hour is not: there are no more guesses than before."""
    cfg = api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"})
    site = Site(cfg, auth_settings(otp_ip_resend_seconds=60, otp_ip_max_per_hour=5))
    client = at(site, "2001:db8:1:2::1")

    def ask_all() -> list[int]:
        code = post(client, "otp/request", email=ANN)
        return [a.status_code for a in (register(client), forgot(client), code)]

    assert ask_all() == [202, 200, 202]
    assert ask_all() == [429] * 3
    site.clock.move(minutes=1)
    assert sorted(ask_all()) == [202, 202, 429] or sorted(ask_all()) == [429] * 3
    site.clock.move(minutes=1)
    assert error(register(at(site, "2001:db8:1:2::2"), BOB)) == (429, "otp_rate_limited")
    assert error(register(at(site, "2001:db8:9::1"))) == (429, "otp_rate_limited")
    assert register(at(site, "2001:db8:9::1"), BOB).status_code == 202


# ---- a code has one purpose ------------------------------------------------------------------


@pytest.mark.parametrize("asked", ["otp_login", "register_verify", "password_reset"])
def test_a_code_works_for_its_own_purpose_only(site: Site, asked: str) -> None:
    member(site)
    site.clock.move(minutes=2)
    client = site.browser()
    if asked == "otp_login":
        site.code_for(client, ANN)
    elif asked == "register_verify":
        register(client, password=SECOND)
    else:
        forgot(client)
    code = last(site)
    ((code_id,),) = table(
        site, f"SELECT id FROM email_otp_codes WHERE purpose = '{asked}' AND consumed_at IS NULL"
    )
    # Also when somebody puts the id into the cookies of the other purposes by hand.
    cheat = site.browser()
    for name in visitor.CODE_COOKIES.values():
        cheat.cookies.set(f"__Host-{name}", code_id)
    tries: dict[str, Callable[[], httpx.Response]] = {
        "otp_login": lambda: post(cheat, "otp/verify", email=ANN, code=code),
        "register_verify": lambda: confirm(cheat, code),
        "password_reset": lambda: reset(cheat, code),
    }
    for purpose, attempt in tries.items():
        if purpose != asked:
            assert error(attempt()) == (422, "code_expired"), purpose
    assert table(site, f"SELECT attempts FROM email_otp_codes WHERE id = '{code_id}'") == [(0,)]
    assert me(cheat) is None and login(site.browser()).status_code == 200
    assert tries[asked]().status_code == 200


# ---- a new password --------------------------------------------------------------------------


def test_a_new_password_ends_every_session(site: Site) -> None:
    laptop = member(site)
    phone = site.browser()
    login(phone)
    stolen = dict(phone.cookies)
    site.clock.move(minutes=2)
    client = site.browser()
    answer = forgot(client, "Ann@gmail.com")
    assert answer.status_code == 200
    assert answer.json() == {"email": ANN, "expires_in_seconds": 600, "resend_after_seconds": 60}
    assert site.outbox.kinds[-1] == "password_reset"
    code = last(site)
    assert me(laptop) is not None and me(phone) is not None  # asking alone changes nothing

    assert error(reset(client, code, "short")) == (422, "weak_password")
    assert error(reset(client, wrong(code))) == (422, "invalid_code")
    assert me(laptop) is not None
    done = reset(client, code)
    assert done.status_code == 200 and me(client) == done.json()["user"]

    assert me(laptop) is None and me(phone) is None
    site.clock.move(minutes=16)  # the refresh tokens are worthless too
    thief = site.browser()
    thief.cookies.update(stolen)
    assert me(thief) is None and me(client) is not None
    assert error(login(site.browser())) == (401, "invalid_credentials")
    assert login(site.browser(), password=SECOND).status_code == 200
    assert error(reset(client, code)) == (422, "code_expired")


def test_asking_for_a_new_password_does_not_say_who_has_an_account(site: Site) -> None:
    member(site)
    site.clock.move(minutes=2)
    before = len(site.outbox.sent)
    nobody = "nobody@example.com"
    known, unknown = site.browser(), site.browser()
    first, second = forgot(known), forgot(unknown, nobody)
    assert first.status_code == second.status_code == 200
    assert {**first.json(), "email": ""} == {**second.json(), "email": ""}
    for answer in (first, second):
        (cookie,) = answer.headers.get_list("set-cookie")
        assert cookie.startswith("__Host-kpitree_reset=")
    assert [to for to, _ in site.outbox.sent[before:]] == [ANN]
    # Trying codes and asking again look the same as well.
    a, b = reset(known, wrong(last(site))), reset(unknown, "123456", email=nobody)
    assert error(a) == (422, "invalid_code")
    if error(b) != (422, "code_expired"):  # once in a million the number is right
        assert without_trace(a) == without_trace(b)
    a, b = forgot(known), forgot(unknown, nobody)
    assert error(a) == error(b) == (429, "otp_rate_limited")


def test_an_address_that_only_facebook_names_gets_no_mail(site: Site) -> None:
    site.oauth(site.browser(), "facebook")
    assert forgot(site.browser()).status_code == 200
    assert site.outbox.sent == []


def test_a_mail_for_a_new_password_neither_delays_nor_fails_the_answer(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    waiting: list[Callable[[], None]] = []
    member(site)
    site.clock.move(minutes=2)
    site.auth._later = waiting.append
    for fails in (EmailNotSentError("smtp.secret"), RuntimeError("boom")):
        site.outbox.fails = fails
        assert forgot(site.browser()).status_code == 200
        site.clock.move(minutes=1)
        waiting.pop()()
        # The code still counts attempts, as the one of an address without an account does.
        site.clock.move(minutes=1)
        client = site.browser()
        forgot(client)
        waiting.pop()()
        tried = reset(client, "123456")
        assert tried.json()["details"] == {"attempts_left": 4}
        site.clock.move(hours=1)
    assert "smtp.secret" in caplog.text and "boom" in caplog.text


def test_mails_that_wait_leave_before_the_server_stops(tmp_path: Path) -> None:
    outbox = tmp_path / "codes.jsonl"
    service = AuthService(auth_settings(email_outbox_file=outbox), tmp_path / "s.sqlite")
    _, code_id = service.register(ANN, FIRST, None, "ip", None)
    code = json.loads(outbox.read_text("utf-8"))["code"]
    service.confirm(ANN, code, code_id)
    service.forgot(ANN, "ip", None)
    service.close()
    assert '"mail": "password_reset"' in outbox.read_text("utf-8")


@pytest.mark.parametrize("way", ["password", "code", "google", "register"])
def test_a_sign_in_under_way_does_not_outlive_a_new_password(site: Site, way: str) -> None:
    """Who it is was proven a moment before the password changed, the session begins after it."""
    member(site)
    site.clock.move(minutes=2)
    client = site.browser()
    forgot(client)
    new = last(site)
    if way == "password":
        proven = site.auth.login(ANN, FIRST, "ip")
    elif way == "code":
        _, asked = site.auth.request_code(ANN, "ip", None)
        proven = site.auth.verify_code(ANN, last(site), asked)
    elif way == "google":
        who = Identity("google", "g-1", ANN, True, None, None)
        proven = site.auth.store.user_of(who, site.clock.now)
    else:
        _, asked = site.auth.register(ANN, SECOND, None, "ip", None)
        proven = site.auth.confirm(ANN, last(site), asked)
        site.clock.move(minutes=2)
        forgot(client)
        new = last(site)
    assert reset(client, new, "the newest password").status_code == 200
    with pytest.raises(AuthError) as refused:
        site.auth.sign_in(proven, Visit(), None, "ip")
    assert refused.value.code == "sign_in_outdated"
    live = "SELECT count(*) FROM sessions WHERE revoked_at IS NULL"
    assert table(site, live) == [(1,)]


# ---- one person, several ways ----------------------------------------------------------------


def test_somebody_elses_registration_never_reaches_the_account(site: Site) -> None:
    """An attacker registers the address first; then its owner comes by other ways."""
    evil = "attacker password 1"
    attacker, owner = site.browser(), site.browser()
    register(attacker, password=evil)
    planted = last(site)
    site.oauth(owner, "google")
    assert (me(owner) or {})["email"] == ANN
    assert table(site, "SELECT * FROM password_credentials") == []
    assert error(login(site.browser(), password=evil)) == (403, "email_not_verified")
    assert error(confirm(attacker, wrong(last(site)))) == (422, "invalid_code")
    assert me(attacker) is None and me(owner) is not None
    # The owner sets a password. The code of the attacker is over, and nothing tells him why.
    site.clock.move(minutes=2)
    forgot(owner)
    assert reset(owner, last(site)).status_code == 200
    for number in (planted, wrong(planted)):
        assert error(confirm(attacker, number)) == (422, "invalid_code")
    assert error(login(site.browser(), password=evil)) == (403, "email_not_verified")
    site.clock.move(days=1)
    assert error(login(site.browser(), password=evil)) == (401, "invalid_credentials")


@pytest.mark.parametrize("before", ["password", "google", "code"])
def test_registering_a_known_address_says_nothing_and_needs_the_mailbox(
    site: Site, before: str
) -> None:
    if before == "password":
        owner = member(site)
    elif before == "google":
        owner = site.browser()
        site.oauth(owner, "google")
    else:
        owner = site.signed_in(ANN)
    user = me(owner)
    assert user is not None
    site.clock.move(minutes=2)
    client = site.browser()
    known = register(client, password=SECOND, display_name="X")
    new = register(site.browser(), BOB)
    assert known.status_code == new.status_code == 202
    assert {**known.json(), "email": ""} == {**new.json(), "email": ""}
    assert site.outbox.kinds[-2:] == ["register_known", "register_verify"]
    assert me(owner) == user and me(client) is None
    assert error(login(site.browser(), password=SECOND)) == (403, "email_not_verified")

    done = confirm(client, site.outbox.sent[-2][1]).json()["user"]
    assert done["id"] == user["id"]
    assert done["display_name"] == (user["display_name"] or "X")
    assert me(owner) is None  # the password changed: every other device signs in again
    assert login(site.browser(), password=SECOND).status_code == 200
    assert table(site, f"SELECT count(*) FROM users WHERE email = '{ANN}'") == [(1,)]


def test_google_joins_an_account_with_a_password_and_leaves_the_password(site: Site) -> None:
    first = me(member(site))
    client = site.browser()
    site.oauth(client, "google")
    assert (me(client) or {})["id"] == (first or {})["id"]
    assert login(site.browser()).status_code == 200


def test_facebook_and_a_password_stay_apart(site: Site) -> None:
    client = site.browser()
    site.oauth(client, "facebook")
    facebook, owner = me(client), me(member(site))
    assert facebook is not None and owner is not None
    assert facebook["email"] == owner["email"] and facebook["id"] != owner["id"]
    again = site.browser()
    site.oauth(again, "facebook")
    assert (me(again) or {})["id"] == facebook["id"]
    assert login(site.browser()).json()["user"]["id"] == owner["id"]


def test_workspaces_follow_the_person_and_nobody_else(tmp_path: Path) -> None:
    site = Site(ingest_settings(tmp_path))

    def names(client: TestClient) -> list[str]:
        return [w["name"] for w in client.get(f"{API}/workspaces").json()["workspaces"]][1:]

    with site.browser() as ann:
        register(ann)
        confirm(ann, last(site))
        workspace = loaded(ann, "a.csv", csv_bytes(rows()), workspace="Mine")
        bob = member(site, BOB)
        by_google, by_facebook, by_password = site.browser(), site.browser(), site.browser()
        site.oauth(by_google, "google")
        site.oauth(by_facebook, "facebook")
        login(by_password)
        for own in (ann, by_google, by_password):
            assert names(own) == ["Mine"]
        for other in (bob, by_facebook, site.browser()):
            assert names(other) == []
            answer = other.get(f"{API}/health", params={"profile": workspace})
            assert error(answer) == (404, "unknown_profile")
        site.clock.move(minutes=2)
        client = site.browser()
        forgot(client)
        assert reset(client, last(site)).status_code == 200
        assert names(client) == ["Mine"] and names(by_google) == []


# ---- other sites, other files, mails ---------------------------------------------------------


@pytest.mark.parametrize(
    "route", ["register", "register/verify", "login", "password/forgot", "password/reset"]
)
def test_another_site_cannot_use_the_routes(site: Site, route: str) -> None:
    body = {"email": ANN, "password": FIRST, "code": "123456", "new_password": SECOND}
    headers = {"origin": "https://evil.test"}
    answer = site.browser().post(f"{API}/auth/{route}", json=body, headers=headers)
    assert error(answer) == (403, "cross_site_request")
    assert not site.db.exists()


OLD = """
CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT, email_verified INTEGER NOT NULL,
  display_name TEXT, avatar_url TEXT, created_at TEXT NOT NULL, last_login_at TEXT NOT NULL);
CREATE TABLE auth_identities (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, provider TEXT NOT NULL,
  provider_user_id TEXT NOT NULL, email TEXT, created_at TEXT NOT NULL,
  UNIQUE (provider, provider_user_id));
CREATE TABLE email_otp_codes (id TEXT PRIMARY KEY, email TEXT NOT NULL, code_hash TEXT NOT NULL,
  ip_hash TEXT NOT NULL, expires_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  consumed_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE sessions (id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
  refresh_token_hash TEXT NOT NULL UNIQUE, previous_token_hash TEXT, rotated_at TEXT,
  arrived INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  revoked_at TEXT, user_agent TEXT, ip_hash TEXT);
"""


def test_a_state_file_from_before_the_passwords(site: Site) -> None:
    """The users, sessions and even a code that waits go on."""
    client, late = site.signed_in(ANN), site.browser()
    user = me(client)
    site.clock.move(minutes=2)
    code = site.code_for(late, ANN)
    old = site.db.with_name("old.sqlite")
    with closing(sqlite3.connect(old)) as con:
        con.executescript(OLD)
        con.execute("ATTACH ? AS new", (str(site.db),))
        for name in ("users", "email_otp_codes", "sessions"):
            columns = ", ".join(r[1] for r in con.execute(f"PRAGMA main.table_info({name})"))
            con.execute(f"INSERT INTO main.{name} ({columns}) SELECT {columns} FROM new.{name}")
        con.commit()
    site.auth.store = AuthStore(old)
    AuthStore(old)  # a second start changes nothing
    assert me(client) == user
    assert sign_in(late, ANN, code) == user
    assert error(login(site.browser())) == (401, "invalid_credentials")
    assert register(late).status_code == 202
    assert confirm(late, last(site)).json()["user"] == user


def test_each_mail_says_what_its_code_does() -> None:
    seen: list[str] = []

    def service(request: httpx.Request) -> httpx.Response:
        seen.append(request.content.decode())
        return httpx.Response(200, json={"id": "1"})

    cfg = auth_settings(email_provider="resend", email_from="k@example.com", resend_api_key="re")
    sender = ResendEmailSender(cfg, httpx.Client(transport=httpx.MockTransport(service)))
    for mail in ("otp_login", "register_verify", "register_known", "password_reset"):
        sender.send_code(ANN, "123456", 10, mail)
    subjects = [json.loads(text)["subject"] for text in seen]
    assert len(set(subjects)) == 4 and not any("123456" in s for s in subjects)
    assert "creates your account" in seen[1] and "replaces its" in seen[2]
    assert all("If you did not ask for it" in text for text in seen)
