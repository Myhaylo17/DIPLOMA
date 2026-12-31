"""From ``.env`` to a mail and a button: loading, the line at the start, senders on a real socket,
and the command that checks it all."""

from __future__ import annotations

import base64
import codecs
import datetime as dt
import logging
import os
import socket
import ssl
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import suppress
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from pydantic import ValidationError

from _auth import API, KEY, Site, auth_settings
from _support import ROOT
from kpitree.auth import check
from kpitree.auth.diagnose import advice, summary
from kpitree.auth.email import (
    ConsoleEmailSender,
    EmailNotSentError,
    ResendEmailSender,
    SMTPEmailSender,
)
from kpitree.auth.settings import AuthSettings
from kpitree.common import env_file
from kpitree.common.settings import Settings

ANN = "ann@example.com"
PASSWORD = "open sesame 42"
ENV = """\
# Коментар українською
PUBLIC_URL=http://localhost:5174
AUTH_SECRET=0123456789abcdef0123456789abcdef
GOOGLE_CLIENT_ID=1-a.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=google-hidden
FACEBOOK_CLIENT_ID=1234567890
FACEBOOK_CLIENT_SECRET=facebook-hidden
EMAIL_PROVIDER=smtp
EMAIL_FROM=KPI Tree <ann@gmail.com>
SMTP_HOST=smtp.gmail.com
SMTP_USER=ann@gmail.com
SMTP_PASSWORD=abcd efgh ijkl mnop
"""
SECRETS = ("0123456789abcdef", "google-hidden", "facebook-hidden", "abcd", "mnop")


@pytest.fixture(autouse=True)
def _clean_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in AuthSettings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def read(path: Path) -> AuthSettings:
    return AuthSettings(_env_file=path, _env_file_encoding=env_file.encoding_of(path))  # type: ignore[call-arg]


# ---- .env ------------------------------------------------------------------------------------


def test_the_file_in_the_root_is_used_from_any_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KPITREE_ENV_FILE")
    monkeypatch.chdir(tmp_path)
    assert env_file.find_env_file() == ROOT / ".env"
    monkeypatch.setenv("KPITREE_ENV_FILE", str(tmp_path / "other"))
    assert env_file.find_env_file() == tmp_path / "other"
    monkeypatch.setenv("KPITREE_ENV_FILE", "")
    assert env_file.find_env_file() is None


def test_the_tests_never_read_the_file_of_the_developer() -> None:
    assert env_file.ENV_FILE is None
    assert AuthSettings.model_config["env_file"] is None
    assert Settings.model_config["env_file"] is None


@pytest.mark.parametrize(
    "content",
    [
        ENV.encode(),
        codecs.BOM_UTF8 + ENV.encode(),
        codecs.BOM_UTF16_LE + ENV.encode("utf-16-le"),
        ENV.replace("\n", "\r\n").encode(),
    ],
    ids=["utf-8", "bom", "powershell", "crlf"],
)
def test_every_way_windows_saves_the_file_is_read(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / ".env"
    path.write_bytes(content)
    cfg = read(path)
    assert (cfg.public_url, cfg.email_provider) == ("http://localhost:5174", "smtp")
    assert cfg.google_client_id and cfg.facebook_client_id


def test_the_shell_wins_over_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / ".env"
    path.write_text(ENV, encoding="utf-8")
    monkeypatch.setenv("PUBLIC_URL", "http://localhost:4000")
    monkeypatch.setenv("SMTP_HOST", "")  # an empty value is no value
    cfg = read(path)
    assert (cfg.public_url, cfg.smtp_host) == ("http://localhost:4000", "smtp.gmail.com")


@pytest.mark.parametrize(
    "changes",
    [
        {"smtp_user": "u"},
        {"smtp_password": "p"},
        {"email_from": "KPI Tree"},
        {"email_from": "KPI <kpi>"},
        {"email_from": "a@b.de\nBcc: c@d.de"},
    ],
)
def test_half_a_mail_service_stops_the_start(changes: dict[str, Any]) -> None:
    values = {"email_provider": "smtp", "email_from": "a@b.de", "smtp_host": "mail", **changes}
    with pytest.raises(ValidationError):
        auth_settings(**values)


# ---- the buttons, the way back and the line at the start --------------------------------------


@pytest.fixture
def site(api_cfg: Settings, tmp_path: Path) -> Site:
    """An application whose sign-in comes from a file, opened on port 5174."""
    path = tmp_path / ".env"
    path.write_text(ENV, encoding="utf-8")
    return Site(api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"}), read(path))


def test_the_file_brings_the_buttons_and_the_way_back(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    client = TestClient(site.app, base_url="http://localhost:5174", follow_redirects=False)
    listed = client.get(f"{API}/auth/providers").json()["providers"]
    assert [p["id"] for p in listed] == ["google", "facebook", "email_otp"]
    for provider in ("google", "facebook"):
        begun = client.get(f"{API}/auth/oauth/{provider}/start")
        query = parse_qs(urlsplit(begun.headers["location"]).query)
        assert query["redirect_uri"] == [
            f"http://localhost:5174/api/v1/auth/oauth/{provider}/callback"
        ]
    assert "PUBLIC_URL" not in caplog.text
    client.get(f"{API}/auth/oauth/google/start", headers={"host": "localhost:5173"})
    assert "open at localhost:5173" in caplog.text
    assert "PUBLIC_URL=http://localhost:5174" in caplog.text


def test_the_web_server_may_use_any_port_of_this_machine(site: Site) -> None:
    """``web/vite.config.ts`` passes the host on; another port in it is another site."""
    client = TestClient(site.app, base_url="http://localhost:5999")
    for origin, status in (("http://localhost:5999", 202), ("http://localhost:5998", 403)):
        answer = client.post(
            f"{API}/auth/otp/request", json={"email": ANN}, headers={"origin": origin}
        )
        assert answer.status_code == status


def test_the_start_says_in_one_line_what_is_set_up(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, "kpitree.auth"), TestClient(site.app):
        pass
    lines = [r.getMessage() for r in caplog.records if r.name == "kpitree.auth"]
    assert lines == [
        "Auth config: email=smtp (configured) | oauth=google,facebook | "
        "public_url=http://localhost:5174 | env=none"
    ]
    assert not any(secret in caplog.text for secret in SECRETS)


def test_the_start_warns_about_what_is_missing() -> None:
    line = summary(AuthSettings(_env_file=None))  # type: ignore[call-arg]
    assert "email=console (codes printed to terminal" in line
    assert "oauth=none (set GOOGLE_*/FACEBOOK_* in .env to enable)" in line


MAILING = {"email_provider": "smtp", "email_from": "a@b.de", "smtp_host": "mail"}
GMAIL = {
    **MAILING,
    "smtp_host": "smtp.gmail.com",
    "smtp_user": "a",
    "smtp_password": "abcd efgh ijkl mnop",
}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({**GMAIL}, None),
        ({**GMAIL, "smtp_port": 465}, None),
        ({**GMAIL, "smtp_password": "my own password"}, "App Password"),
        ({**GMAIL, "smtp_port": 465, "smtp_security": "starttls"}, "SMTP_SECURITY=ssl"),
        ({**GMAIL, "smtp_security": "ssl"}, "SMTP_SECURITY=starttls"),
        ({**MAILING}, "SMTP_USER and SMTP_PASSWORD are not set"),
        ({**GMAIL, "smtp_host": "smtp-mail.outlook.com"}, "Outlook.com"),
        ({**MAILING, "email_provider": "console"}, "EMAIL_PROVIDER is not set for a public"),
        ({**GMAIL, "auth_secret": None}, "AUTH_SECRET is not set for a public"),
        ({**GMAIL, "public_url": "http://192.168.0.5:5173"}, "https"),
        (
            {"email_provider": "resend", "email_from": "K <a@gmail.com>", "resend_api_key": "re"},
            "domain verified",
        ),
        ({**GMAIL, "google_client_id": "x"}, "GOOGLE_CLIENT_ID"),
        ({**GMAIL, "facebook_client_id": "x"}, "FACEBOOK_CLIENT_ID"),
    ],
)
def test_values_that_will_hardly_work_are_named(
    changes: dict[str, Any], expected: str | None
) -> None:
    usual = {"google_client_id": "1.apps.googleusercontent.com", "facebook_client_id": "1"}
    found = advice(auth_settings(**{**usual, **changes}))
    assert len(found) == (0 if expected is None else 1), found
    assert expected is None or expected in found[0]


# ---- mail ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Key and certificate of a mail server on 127.0.0.1."""
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(KEY.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(KEY, hashes.SHA256())
    )
    path = tmp_path_factory.mktemp("tls") / "server.pem"
    path.write_bytes(
        KEY.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + made.public_bytes(serialization.Encoding.PEM)
    )
    return path


class MailServer:
    """Speaks just enough SMTP on a real socket, for one connection."""

    def __init__(self, certificate: Path, security: str, refuse: dict[str, bytes]) -> None:
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(certificate)
        self.security, self.refuse = security, refuse
        self.seen: list[str] = []
        self.login, self.encrypted = "", False
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port: int = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        with suppress(OSError):
            connection, _ = self.listener.accept()
            connection.settimeout(10)
            self._talk(connection)

    def _talk(self, line: socket.socket) -> None:
        if self.security == "ssl":
            line = self.tls.wrap_socket(line, server_side=True)
        line.sendall(b"220 mail\r\n")
        file = line.makefile("rb")
        while text := file.readline().decode():
            verb = text.split()[0].upper()
            answer = self.refuse.get(verb, b"221 bye" if verb == "QUIT" else b"250 ok")
            if verb == "EHLO":
                offer = "AUTH PLAIN" if isinstance(line, ssl.SSLSocket) else "STARTTLS"
                answer = f"250-mail\r\n250 {offer}".encode()
            elif verb == "STARTTLS":
                line.sendall(b"220 go\r\n")
                line = self.tls.wrap_socket(line, server_side=True)
                file = line.makefile("rb")
                continue
            elif verb == "AUTH":
                self.login, self.encrypted = text.split()[2], isinstance(line, ssl.SSLSocket)
                answer = self.refuse.get(verb, b"235 welcome")
            elif verb == "DATA" and verb not in self.refuse:
                line.sendall(b"354 go on\r\n")
                while (part := file.readline().decode()) != ".\r\n":
                    self.seen.append(part.rstrip())
            line.sendall(answer + b"\r\n")
            if verb == "QUIT":
                line.close()
                return


@pytest.fixture
def mail(certificate: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Starts a mail server whose certificate is trusted, and gives a sender for it."""
    trusting = ssl.create_default_context(cafile=str(certificate))
    monkeypatch.setattr("ssl.create_default_context", lambda **_: trusting)
    started: list[MailServer] = []

    def start(
        security: str = "starttls", password: str = PASSWORD, **refuse: bytes
    ) -> tuple[MailServer, SMTPEmailSender]:
        server = MailServer(certificate, security, refuse)
        started.append(server)
        cfg = auth_settings(
            email_provider="smtp",
            email_from="KPI Tree <kpi@example.com>",
            smtp_host="127.0.0.1",
            smtp_port=server.port,
            smtp_user="kpi@example.com",
            smtp_password=password,
            smtp_security=security,
        )
        return server, SMTPEmailSender(cfg)

    yield start
    for server in started:
        server.listener.close()


@pytest.mark.parametrize("security", ["starttls", "ssl"])
def test_a_mail_goes_out_over_an_encrypted_line(mail: Any, security: str) -> None:
    server, sender = mail(security)
    sender.send_code(ANN, "123456", 10)
    server.thread.join(10)
    assert server.encrypted
    assert base64.b64decode(server.login) == f"\0kpi@example.com\0{PASSWORD}".encode()
    assert "Your code is 123456" in server.seen
    heads = {line.partition(":")[0] for line in server.seen}
    assert {"Subject", "From", "To", "Date", "Message-ID"} <= heads


@pytest.mark.parametrize(
    ("refuse", "expected"),
    [
        ({"AUTH": b"535 5.7.8 Username and Password not accepted"}, ["535 5.7.8", "App Password"]),
        ({"MAIL": b"553 5.7.1 kpi@example.com is not yours"}, ["553 5.7.1", "EMAIL_FROM"]),
        ({"RCPT": b"550 5.1.1 <ann@example.com> unknown"}, ["550 5.1.1", "<address>"]),
        ({"DATA": b"554 5.6.0 spam: 123456"}, ["554 5.6.0 spam: ***"]),
    ],
    ids=["password", "sender", "recipient", "content"],
)
def test_a_refusal_says_why_and_nothing_secret(
    mail: Any, refuse: dict[str, bytes], expected: list[str]
) -> None:
    _, sender = mail(**refuse)
    with pytest.raises(EmailNotSentError) as failed:
        sender.send_code(ANN, "123456", 10)
    text = str(failed.value)
    assert all(part in text for part in expected), text
    assert not any(part in text for part in ("123456", PASSWORD, ANN, "kpi@example.com")), text


def test_a_server_that_repeats_the_login_does_not_put_it_into_the_log(mail: Any) -> None:
    login = base64.b64encode(f"\0kpi@example.com\0{PASSWORD}".encode())
    _, sender = mail(AUTH=b"535 what is " + login + b" or " + PASSWORD.encode())
    with pytest.raises(EmailNotSentError, match=r"535 what is \*\*\* or \*\*\*"):
        sender.send_code(ANN, "123456", 10)


def test_a_copied_space_in_the_password_is_an_error_with_a_name(mail: Any) -> None:
    """It was an unexpected error (500) before."""
    _, sender = mail(password="open\N{NO-BREAK SPACE}sesame")
    with pytest.raises(EmailNotSentError, match="not ASCII") as failed:
        sender.send_code(ANN, "123456", 10)
    assert "sesame" not in str(failed.value)


def test_an_app_password_may_be_pasted_as_google_shows_it(monkeypatch: pytest.MonkeyPatch) -> None:
    used: list[Any] = []

    class Server:
        def __init__(self, host: str, port: int, **_: Any) -> None:
            used.append(port)

        def __enter__(self) -> Server:
            return self

        def __exit__(self, *_: object) -> None: ...

        def login(self, user: str, password: str) -> None:
            used.append(password)

        def send_message(self, message: Any) -> None: ...

    monkeypatch.setattr("smtplib.SMTP_SSL", Server)
    pasted = "abcd\N{NO-BREAK SPACE}efgh ijkl\N{NO-BREAK SPACE}mnop"
    cfg = auth_settings(**{**GMAIL, "smtp_port": 465, "smtp_password": pasted})
    SMTPEmailSender(cfg).send_code(ANN, "123456", 10)  # port 465 alone means SMTP_SSL
    assert used == [465, "abcdefghijklmnop"]


def test_resend_says_why_it_refused() -> None:
    def service(_: httpx.Request) -> httpx.Response:
        said = "You can only send testing emails to your own email address (me@example.com). re_key"
        return httpx.Response(403, json={"name": "validation_error", "message": said})

    cfg = auth_settings(
        email_provider="resend", email_from="onboarding@resend.dev", resend_api_key="re_key"
    )
    sender = ResendEmailSender(cfg, httpx.Client(transport=httpx.MockTransport(service)))
    with pytest.raises(EmailNotSentError, match="HTTP 403: You can only send") as failed:
        sender.send_code(ANN, "123456", 10)
    assert "me@example.com" not in str(failed.value) and "re_key" not in str(failed.value)


def test_a_failure_is_logged_with_its_reason_and_told_without_it(
    api_cfg: Settings, tmp_path: Path, mail: Any, caplog: pytest.LogCaptureFixture
) -> None:
    site = Site(api_cfg.model_copy(update={"app_state_db": tmp_path / "s.sqlite"}))
    _, site.auth.sender = mail(AUTH=b"535 5.7.8 not accepted")
    answer = site.browser().post(
        f"{API}/auth/register", json={"email": ANN, "password": "four words are enough"}
    )
    assert (answer.status_code, answer.json()["code"]) == (502, "email_not_sent")
    assert "mail service" in answer.json()["message"] and "535" not in answer.text
    assert "535 5.7.8 not accepted" in caplog.text and PASSWORD not in caplog.text


def test_the_console_shows_the_code_in_a_frame(capsys: pytest.CaptureFixture[str]) -> None:
    ConsoleEmailSender().send_code(ANN, "012345", 10, "register_verify")
    lines = [line.strip() for line in capsys.readouterr().err.splitlines()]
    assert lines.count("=" * 64) == 2
    assert "CODE:     012345" in lines and f"To:       {ANN}" in lines
    assert "Purpose:  Confirm your e-mail address (register_verify)" in lines


# ---- the command -----------------------------------------------------------------------------


def run_check(env: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_auth_config.py"), *arguments],
        cwd=env.parent,
        env={**os.environ, "KPITREE_ENV_FILE": str(env), "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


def test_the_command_tells_what_is_set_and_no_secret(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(ENV, encoding="utf-8")
    done = run_check(path)
    assert done.returncode == 0, done.stderr
    for part in (
        "http://localhost:5174/api/v1/auth/oauth/google/callback",
        "http://localhost:5174/api/v1/auth/oauth/facebook/callback",
        "smtp smtp.gmail.com:587 (starttls)",
        "AUTH_SECRET has 32 characters",
    ):
        assert part in done.stdout
    assert "[warn]" not in done.stdout
    assert not any(secret in done.stdout + done.stderr for secret in SECRETS)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("AUTH_SECRET=short-one\n", "AUTH_SECRET needs at least 32 characters"),
        ("GOOGLE_CLIENT_ID=a\n", "set both GOOGLE_CLIENT_ID"),
        ("EMAIL_PROVIDER=gmail\n", "EMAIL_PROVIDER: Input should be"),
        ("PUBLIC_URL=localhost:5173\n", "PUBLIC_URL must look like"),
    ],
)
def test_the_command_names_a_wrong_value(tmp_path: Path, content: str, expected: str) -> None:
    path = tmp_path / ".env"
    path.write_text(content, encoding="utf-8")
    done = run_check(path)
    assert done.returncode == 1
    assert expected in done.stdout and "short-one" not in done.stdout + done.stderr
    assert "Traceback" not in done.stderr


def test_the_command_finds_a_file_with_the_wrong_name(tmp_path: Path) -> None:
    (tmp_path / ".env.txt").write_text(ENV, encoding="utf-8")
    done = run_check(tmp_path / ".env", "--send-test-email", ANN)
    assert "there is no .env" in done.stdout and ".env.txt is not read" in done.stdout
    assert "console sends nothing" in done.stdout and done.returncode == 1


def test_the_command_sends_a_real_message(mail: Any, capsys: pytest.CaptureFixture[str]) -> None:
    server, sender = mail("ssl")
    assert check.send_test(sender._cfg, ANN)
    server.thread.join(10)
    assert "Subject: Test message of the KPI Tree" in server.seen
    assert "took the message" in capsys.readouterr().out
    _, sender = mail(AUTH=b"535 5.7.8 not accepted")
    assert not check.send_test(sender._cfg, ANN)
    assert "535 5.7.8 not accepted" in capsys.readouterr().out
