"""Checks the sign-in settings of ``.env`` and, if asked, sends a real test message.

``uv run python scripts/check_auth_config.py [--send-test-email you@example.com]``
"""

from __future__ import annotations

from typing import Annotated

import httpx
import typer
from pydantic import ValidationError

from kpitree.auth.diagnose import advice, env_state
from kpitree.auth.email import EmailNotSentError, MailSender, make_sender
from kpitree.auth.settings import AuthSettings
from kpitree.common.env_file import ENV_FILE

_CONSOLES = {
    "google": ("Google", "Authorized redirect URI"),
    "facebook": ("Facebook", "Valid OAuth Redirect URI"),
}


def _say(mark: str, text: str) -> None:
    typer.echo(f"[{mark}]".ljust(8) + text)


def _look_nearby() -> None:
    """The file is missing: is it there under a name that nobody reads?"""
    if ENV_FILE is None or ENV_FILE.is_file():
        return
    _say("warn", "there is no .env, so every setting has its default. Copy .env.example to .env")
    root = ENV_FILE.parent
    for other in (root / ".env.txt", root / "env", root / "web" / ".env"):
        if other.is_file():
            _say("warn", f"{other} is not read: move it to {ENV_FILE}")


def report(cfg: AuthSettings) -> None:
    """What is set, without a secret."""
    if cfg.auth_secret:
        _say("ok", f"AUTH_SECRET has {len(cfg.auth_secret.get_secret_value())} characters")
    else:
        _say("note", "AUTH_SECRET is not set: codes that wait are lost when the API restarts")
    _say("ok", f"PUBLIC_URL is {cfg.public_url}: open the application at exactly this address")
    for name, (label, field) in _CONSOLES.items():
        there = getattr(cfg, f"{name}_client_id") is not None
        _say("ok" if there else "off", f"{label}: {'button shown' if there else 'no button'}")
        typer.echo(f"        {field}: {cfg.callback_url(name)}")
    if cfg.email_provider == "console":
        _say("off", "E-mail: console. Codes are printed where the API runs, nothing is sent")
    elif cfg.email_provider == "smtp":
        login = "with a password" if cfg.smtp_password else "without a password"
        _say(
            "ok",
            f"E-mail: smtp {cfg.smtp_host}:{cfg.smtp_port} ({cfg.smtp_tls}), {login}, "
            f"from {cfg.email_from}",
        )
    else:
        _say("ok", f"E-mail: resend, from {cfg.email_from}")
    for line in advice(cfg):
        _say("warn", line)


def send_test(cfg: AuthSettings, to: str, transport: httpx.BaseTransport | None = None) -> bool:
    """Send a message through the configured service and say what happened."""
    with httpx.Client(timeout=10, transport=transport) as http:
        sender = make_sender(cfg, http)
        if not isinstance(sender, MailSender):
            _say("error", "EMAIL_PROVIDER=console sends nothing: set smtp or resend")
            return False
        try:
            sender.deliver(
                to,
                "Test message of the KPI Tree",
                "The mail settings of the KPI Tree work: codes will arrive at this address.\n",
            )
        except EmailNotSentError as exc:
            _say("error", f"the message was not sent: {exc}")
            return False
    _say("ok", f"the mail service took the message for {to}. Look into the spam folder too")
    return True


def main(
    send_test_email: Annotated[
        str | None, typer.Option(help="Send a real test message to this address.")
    ] = None,
) -> None:
    """Check the sign-in settings. Prints no secret; ends with 1 if something is wrong."""
    typer.echo(f"Settings file: {env_state()}")
    _look_nearby()
    try:
        cfg = AuthSettings()
    except ValidationError as exc:
        for error in exc.errors(include_url=False, include_context=False, include_input=False):
            where = ".".join(str(part) for part in error["loc"]).upper()
            text = error["msg"].removeprefix("Value error, ")
            _say("error", f"{where}: {text}" if where else text)
        raise typer.Exit(1) from None
    except UnicodeDecodeError:
        _say("error", ".env is not UTF-8: save it again with this encoding")
        raise typer.Exit(1) from None
    report(cfg)
    if send_test_email is not None and not send_test(cfg, send_test_email):
        raise typer.Exit(1)
