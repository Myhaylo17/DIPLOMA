"""Passwords: what is accepted and how it is stored (ADR-0029).

Argon2id with parameters that OWASP recommends, as a PHC string that names them, so they can be
raised later without touching the stored ones. There is no key besides the salt: without
``AUTH_SECRET`` the server makes a new secret at each start, and every password would be lost.
"""

from __future__ import annotations

import secrets
import unicodedata
from threading import BoundedSemaphore

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

MIN_LENGTH = 10
MAX_LENGTH = 128  # after normalization; it bounds the work of one hash
_MEMORY_KIB, _PASSES, _LANES = 19 * 1024, 2, 1
_MIN_DIFFERENT = 4
# So many hashes at once: 76 MiB, however many people sign in.
_SLOTS = BoundedSemaphore(4)
# Of at least ten characters, and among the first that anybody would try.
_COMMON = frozenset(
    [
        "1234567890",
        "0123456789",
        "0987654321",
        "9876543210",
        "12345678910",
        "123456789a",
        "1234567891",
        "123456789q",
        "1q2w3e4r5t",
        "1q2w3e4r5t6y",
        "1qaz2wsx3edc",
        "q1w2e3r4t5",
        "q1w2e3r4t5y6",
        "qwertyuiop",
        "qwerty1234",
        "qwerty12345",
        "qwerty123456",
        "1234567890q",
        "asdfghjkl1",
        "zxcvbnm123",
        "abcdefghij",
        "abcd123456",
        "abc1234567",
        "password12",
        "password123",
        "password1234",
        "password12345",
        "passw0rd123",
        "p@ssw0rd123",
        "iloveyou12",
        "iloveyou123",
        "welcome123",
        "welcome1234",
        "administrator",
        "admin12345",
        "admin123456",
        "letmein123",
        "changeme123",
        "football123",
        "princess123",
        "sunshine123",
        "1122334455",
        "asdf123456",
    ]
)


def normal(password: str) -> str:
    """The same text whatever keyboard typed it: every space is U+0020, then NFKC. Spaces at the
    ends belong to the password. Half a surrogate pair, which JSON can hold, has no bytes to hash
    and becomes U+FFFD."""
    plain = {"Zs": " ", "Cs": "\N{REPLACEMENT CHARACTER}"}
    text = "".join(plain.get(unicodedata.category(c), c) for c in password)
    return unicodedata.normalize("NFKC", text)


def problem(password: str, email: str) -> str | None:
    """Why a normalized password is not accepted, or ``None``."""
    if len(password) < MIN_LENGTH:
        return f"The password needs at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"The password may have at most {MAX_LENGTH} characters."
    plain = password.casefold()
    if plain in (email, email.partition("@")[0]):
        return "The password must not be your e-mail address."
    if len(set(plain)) < _MIN_DIFFERENT or plain in _COMMON:
        return "This password is too easy to guess. Choose another one."
    return None


def make_hash(password: str) -> str:
    """The PHC string of a normalized password, with a salt of its own."""
    kdf = Argon2id(
        salt=secrets.token_bytes(16),
        length=32,
        iterations=_PASSES,
        lanes=_LANES,
        memory_cost=_MEMORY_KIB,
    )
    with _SLOTS:
        return kdf.derive_phc_encoded(password.encode())


_NOBODY = make_hash(secrets.token_urlsafe(32))  # of a password that nobody knows


def matches(password: str, stored: str | None) -> bool:
    """Whether a normalized password is the stored one. Without a stored one the answer is no, after
    the same work: the time does not tell who has an account."""
    with _SLOTS:
        try:
            Argon2id.verify_phc_encoded(password.encode(), stored or _NOBODY)
        except InvalidKey:
            return False
    return stored is not None
