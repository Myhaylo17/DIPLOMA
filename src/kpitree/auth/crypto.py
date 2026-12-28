"""Keys, hashes and signed tokens. Every use has a key of its own, derived from one secret."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any

import jwt

_ALGORITHM = "HS256"
_ISSUER = "kpitree"


def token_hash(token: str) -> str:
    """SHA-256 of a random token (32 bytes of chance need no key and no salt)."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    """32 random bytes as text."""
    return secrets.token_urlsafe(32)


class Keys:
    """Keyed hashes and tokens of one secret."""

    def __init__(self, secret: str | None) -> None:
        self._secret = (secret or secrets.token_hex(32)).encode()

    def _key(self, use: str) -> bytes:
        return hmac.new(self._secret, use.encode(), hashlib.sha256).digest()

    def digest(self, use: str, *parts: str) -> str:
        """HMAC-SHA256 of ``parts``: six digits or an IP cannot be found by trying all of them
        without the secret."""
        text = "\0".join(parts).encode()
        return hmac.new(self._key(use), text, hashlib.sha256).hexdigest()

    def sign(self, audience: str, claims: dict[str, Any], now: datetime, life: timedelta) -> str:
        """A JWT for one purpose."""
        body = {**claims, "iss": _ISSUER, "aud": audience, "iat": now, "exp": now + life}
        return jwt.encode(body, self._key("jwt"), algorithm=_ALGORITHM)

    def read(self, audience: str, token: str | None, now: datetime) -> dict[str, Any] | None:
        """The claims of a valid token made by :meth:`sign` for ``audience``, else ``None``."""
        if not token:
            return None
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                self._key("jwt"),
                algorithms=[_ALGORITHM],
                audience=audience,
                issuer=_ISSUER,
                options={
                    "require": ["exp", "aud", "iss"],
                    "verify_exp": False,
                    "verify_iat": False,
                },
            )
        except jwt.InvalidTokenError:
            return None
        return claims if float(claims["exp"]) > now.timestamp() else None
