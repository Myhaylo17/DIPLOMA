"""Google (OpenID Connect) and Facebook Login: authorization code with PKCE (ADR-0028)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from urllib.parse import urlencode

import httpx
import jwt

from kpitree.auth.settings import AuthSettings

log = logging.getLogger("kpitree.auth")
ProviderId = Literal["google", "facebook"]
_KEYS_LIVE = 3600.0  # the keys of Google are asked for again after an hour
_KEYS_PAUSE = 60.0  # and at most this often for a key that is not among them
_KEYS_KEPT = 86400.0  # while Google does not answer they are used for a day


class ProviderError(Exception):
    """The provider refused, did not answer, or named nobody we can trust. For the log only."""


@dataclass(frozen=True)
class Identity:
    """Who the provider says it is.

    Attributes:
        email_verified: Whether the provider is sure that the address belongs to this person; only
            then may it lead to an account that already exists.
    """

    provider: ProviderId
    subject: str
    email: str | None
    email_verified: bool
    name: str | None
    picture: str | None


def challenge(verifier: str) -> str:
    """The S256 code challenge of a verifier (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class OAuthProvider(Protocol):
    """One provider with the client this application is registered as."""

    id: ProviderId
    label: str

    def start_url(self, *, state: str, verifier: str, nonce: str, redirect_uri: str) -> str:
        """Where the browser is sent to sign in."""

    def identity(self, *, code: str, verifier: str, nonce: str, redirect_uri: str) -> Identity:
        """Exchange the code and check who signed in.

        Raises:
            ProviderError: if any step fails.
        """


def _text(value: object, most: int = 320) -> str | None:
    return value.strip()[:most] or None if isinstance(value, str) else None


def _picture(value: object) -> str | None:
    text = _text(value, 2000)
    return text if text and text.startswith("https://") else None


def _answer(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise ProviderError(f"HTTP {response.status_code} without JSON") from exc
    if response.status_code != 200 or not isinstance(data, dict):
        raise ProviderError(f"HTTP {response.status_code}")
    return data


class Google:
    """Sign in with Google: the ID token is checked against the public keys of Google."""

    id: ProviderId = "google"
    label = "Google"
    AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN = "https://oauth2.googleapis.com/token"
    KEYS = "https://www.googleapis.com/oauth2/v3/certs"
    ISSUERS = ("https://accounts.google.com", "accounts.google.com")

    def __init__(self, client_id: str, client_secret: str, http: httpx.Client) -> None:
        self._client = client_id
        self._secret = client_secret
        self._http = http
        self._lock = threading.Lock()
        self._keys: jwt.PyJWKSet | None = None
        self._read_at = self._asked_at = 0.0

    def start_url(self, *, state: str, verifier: str, nonce: str, redirect_uri: str) -> str:
        """See :class:`OAuthProvider`."""
        query = {
            "client_id": self._client,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge(verifier),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"{self.AUTHORIZE}?{urlencode(query)}"

    def _known(self, kid: str) -> jwt.PyJWK | None:
        return next((k for k in self._keys.keys if k.key_id == kid), None) if self._keys else None

    def _key(self, kid: str) -> jwt.PyJWK:
        with self._lock:
            now = time.monotonic()
            key = self._known(kid)
            old = now - self._read_at >= _KEYS_LIVE
            if self._keys is None or ((key is None or old) and now - self._asked_at > _KEYS_PAUSE):
                self._asked_at = now
                try:
                    self._keys = jwt.PyJWKSet.from_dict(_answer(self._http.get(self.KEYS)))
                    self._read_at = now
                    key = self._known(kid)
                except (httpx.HTTPError, jwt.PyJWTError, ProviderError):
                    if key is None:
                        raise
                    log.warning("the keys of Google cannot be read, the ones we have are used")
            if key is None or now - self._read_at > _KEYS_KEPT:
                raise ProviderError("the ID token names an unknown key")
        return key

    def identity(self, *, code: str, verifier: str, nonce: str, redirect_uri: str) -> Identity:
        """See :class:`OAuthProvider`."""
        form = {
            "client_id": self._client,
            "client_secret": self._secret,
            "code": code,
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        try:
            token = _answer(self._http.post(self.TOKEN, data=form)).get("id_token")
            if not isinstance(token, str):
                raise ProviderError("no ID token")
            key = self._key(str(jwt.get_unverified_header(token).get("kid")))
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=self._client,
                issuer=self.ISSUERS,
                leeway=60,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except (httpx.HTTPError, jwt.PyJWTError) as exc:
            raise ProviderError(type(exc).__name__) from exc
        if not hmac.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
            raise ProviderError("the ID token belongs to another sign-in")
        email = _text(claims.get("email"))
        # Google vouches for its own mailboxes and for the domains it hosts. Another address was
        # confirmed once, and may belong to somebody else today.
        own = bool(claims.get("hd")) or bool(email and email.lower().endswith("@gmail.com"))
        return Identity(
            provider="google",
            subject=str(claims["sub"]),
            email=email,
            email_verified=claims.get("email_verified") is True and own,
            name=_text(claims.get("name"), 120),
            picture=_picture(claims.get("picture")),
        )


class Facebook:
    """Facebook Login. Facebook does not say whether an address was confirmed, so it is shown and
    never used to find an account."""

    id: ProviderId = "facebook"
    label = "Facebook"
    VERSION = "v27.0"
    AUTHORIZE = f"https://www.facebook.com/{VERSION}/dialog/oauth"
    GRAPH = f"https://graph.facebook.com/{VERSION}"

    def __init__(self, client_id: str, client_secret: str, http: httpx.Client) -> None:
        self._client = client_id
        self._secret = client_secret
        self._http = http

    def start_url(self, *, state: str, verifier: str, nonce: str, redirect_uri: str) -> str:
        """See :class:`OAuthProvider`."""
        query = {
            "client_id": self._client,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid,email,public_profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge(verifier),
            "code_challenge_method": "S256",
        }
        return f"{self.AUTHORIZE}?{urlencode(query)}"

    def identity(self, *, code: str, verifier: str, nonce: str, redirect_uri: str) -> Identity:
        """See :class:`OAuthProvider`. The access token comes straight from Facebook for our own
        client and code, so whom it names is who signed in."""
        query = {
            "client_id": self._client,
            "client_secret": self._secret,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
        }
        try:
            answer = _answer(self._http.get(f"{self.GRAPH}/oauth/access_token", params=query))
            token = answer.get("access_token")
            if not isinstance(token, str) or not token:
                raise ProviderError("no access token")
            proof = hmac.new(self._secret.encode(), token.encode(), hashlib.sha256).hexdigest()
            person = _answer(
                self._http.get(
                    f"{self.GRAPH}/me",
                    params={"fields": "id,name,email,picture", "appsecret_proof": proof},
                    headers={"Authorization": f"Bearer {token}"},
                )
            )
        except httpx.HTTPError as exc:
            raise ProviderError(type(exc).__name__) from exc
        subject = person.get("id")
        if not isinstance(subject, str) or not subject:
            raise ProviderError("no user id")
        picture = person.get("picture")
        data = picture.get("data") if isinstance(picture, dict) else None
        return Identity(
            provider="facebook",
            subject=subject,
            email=_text(person.get("email")),
            email_verified=False,
            name=_text(person.get("name"), 120),
            picture=_picture(data.get("url")) if isinstance(data, dict) else None,
        )


def make_providers(cfg: AuthSettings, http: httpx.Client) -> dict[str, OAuthProvider]:
    """The providers that have an id and a secret."""
    found: dict[str, OAuthProvider] = {}
    if cfg.google_client_id and cfg.google_client_secret:
        secret = cfg.google_client_secret.get_secret_value()
        found["google"] = Google(cfg.google_client_id, secret, http)
    if cfg.facebook_client_id and cfg.facebook_client_secret:
        secret = cfg.facebook_client_secret.get_secret_value()
        found["facebook"] = Facebook(cfg.facebook_client_id, secret, http)
    return found
