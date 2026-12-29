"""How a one-time code reaches its owner: SMTP, Resend, or the log of the server."""

from __future__ import annotations

import json
import logging
import smtplib
import ssl
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Literal, Protocol

import httpx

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
    """The mail service refused the message or did not answer."""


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
    """Writes the code to the log: for local use, where the reader of the log is the user.

    Args:
        outbox: Tests only: a file that gets every code as a line of JSON.
    """

    delivery: Literal["email", "console"] = "console"

    def __init__(self, outbox: Path | None = None) -> None:
        self._outbox = outbox

    def send_code(self, to: str, code: str, minutes: int, mail: Mail = "otp_login") -> None:
        """Log the code."""
        log.warning("%s code for %s: %s (valid for %d minutes)", mail, to, code, minutes)
        if self._outbox is not None:
            at = datetime.now(UTC).isoformat()
            line = json.dumps({"to": to, "code": code, "mail": mail, "at": at})
            self._outbox.parent.mkdir(parents=True, exist_ok=True)
            with self._outbox.open("a", encoding="utf-8", newline="\n") as file:
                file.write(line + "\n")


class SMTPEmailSender:
    """Any mail server."""

    delivery: Literal["email", "console"] = "email"

    def __init__(self, cfg: AuthSettings) -> None:
        self._cfg = cfg

    def send_code(self, to: str, code: str, minutes: int, mail: Mail = "otp_login") -> None:
        """Send over SMTP; the certificate of the server is checked."""
        cfg = self._cfg
        message = EmailMessage()
        message["Subject"] = _TEXTS[mail][0]
        message["From"] = cfg.email_from
        message["To"] = to
        message.set_content(body_text(code, minutes, mail))
        tls = ssl.create_default_context()
        host = cfg.smtp_host or ""
        try:
            with (
                smtplib.SMTP_SSL(host, cfg.smtp_port, timeout=_TIMEOUT, context=tls)
                if cfg.smtp_security == "ssl"
                else smtplib.SMTP(host, cfg.smtp_port, timeout=_TIMEOUT)
            ) as server:
                if cfg.smtp_security == "starttls":
                    server.starttls(context=tls)
                if cfg.smtp_user and cfg.smtp_password:
                    server.login(cfg.smtp_user, cfg.smtp_password.get_secret_value())
                server.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            raise EmailNotSentError(type(exc).__name__) from exc


class ResendEmailSender:
    """The HTTP interface of Resend."""

    delivery: Literal["email", "console"] = "email"

    def __init__(self, cfg: AuthSettings, http: httpx.Client) -> None:
        self._from = cfg.email_from
        self._key = cfg.resend_api_key.get_secret_value() if cfg.resend_api_key else ""
        self._http = http

    def send_code(self, to: str, code: str, minutes: int, mail: Mail = "otp_login") -> None:
        """Send with one request."""
        try:
            response = self._http.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {self._key}"},
                json={
                    "from": self._from,
                    "to": [to],
                    "subject": _TEXTS[mail][0],
                    "text": body_text(code, minutes, mail),
                },
            )
        except httpx.HTTPError as exc:
            raise EmailNotSentError(type(exc).__name__) from exc
        if response.status_code >= 300:
            raise EmailNotSentError(f"HTTP {response.status_code}")


def make_sender(cfg: AuthSettings, http: httpx.Client) -> EmailSender:
    """The sender that ``EMAIL_PROVIDER`` names."""
    if cfg.email_provider == "smtp":
        return SMTPEmailSender(cfg)
    if cfg.email_provider == "resend":
        return ResendEmailSender(cfg, http)
    return ConsoleEmailSender(cfg.email_outbox_file)
