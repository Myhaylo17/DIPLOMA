"""The sign-in as the API uses it: codes, providers, sessions (ADR-0028)."""

from __future__ import annotations

import hmac
import logging
import math
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from email_validator import EmailNotValidError, validate_email

from kpitree.auth.crypto import Keys, new_token, token_hash
from kpitree.auth.email import EmailNotSentError, EmailSender, make_sender
from kpitree.auth.errors import AuthError
from kpitree.auth.oauth import ProviderError, make_providers
from kpitree.auth.settings import AuthSettings
from kpitree.auth.store import AuthStore, OtpLimits, User

log = logging.getLogger("kpitree.auth")
CODE_LENGTH = 6
CODE_LIFE = timedelta(minutes=10)
MAX_ATTEMPTS = 5
ACCESS_LIFE = timedelta(minutes=15)
SESSION_LIFE = timedelta(days=30)
OAUTH_LIFE = timedelta(minutes=10)
GRACE = timedelta(seconds=60)
LOST = timedelta(days=1)  # so long a replaced token works if the new one never arrived
_MAX_NEXT = 2000
_EXPIRED = "This code cannot be used any more. Ask for a new one."


@dataclass(frozen=True)
class Tokens:
    """What the cookies hold. ``refresh`` is ``None`` when the one the client has stays."""

    access: str
    refresh: str | None


@dataclass(frozen=True)
class Visit:
    """Who a request comes from. ``tokens`` are to be set; ``stale``: the cookies are worthless."""

    user: User | None = None
    session_id: str | None = None
    tokens: Tokens | None = None
    stale: bool = False


def safe_next(text: str | None) -> str:
    """A path of the application to return to; ``/`` for anything else."""
    if not text or len(text) > _MAX_NEXT or not text.isprintable() or "\\" in text:
        return "/"
    if not text.startswith("/") or text.startswith(("//", "/api/")):
        return "/"
    return text


def with_error(path: str, code: str) -> str:
    """``path`` with ``auth_error=<code>`` in its query."""
    parts = urlsplit(path)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "auth_error"]
    return urlunsplit(("", "", parts.path, urlencode([*query, ("auth_error", code)]), ""))


class AuthService:
    """Sign-in for one application.

    Args:
        cfg: Settings.
        state_db: The state file.
        transport: Tests only: answers in place of the providers.
        clock: Tests only: the time.
    """

    def __init__(
        self,
        cfg: AuthSettings,
        state_db: Path,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.cfg = cfg
        self.store = AuthStore(state_db)
        self._now = clock
        self._http = httpx.Client(timeout=10, transport=transport, follow_redirects=False)
        # It logs every address it asks, and the ones of Facebook hold the secret of the client.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        self.sender: EmailSender = make_sender(cfg, self._http)
        self.providers = make_providers(cfg, self._http)
        self._keys = Keys(cfg.auth_secret.get_secret_value() if cfg.auth_secret else None)
        if not cfg.is_local:
            for missing, name in (
                (cfg.auth_secret is None, "AUTH_SECRET"),
                (cfg.email_provider == "console", "EMAIL_PROVIDER"),
            ):
                if missing:
                    log.warning("%s is not set for a public address, see .env.example", name)

    def close(self) -> None:
        """Close the connections to the providers."""
        self._http.close()

    # ---- one-time codes ----

    @staticmethod
    def _address(text: str) -> str:
        try:
            found = validate_email(text.strip(), check_deliverability=False, allow_smtputf8=False)
        except EmailNotValidError as exc:
            raise AuthError("invalid_email", "This is not an e-mail address.") from exc
        return found.normalized.lower()

    def request_code(self, email: str, ip: str, earlier: str | None) -> tuple[str, str]:
        """Send a code; returns the address as it is stored, and the id of the code.

        The id goes back to the browser that asked, and only there the code can be tried. So
        nobody else can use up its attempts, or replace it by asking for another one.

        Args:
            email: Where to send it.
            ip: Who asks.
            earlier: The id of the code this browser asked for before; it ends.

        Raises:
            AuthError: ``invalid_email``, ``otp_rate_limited`` or ``email_not_sent``.
        """
        cfg, now = self.cfg, self._now()
        address = self._address(email)
        code = f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"
        code_id = new_token()
        wait = self.store.add_code(
            code_id=code_id,
            earlier=earlier,
            email=address,
            code_hash=self._keys.digest("otp", address, code),
            ip_hash=self._keys.digest("ip", ip),
            now=now,
            life=CODE_LIFE,
            by_email=OtpLimits(timedelta(seconds=cfg.otp_resend_seconds), cfg.otp_max_per_hour),
            by_ip=OtpLimits(timedelta(seconds=cfg.otp_ip_resend_seconds), cfg.otp_ip_max_per_hour),
        )
        if wait is not None:
            seconds = math.ceil(wait.total_seconds())
            raise AuthError(
                "otp_rate_limited",
                "Too many codes were asked for. Wait a little and try again.",
                retry_after=seconds,
            )
        try:
            self.sender.send_code(address, code, int(CODE_LIFE.total_seconds() // 60))
        except EmailNotSentError as exc:
            log.error("a sign-in code was not sent: %s", exc)
            self.store.drop_code(code_id, now)
            raise AuthError(
                "email_not_sent", "The code could not be sent. Try again in a minute."
            ) from exc
        return address, code_id

    def verify_code(self, email: str, code: str, code_id: str | None) -> User:
        """The user whose code this is; creates the account at the first sign-in.

        Raises:
            AuthError: ``invalid_email``, ``invalid_code`` or ``code_expired``.
        """
        address = self._address(email)
        digest = self._keys.digest("otp", address, code)
        result = self.store.check_code(code_id or "", address, digest, self._now(), MAX_ATTEMPTS)
        if result.user is not None:
            return result.user
        if result.attempts_left is None:
            raise AuthError("code_expired", _EXPIRED)
        raise AuthError(
            "invalid_code",
            "This code is wrong. Check the message.",
            attempts_left=result.attempts_left,
        )

    # ---- providers ----

    def _redirect_uri(self, provider: str) -> str:
        return f"{self.cfg.public_url}/api/v1/auth/oauth/{provider}/callback"

    def start_oauth(self, provider: str, next_path: str | None) -> tuple[str, str]:
        """Where to send the browser, and the cookie that has to come back with it.

        Raises:
            AuthError: ``unknown_provider``.
        """
        client = self.providers.get(provider)
        if client is None:
            raise AuthError("unknown_provider", "This way to sign in is not set up.")
        state, verifier, nonce = new_token(), new_token(), new_token()
        url = client.start_url(
            state=state, verifier=verifier, nonce=nonce, redirect_uri=self._redirect_uri(provider)
        )
        claims = {
            "provider": provider,
            "state": state,
            "verifier": verifier,
            "nonce": nonce,
            "next": safe_next(next_path),
        }
        return url, self._keys.sign("oauth", claims, self._now(), OAUTH_LIFE)

    def finish_oauth(
        self, provider: str, cookie: str | None, state: str, code: str, error: str
    ) -> tuple[User | None, str]:
        """The user who signed in and the page to return to; without a user the page has
        ``auth_error`` in its address."""
        claims = self._keys.read("oauth", cookie, self._now())
        if claims is None or claims["provider"] != provider or provider not in self.providers:
            return None, with_error("/", "sign_in_expired")
        back = str(claims["next"])
        # The state ties the answer to the browser that asked; a link sent by somebody else fails.
        if not hmac.compare_digest(str(claims["state"]).encode(), state.encode()):
            return None, with_error(back, "sign_in_expired")
        if error or not code:
            known = error == "access_denied"
            return None, with_error(back, "access_denied" if known else "provider_error")
        try:
            who = self.providers[provider].identity(
                code=code,
                verifier=str(claims["verifier"]),
                nonce=str(claims["nonce"]),
                redirect_uri=self._redirect_uri(provider),
            )
        except ProviderError as exc:
            log.warning("sign-in with %s failed: %s", provider, exc)
            return None, with_error(back, "provider_error")
        return self.store.user_of(who, self._now()), back

    # ---- sessions ----

    def _access(self, user: User, session_id: str, came_with: str | None = None) -> str:
        """``came_with`` is the refresh token sent in the same answer: a browser that shows this
        access token has got that one too."""
        claims = {"sub": user.id, "sid": session_id}
        if came_with is not None:
            claims["new"] = token_hash(came_with)
        return self._keys.sign("access", claims, self._now(), ACCESS_LIFE)

    def sign_in(self, user: User, old: Visit, user_agent: str | None, ip: str) -> Tokens:
        """A new session; one that this browser had before ends."""
        if old.session_id:
            self.store.revoke(self._now(), old.session_id)
        session_id = new_token()
        refresh = f"{session_id}.{new_token()}"
        self.store.add_session(
            session_id=session_id,
            user_id=user.id,
            token_hash=token_hash(refresh),
            now=self._now(),
            life=SESSION_LIFE,
            user_agent=user_agent[:200] if user_agent else None,
            ip_hash=self._keys.digest("ip", ip),
        )
        return Tokens(self._access(user, session_id), refresh)

    def visit(self, access: str | None, refresh: str | None, renew: bool = True) -> Visit:
        """Who sent these cookies. The access token is not enough: the session is looked up, so
        signing out counts at once. An expired access token is renewed with the refresh token,
        which names its session, so a token that was replaced long ago is still recognized. Without
        ``renew`` the cookies stay as they are."""
        now = self._now()
        claims = self._keys.read("access", access, now)
        if claims is not None:
            session_id = str(claims.get("sid"))
            session = self.store.session(session_id, now)
            if session is not None:
                if not session.arrived and claims.get("new"):
                    self.store.arrived(session_id, str(claims["new"]))
                return Visit(session.user, session_id)
        elif refresh:
            session_id = refresh.partition(".")[0]
            if not renew:
                user = self.store.holder(session_id, token_hash(refresh), now)
                return Visit(user, session_id) if user else Visit()
            fresh = f"{session_id}.{new_token()}"
            found = self.store.renew(
                session_id, token_hash(refresh), token_hash(fresh), now, GRACE, LOST
            )
            if found is not None:
                new = fresh if found.rotated else None
                tokens = Tokens(self._access(found.user, session_id, new), new)
                return Visit(found.user, session_id, tokens)
        return Visit(stale=bool(access or refresh))

    def sign_out(self, visit: Visit) -> None:
        """End the session of this browser."""
        if visit.session_id:
            self.store.revoke(self._now(), visit.session_id)
