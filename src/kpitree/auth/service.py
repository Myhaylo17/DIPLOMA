"""The sign-in as the API uses it: codes, passwords, providers, sessions (ADR-0028, ADR-0029)."""

from __future__ import annotations

import hmac
import logging
import math
import secrets
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from email_validator import EmailNotValidError, validate_email

from kpitree.auth import passwords
from kpitree.auth.crypto import Keys, new_token, token_hash
from kpitree.auth.email import EmailNotSentError, EmailSender, Mail, make_sender
from kpitree.auth.errors import AuthError
from kpitree.auth.oauth import ProviderError, make_providers
from kpitree.auth.settings import AuthSettings
from kpitree.auth.store import AuthStore, Checked, CodeTry, OtpLimits, Purpose, User

log = logging.getLogger("kpitree.auth")
CODE_LENGTH = 6
CODE_LIFE = timedelta(minutes=10)
MAX_ATTEMPTS = 5
ACCESS_LIFE = timedelta(minutes=15)
SESSION_LIFE = timedelta(days=30)
LOGIN_WINDOW = timedelta(minutes=15)
DEVICE_LIFE = timedelta(days=180)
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


def _wrong_password() -> AuthError:
    """One answer for every reason."""
    return AuthError("invalid_credentials", "The e-mail address or the password is wrong.")


class AuthService:
    """Sign-in for one application.

    Args:
        cfg: Settings.
        state_db: The state file.
        transport: Tests only: answers in place of the providers.
        clock: Tests only: the time.
        later: Tests only: runs what must not hold up an answer.
    """

    def __init__(
        self,
        cfg: AuthSettings,
        state_db: Path,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        later: Callable[[Callable[[], None]], object] | None = None,
    ) -> None:
        self.cfg = cfg
        self.store = AuthStore(state_db)
        self._now = clock
        self._http = httpx.Client(timeout=10, transport=transport, follow_redirects=False)
        # It logs every address it asks, and the ones of Facebook hold the secret of the client.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        self.sender: EmailSender = make_sender(cfg, self._http)
        self.providers = make_providers(cfg, self._http)
        self._mails = ThreadPoolExecutor(2, thread_name_prefix="kpitree-mail")
        self._later = later or self._mails.submit
        self._keys = Keys(cfg.auth_secret.get_secret_value() if cfg.auth_secret else None)
        if not cfg.is_local:
            for missing, name in (
                (cfg.auth_secret is None, "AUTH_SECRET"),
                (cfg.email_provider == "console", "EMAIL_PROVIDER"),
            ):
                if missing:
                    log.warning("%s is not set for a public address, see .env.example", name)

    def close(self) -> None:
        """Send the mails that wait, then close the connections."""
        self._mails.shutdown()
        self._http.close()

    # ---- one-time codes ----

    @staticmethod
    def _address(text: str) -> str:
        try:
            found = validate_email(text.strip(), check_deliverability=False, allow_smtputf8=False)
        except EmailNotValidError as exc:
            raise AuthError("invalid_email", "This is not an e-mail address.") from exc
        return found.normalized.lower()

    def _new_code(
        self, purpose: Purpose, address: str, ip: str, earlier: str | None
    ) -> tuple[str, str]:
        """A stored code and its id; it is not sent yet.

        The id goes back to the browser that asked, and only there the code can be tried. So
        nobody else can use up its attempts, or replace it by asking for another one.

        Raises:
            AuthError: ``otp_rate_limited``.
        """
        cfg = self.cfg
        code = f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"
        code_id = new_token()
        wait = self.store.add_code(
            code_id=code_id,
            purpose=purpose,
            earlier=earlier,
            email=address,
            code_hash=self._keys.digest("otp", address, code),
            ip_hash=self._keys.digest("ip", ip),
            now=self._now(),
            life=CODE_LIFE,
            by_email=OtpLimits(timedelta(seconds=cfg.otp_resend_seconds), cfg.otp_max_per_hour),
            by_ip=OtpLimits(timedelta(seconds=cfg.otp_ip_resend_seconds), cfg.otp_ip_max_per_hour),
        )
        if wait is not None:
            raise AuthError(
                "otp_rate_limited",
                "Too many codes were asked for. Wait a little and try again.",
                retry_after=math.ceil(wait.total_seconds()),
            )
        return code, code_id

    def _send(self, mail: Mail, address: str, code: str, code_id: str) -> None:
        """Send a code; one that does not leave ends. The one for a new password stays: that it
        ended would tell that it was sent, and so that there is an account.

        Raises:
            AuthError: ``email_not_sent``.
        """
        try:
            self.sender.send_code(address, code, int(CODE_LIFE.total_seconds() // 60), mail)
        except EmailNotSentError as exc:
            log.error("a code was not sent (%s): %s", mail, exc)
            if mail != "password_reset":
                self.store.drop_code(code_id, self._now())
            raise AuthError(
                "email_not_sent", "The code could not be sent. Try again in a minute."
            ) from exc

    def _try(self, address: str, code: str, code_id: str | None) -> CodeTry:
        digest = self._keys.digest("otp", address, code)
        return CodeTry(code_id or "", address, digest, MAX_ATTEMPTS)

    @staticmethod
    def _owner(result: Checked) -> User:
        """The user whom a code was right for.

        Raises:
            AuthError: ``invalid_code`` or ``code_expired``.
        """
        if result.user is not None:
            return result.user
        if result.attempts_left is None:
            raise AuthError("code_expired", _EXPIRED)
        raise AuthError(
            "invalid_code",
            "This code is wrong. Check the message.",
            attempts_left=result.attempts_left,
        )

    def request_code(self, email: str, ip: str, earlier: str | None) -> tuple[str, str]:
        """Send a code to sign in with; returns the address as it is stored, and the id of the code.

        Args:
            email: Where to send it.
            ip: Who asks.
            earlier: The id of the code this browser asked for before; it ends.

        Raises:
            AuthError: ``invalid_email``, ``otp_rate_limited`` or ``email_not_sent``.
        """
        address = self._address(email)
        code, code_id = self._new_code("otp_login", address, ip, earlier)
        self._send("otp_login", address, code, code_id)
        return address, code_id

    def verify_code(self, email: str, code: str, code_id: str | None) -> User:
        """The user whose code this is; creates the account at the first sign-in.

        Raises:
            AuthError: ``invalid_email``, ``invalid_code`` or ``code_expired``.
        """
        asked = self._try(self._address(email), code, code_id)
        return self._owner(self.store.check_code(asked, self._now()))

    # ---- passwords ----

    @staticmethod
    def _password(text: str, address: str) -> str:
        """The normalized password.

        Raises:
            AuthError: ``weak_password``.
        """
        password = passwords.normal(text)
        if (trouble := passwords.problem(password, address)) is not None:
            raise AuthError("weak_password", trouble)
        return password

    def register(
        self, email: str, password: str, name: str | None, ip: str, earlier: str | None
    ) -> tuple[str, str]:
        """Keep a registration and send its code; returns the same as :meth:`request_code`.

        Nothing is an account before the code comes back, and the answer is the same for an address
        that has one: only its owner reads in the mail that the password would be replaced.

        Raises:
            AuthError: ``invalid_email``, ``weak_password``, ``otp_rate_limited`` or
                ``email_not_sent``.
        """
        address = self._address(email)
        chosen = self._password(password, address)
        code, code_id = self._new_code("register_verify", address, ip, earlier)
        shown = " ".join("".join(c if c.isprintable() else " " for c in name or "").split())
        self.store.add_pending(
            code_id, earlier, address, passwords.make_hash(chosen), shown or None, self._now()
        )
        known = self.store.has_account(address)
        self._send("register_known" if known else "register_verify", address, code, code_id)
        return address, code_id

    def confirm(self, email: str, code: str, code_id: str | None) -> User:
        """The user of a registration whose code came back.

        Raises:
            AuthError: ``invalid_email``, ``invalid_code`` or ``code_expired``.
        """
        asked = self._try(self._address(email), code, code_id)
        return self._owner(self.store.confirm_registration(asked, self._now()))

    def device(self, user: User) -> str:
        """A token for a browser in which the owner of the address has signed in. Its wrong
        passwords count apart from those of everybody else, so nobody can lock the owner out. It
        ends with the password, so somebody who knew an old one has no use for a collection."""
        claims = {
            "who": self._keys.digest("login", user.email or ""),
            "id": new_token(),
            "version": user.password_version,
        }
        return self._keys.sign("device", claims, self._now(), DEVICE_LIFE)

    def _guesser(self, address: str, user: User | None, device: str | None) -> str:
        """Whose wrong passwords for this address are counted together."""
        who = self._keys.digest("login", address)
        claims = self._keys.read("device", device, self._now())
        if claims is None or user is None or claims["who"] != who:
            return who
        if claims["version"] != user.password_version:
            return who
        return self._keys.digest("login", address, str(claims["id"]))

    def login(self, email: str, password: str, ip: str, device: str | None = None) -> User:
        """The user with this address and password.

        Every failure costs two hashes, whether there is an account or not.

        Args:
            email: The address.
            password: The password as it was typed.
            ip: Who asks.
            device: What :meth:`device` gave this browser.

        Raises:
            AuthError: ``invalid_email``, ``login_rate_limited``, ``invalid_credentials``, or
                ``email_not_verified`` for the password of a registration without its code.
        """
        address, attempt, now = self._address(email), new_token(), self._now()
        found = self.store.password_of(address)
        wait = self.store.begin_login(
            attempt_id=attempt,
            email_hash=self._guesser(address, found[0] if found else None, device),
            ip_hash=self._keys.digest("ip", ip),
            now=now,
            window=LOGIN_WINDOW,
            by_email=self.cfg.login_max_failures,
            by_ip=self.cfg.login_ip_max_failures,
            all_by_ip=4 * self.cfg.login_ip_max_failures,
        )
        if wait is not None:
            raise AuthError(
                "login_rate_limited",
                "Too many attempts to sign in. Wait a little, or choose another way to sign in.",
                retry_after=math.ceil(wait.total_seconds()),
            )
        typed = passwords.normal(password)
        if len(typed) <= passwords.MAX_LENGTH:
            if passwords.matches(typed, found[1] if found else None) and found is not None:
                self.store.login_worked(attempt, found[0].id, now)
                return found[0]
            if passwords.matches(typed, self.store.pending_password(address, now)):
                raise AuthError(
                    "email_not_verified",
                    "This e-mail address is not confirmed yet. Ask for a code and enter it.",
                )
        raise _wrong_password()

    def forgot(self, email: str, ip: str, earlier: str | None) -> tuple[str, str]:
        """Send a code for a new password, if there is an account; returns the same as
        :meth:`request_code` either way.

        The mail leaves after the answer: neither the time nor a failure tells who has an account.

        Raises:
            AuthError: ``invalid_email`` or ``otp_rate_limited``.
        """
        address = self._address(email)
        code, code_id = self._new_code("password_reset", address, ip, earlier)

        def send() -> None:
            try:
                self._send("password_reset", address, code, code_id)
            except AuthError:
                pass  # it is in the log already
            except Exception:
                log.exception("a code for a new password was not sent")

        if self.store.has_account(address):
            self._later(send)
        return address, code_id

    def reset(self, email: str, code: str, code_id: str | None, password: str) -> User:
        """The user whose password was replaced; all sessions have ended.

        Raises:
            AuthError: ``invalid_email``, ``weak_password`` (the code stays good),
                ``invalid_code`` or ``code_expired``.
        """
        address = self._address(email)
        chosen, asked = self._password(password, address), self._try(address, code, code_id)
        if not self.store.code_open("password_reset", asked, self._now()):
            raise AuthError("code_expired", _EXPIRED)
        hashed = passwords.make_hash(chosen)
        return self._owner(self.store.reset_password(asked, hashed, self._now()))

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
        """A new session; one that this browser had before ends.

        Raises:
            AuthError: ``sign_in_outdated`` if the password was replaced since ``user`` was read.
        """
        if old.session_id:
            self.store.revoke(self._now(), old.session_id)
        session_id = new_token()
        refresh = f"{session_id}.{new_token()}"
        begun = self.store.add_session(
            session_id=session_id,
            user=user,
            token_hash=token_hash(refresh),
            now=self._now(),
            life=SESSION_LIFE,
            user_agent=user_agent[:200] if user_agent else None,
            ip_hash=self._keys.digest("ip", ip),
        )
        if not begun:
            raise AuthError(
                "sign_in_outdated", "The password was changed a moment ago. Sign in again."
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
