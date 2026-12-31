"""What the sign-in is set up for, in words: one line at the start of the API and advice for values
that are allowed but will hardly work. Nothing here holds a secret."""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from kpitree.auth.settings import AuthSettings
from kpitree.common.env_file import ENV_FILE

log = logging.getLogger("kpitree.auth")
GMAIL = frozenset({"smtp.gmail.com", "smtp.googlemail.com"})
_OUTLOOK = frozenset({"smtp-mail.outlook.com", "smtp.live.com"})
_FREE_MAIL = ("@gmail.com", "@outlook.com", "@hotmail.com", "@ukr.net", "@yahoo.com", "@icloud.com")


def env_state() -> str:
    """Which ``.env`` was looked for, and whether it is there."""
    if ENV_FILE is None:
        return "none"
    return str(ENV_FILE) if ENV_FILE.is_file() else f"{ENV_FILE} (not found)"


def oauth_ready(cfg: AuthSettings) -> list[str]:
    """The providers whose button is shown."""
    return [name for name in ("google", "facebook") if getattr(cfg, f"{name}_client_id")]


def summary(cfg: AuthSettings) -> str:
    """One line for the log."""
    console = cfg.email_provider == "console"
    mail = "codes printed to terminal, no e-mail is sent" if console else "configured"
    oauth = ",".join(oauth_ready(cfg)) or "none (set GOOGLE_*/FACEBOOK_* in .env to enable)"
    return (
        f"Auth config: email={cfg.email_provider} ({mail}) | oauth={oauth} | "
        f"public_url={cfg.public_url} | env={env_state()}"
    )


def advice(cfg: AuthSettings) -> list[str]:
    """What will probably not work, one sentence each."""
    found = []
    if not cfg.is_local:
        if cfg.auth_secret is None:
            found.append("AUTH_SECRET is not set for a public address, see .env.example")
        if cfg.email_provider == "console":
            found.append("EMAIL_PROVIDER is not set for a public address, see .env.example")
        if cfg.auth_cookie_secure and urlsplit(cfg.public_url).scheme == "http":
            found.append(
                "browsers drop the cookies of the sign-in on an http PUBLIC_URL that is not "
                "localhost: use https"
            )
    if cfg.email_provider == "smtp":
        host = (cfg.smtp_host or "").lower()
        usual = {465: "ssl", 587: "starttls"}.get(cfg.smtp_port)
        if usual and cfg.smtp_tls != usual:
            found.append(
                f"port {cfg.smtp_port} usually needs SMTP_SECURITY={usual}, not {cfg.smtp_tls}"
            )
        if cfg.smtp_password is None:
            found.append("SMTP_USER and SMTP_PASSWORD are not set: most servers refuse that")
        elif host in GMAIL and len("".join(cfg.smtp_password.get_secret_value().split())) != 16:
            found.append(
                "Gmail wants an App Password of 16 letters, not the password of the account: "
                "https://myaccount.google.com/apppasswords"
            )
        if host in _OUTLOOK:
            found.append("personal Outlook.com mailboxes refuse passwords over SMTP: use another")
    if cfg.email_provider == "resend" and (cfg.email_from or "").rstrip("> ").endswith(_FREE_MAIL):
        found.append(
            "Resend sends only from a domain verified there, or from onboarding@resend.dev to the "
            "address of your own Resend account"
        )
    if cfg.google_client_id and not cfg.google_client_id.endswith(".apps.googleusercontent.com"):
        found.append("GOOGLE_CLIENT_ID usually ends with .apps.googleusercontent.com")
    if cfg.facebook_client_id and not cfg.facebook_client_id.isdigit():
        found.append("FACEBOOK_CLIENT_ID is the App ID, which has digits only")
    return found


def log_configuration(cfg: AuthSettings) -> None:
    """Write it at the start; as a warning while codes or buttons are missing."""
    complete = cfg.email_provider != "console" and bool(oauth_ready(cfg))
    log.log(logging.INFO if complete else logging.WARNING, "%s", summary(cfg))
    for line in advice(cfg):
        log.warning("Auth config: %s", line)
