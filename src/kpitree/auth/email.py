"""How a one-time code reaches its owner: SMTP, Resend, or the log of the server."""

from __future__ import annotations

import base64
import json
import logging
import re
import smtplib
import socket
import ssl
import sys
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import localtime, make_msgid, parseaddr
from pathlib import Path
from typing import Literal, Protocol

import httpx

from kpitree.auth.diagnose import GMAIL
from kpitree.auth.settings import AuthSettings

log = logging.getLogger("kpitree.auth")
RESEND_URL = "https://api.resend.com/emails"
_TIMEOUT = 10.0
Mail = Literal["otp_login", "register_verify", "register_known", "password_reset"]
# Subject, and what the code does. Whoever is asked for a code by somebody else reads it here.
_TEXTS: dict[Mail, tuple[str, str]] = {
    "otp_login": ("Your sign-in code", "It signs in to your account.\n"),
    "register_verify": (
        "Confirm your e-mail address",
        "It confirms this address and creates your account.\n",
    ),
    "register_known": (
        "Confirm your new password",
        "There is already an account with this address. The code signs in to it and replaces its\n"
        "password with the one just typed. All devices are signed out.\n",
    ),
    "password_reset": (
        "Reset your password",
        "It sets a new password for your account. All devices are signed out.\n",
    ),
}


class EmailNotSentError(Exception):
    """The mail service refused the message or did not answer. The text says why, for the log and
    the command line; it holds no secret, no code and no address."""


_ADDRESS = re.compile(r"[^\s<>\"'(),;:]+@[^\s<>\"'(),;:]+")
# The first type that fits says what to look at.
_HINTS: tuple[tuple[type[Exception], str], ...] = (
    (
        smtplib.SMTPAuthenticationError,
        "check SMTP_USER and SMTP_PASSWORD; Gmail needs an App Password",
    ),
    (smtplib.SMTPSenderRefused, "check EMAIL_FROM, SMTP_USER and SMTP_PASSWORD"),
    (smtplib.SMTPNotSupportedError, "check SMTP_PORT and SMTP_SECURITY"),
    (
        smtplib.SMTPServerDisconnected,
        "check SMTP_PORT and SMTP_SECURITY: 587 is starttls, 465 is ssl",
    ),
    (socket.gaierror, "SMTP_HOST was not found"),
    (ssl.SSLCertVerificationError, "the certificate of the mail server is not trusted here"),
    (ssl.SSLError, "check SMTP_PORT and SMTP_SECURITY: 587 is starttls, 465 is ssl"),
    (TimeoutError, "check SMTP_HOST and SMTP_PORT; a firewall may block the port"),
    (ConnectionError, "check SMTP_HOST and SMTP_PORT"),
)


def _safe(text: str, *secrets: str) -> str:
    """What a mail service said, on one line, without our secrets and without addresses."""
    for secret in filter(None, secrets):
        text = text.replace(secret, "***")
    return " ".join(_ADDRESS.sub("<address>", text).split())[:300]


def _smtp_trouble(exc: Exception, user: str, password: str) -> str:
    """Why SMTP failed: the kind of error, the answer of the server and what to look at."""
    if isinstance(exc, UnicodeError):  # its text would quote the password
        return "SMTP_USER or SMTP_PASSWORD holds a character that is not ASCII; type it again"
    said: object = exc
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        said = next(iter(exc.recipients.values()), "")
    elif isinstance(exc, smtplib.SMTPResponseException):
        said = (exc.smtp_code, exc.smtp_error)
    if isinstance(said, tuple):
        said = " ".join(
            p.decode("utf-8", "replace") if isinstance(p, bytes) else str(p) for p in said
        )
    encoded = (base64.b64encode(t.encode()).decode() for t in (password, f"\0{user}\0{password}"))
    text = f"{type(exc).__name__}: {_safe(str(said), *encoded, password)}"
    hint = next((hint for kind, hint in _HINTS if isinstance(exc, kind)), None)
    return f"{text} ({hint})" if hint else text


def body_text(code: str, minutes: int, mail: Mail = "otp_login") -> str:
    """The message; it never says who asked for the code."""
    return (
        f"Your code is {code}\n\n{_TEXTS[mail][1]}"
        f"It works once, for {minutes} minutes. Type it in the window where you asked for it.\n"
        "Nobody will ever ask you for this code. If you did not ask for it, do nothing.\n"
    )


class EmailSender(Protocol):
    """Sends one code to one address."""

    delivery: Literal["email", "console"]

    def send_code(self, to: str, code: str, minutes: int, mail: Mail = "otp_login") -> None:
        """Send ``code``; ``mail`` says what it is for.

        Raises:
            EmailNotSentError: if it did not leave.
        """


class ConsoleEmailSender:
    """Writes the code to the log, and in a frame to the terminal: for local use, where the reader
    of both is the user.

    Args:
        outbox: Tests only: a file that gets every code as a line of JSON.
    """

    delivery: Literal["email", "console"] = "console"

    def __init__(self, outbox: Path | None = None) -> None:
        self._outbox = outbox

    def send_code(self, to: str, code: str, minutes: int, mail: Mail = "otp_login") -> None:
        """Log and print the code."""
        log.warning("%s code for %s: %s (valid for %d minutes)", mail, to, code, minutes)
        line = "=" * 64
        # In one piece, so nothing that is written at the same time gets into the frame.
        sys.stderr.write(
            f"\n{line}\n"
            f"  To:       {to}\n"
            f"  Purpose:  {_TEXTS[mail][0]} ({mail})\n"
            f"  CODE:     {code}\n"
            f"  Valid for {minutes} minutes. No e-mail was sent: EMAIL_PROVIDER=console.\n"
            f"{line}\n\n"
        )
        sys.stderr.flush()
        if self._outbox is not None:
            at = datetime.now(UTC).isoformat()
            line = json.dumps({"to": to, "code": code, "mail": mail, "at": at})
            self._outbox.parent.mkdir(parents=True, exist_ok=True)
            with self._outbox.open("a", encoding="utf-8", newline="\n") as file:
                file.write(line + "\n")


class MailSender:
    """A sender that really sends."""

    delivery: Literal["email", "console"] = "email"

    def deliver(self, to: str, subject: str, text: str) -> None:
        """Send one message.

        Raises:
            EmailNotSentError: if it did not leave.
        """
        raise NotImplementedError

    def send_code(self, to: str, code: str, minutes: int, mail: Mail = "otp_login") -> None:
        """Send the message with the code."""
        try:
            self.deliver(to, _TEXTS[mail][0], body_text(code, minutes, mail))
        except EmailNotSentError as exc:  # a server may quote what it refused
            raise EmailNotSentError(str(exc).replace(code, "***")) from exc


class SMTPEmailSender(MailSender):
    """Any mail server."""

    def __init__(self, cfg: AuthSettings) -> None:
        self._cfg = cfg

    def deliver(self, to: str, subject: str, text: str) -> None:
        """Send over SMTP; the certificate of the server is checked."""
        cfg = self._cfg
        host, sender = cfg.smtp_host or "", cfg.email_from or ""
        user = cfg.smtp_user or ""
        password = cfg.smtp_password.get_secret_value() if cfg.smtp_password else ""
        if host.lower() in GMAIL:
            # Google shows an App Password in four groups; the copied spaces may even be no ASCII.
            password = "".join(password.split())
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = sender
        message["To"] = to
        message["Date"] = localtime()
        message["Message-ID"] = make_msgid(domain=parseaddr(sender)[1].rpartition("@")[2])
        message.set_content(text)
        tls = ssl.create_default_context()
        try:
            with (
                smtplib.SMTP_SSL(host, cfg.smtp_port, timeout=_TIMEOUT, context=tls)
                if cfg.smtp_tls == "ssl"
                else smtplib.SMTP(host, cfg.smtp_port, timeout=_TIMEOUT)
            ) as server:
                if cfg.smtp_tls == "starttls":
                    server.starttls(context=tls)
                if user:
                    server.login(user, password)
                server.send_message(message)
        except (OSError, smtplib.SMTPException, UnicodeError) as exc:
            raise EmailNotSentError(_smtp_trouble(exc, user, password)) from exc


class ResendEmailSender(MailSender):
    """The HTTP interface of Resend."""

    def __init__(self, cfg: AuthSettings, http: httpx.Client) -> None:
        self._from = cfg.email_from
        self._key = cfg.resend_api_key.get_secret_value() if cfg.resend_api_key else ""
        self._http = http

    def deliver(self, to: str, subject: str, text: str) -> None:
        """Send with one request."""
        try:
            response = self._http.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {self._key}"},
                json={"from": self._from, "to": [to], "subject": subject, "text": text},
            )
        except httpx.HTTPError as exc:
            raise EmailNotSentError(f"{type(exc).__name__}: Resend did not answer") from exc
        except UnicodeError as exc:
            raise EmailNotSentError("RESEND_API_KEY holds a character that is not ASCII") from exc
        if response.status_code >= 300:
            try:
                said = str(response.json()["message"])
            except (ValueError, KeyError, TypeError):
                said = "no reason given"
            raise EmailNotSentError(f"HTTP {response.status_code}: {_safe(said, self._key)}")


def make_sender(cfg: AuthSettings, http: httpx.Client) -> EmailSender:
    """The sender that ``EMAIL_PROVIDER`` names."""
    if cfg.email_provider == "smtp":
        return SMTPEmailSender(cfg)
    if cfg.email_provider == "resend":
        return ResendEmailSender(cfg, http)
    return ConsoleEmailSender(cfg.email_outbox_file)
