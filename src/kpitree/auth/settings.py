"""Settings of the sign-in, read from the environment or ``.env`` (see ``.env.example``).

They are apart from :class:`kpitree.common.settings.Settings`, so the process that reads an
uploaded file never loads a secret.
"""

from __future__ import annotations

from email.utils import parseaddr
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from kpitree.common.env_file import ENV_ENCODING, ENV_FILE

MIN_SECRET = 32
_LOCAL = ("localhost", "127.0.0.1", "::1")


class AuthSettings(BaseSettings):
    """Who may sign in and how. The variables have no prefix."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding=ENV_ENCODING,
        extra="ignore",
        frozen=True,
        env_ignore_empty=True,
        hide_input_in_errors=True,  # a mistake in one value must not print the secrets
    )

    # Where people open the application; the providers send them back there.
    public_url: str = "http://localhost:5173"
    # Signs access tokens and hashes codes. Without it a new one is made at every start.
    auth_secret: SecretStr | None = None
    auth_cookie_secure: bool = True

    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    facebook_client_id: str | None = None
    facebook_client_secret: SecretStr | None = None

    email_provider: Literal["console", "smtp", "resend"] = "console"
    email_from: str | None = None
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: Literal["starttls", "ssl", "none"] | None = None  # by the port
    resend_api_key: SecretStr | None = None
    email_outbox_file: Path | None = None  # tests only: the console sender also writes codes here

    # One code of a kind per address and per network address (IP) in this time, and so many codes of
    # all kinds in an hour.
    otp_resend_seconds: int = Field(default=60, ge=0)
    otp_max_per_hour: int = Field(default=5, ge=1)
    otp_ip_resend_seconds: int = Field(default=60, ge=0)
    otp_ip_max_per_hour: int = Field(default=5, ge=1)
    # Wrong passwords in 15 minutes, per address and per network address.
    login_max_failures: int = Field(default=10, ge=1)
    login_ip_max_failures: int = Field(default=50, ge=1)

    @field_validator("public_url")
    @classmethod
    def _origin(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path.strip("/"):
            raise ValueError("PUBLIC_URL must look like https://kpi.example.com, without a path")
        return f"{parts.scheme}://{parts.netloc}".lower()

    @field_validator("email_from")
    @classmethod
    def _sender(cls, value: str | None) -> str | None:
        if value is not None:
            name, _, domain = parseaddr(value)[1].rpartition("@")
            if not name or not domain or not value.isprintable():
                raise ValueError("EMAIL_FROM must be an address: kpi@example.com or KPI <kpi@...>")
        return value

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.auth_secret and len(self.auth_secret.get_secret_value()) < MIN_SECRET:
            raise ValueError(f"AUTH_SECRET needs at least {MIN_SECRET} characters")
        for name in ("google", "facebook"):
            pair = (getattr(self, f"{name}_client_id"), getattr(self, f"{name}_client_secret"))
            if any(pair) and not all(pair):
                raise ValueError(f"set both {name.upper()}_CLIENT_ID and _CLIENT_SECRET, or none")
        if self.email_provider != "console" and not self.email_from:
            raise ValueError("EMAIL_PROVIDER needs EMAIL_FROM")
        if self.email_provider == "smtp" and not self.smtp_host:
            raise ValueError("EMAIL_PROVIDER=smtp needs SMTP_HOST")
        if self.email_provider == "smtp" and bool(self.smtp_user) != bool(self.smtp_password):
            raise ValueError("set both SMTP_USER and SMTP_PASSWORD, or none")
        if self.email_provider == "resend" and not self.resend_api_key:
            raise ValueError("EMAIL_PROVIDER=resend needs RESEND_API_KEY")
        return self

    @property
    def is_local(self) -> bool:
        """Whether the application is opened on this machine only."""
        return urlsplit(self.public_url).hostname in _LOCAL

    @property
    def smtp_tls(self) -> Literal["starttls", "ssl", "none"]:
        """``SMTP_SECURITY``, or what the port stands for: 465 is encrypted from the first byte."""
        return self.smtp_security or ("ssl" if self.smtp_port == 465 else "starttls")

    def callback_url(self, provider: str) -> str:
        """Where a provider sends the browser back to; it has to be registered there exactly."""
        return f"{self.public_url}/api/v1/auth/oauth/{provider}/callback"
