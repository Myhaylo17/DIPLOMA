"""Users, identities, codes and sessions in ``app_state.sqlite`` (ADR-0028).

The tables appear with the first request for a code or the first sign-in. Reading never makes them,
so an application that only guests use leaves the state file as it is. Codes, tokens and network
addresses are stored as hashes only.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from hmac import compare_digest
from pathlib import Path

from kpitree.auth.oauth import Identity
from kpitree.common.sqlite import write_transaction

DDL = """
CREATE TABLE IF NOT EXISTS users (
  id             TEXT PRIMARY KEY,
  email          TEXT,
  email_verified INTEGER NOT NULL CHECK (email_verified IN (0, 1)),
  display_name   TEXT,
  avatar_url     TEXT,
  created_at     TEXT NOT NULL,
  last_login_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users (email) WHERE email_verified = 1;
CREATE TABLE IF NOT EXISTS auth_identities (
  id               TEXT PRIMARY KEY,
  user_id          TEXT NOT NULL REFERENCES users (id),
  provider         TEXT NOT NULL CHECK (provider IN ('google', 'facebook')),
  provider_user_id TEXT NOT NULL,
  email            TEXT,
  created_at       TEXT NOT NULL,
  UNIQUE (provider, provider_user_id)
);
CREATE TABLE IF NOT EXISTS email_otp_codes (
  id          TEXT PRIMARY KEY,
  email       TEXT NOT NULL,
  code_hash   TEXT NOT NULL,
  ip_hash     TEXT NOT NULL,
  expires_at  TEXT NOT NULL,
  attempts    INTEGER NOT NULL DEFAULT 0,
  consumed_at TEXT,
  created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS email_otp_codes_email ON email_otp_codes (email, created_at);
CREATE INDEX IF NOT EXISTS email_otp_codes_ip ON email_otp_codes (ip_hash, created_at);
CREATE TABLE IF NOT EXISTS sessions (
  id                  TEXT PRIMARY KEY,
  user_id             TEXT NOT NULL REFERENCES users (id),
  refresh_token_hash  TEXT NOT NULL UNIQUE,
  previous_token_hash TEXT,
  rotated_at          TEXT,
  created_at          TEXT NOT NULL,
  expires_at          TEXT NOT NULL,
  revoked_at          TEXT,
  user_agent          TEXT,
  ip_hash             TEXT
);
CREATE INDEX IF NOT EXISTS sessions_previous ON sessions (previous_token_hash)
"""
KEEP_CODES = timedelta(days=1)  # longer than the hour that the limits look back
KEEP_SESSIONS = timedelta(days=7)  # after their end
_END_CODES = "UPDATE email_otp_codes SET consumed_at = ? WHERE email = ? AND consumed_at IS NULL"
_USER = "u.id, u.email, u.email_verified, u.display_name, u.avatar_url"


@dataclass(frozen=True)
class User:
    """A person with an account."""

    id: str
    email: str | None
    email_verified: bool
    display_name: str | None
    avatar_url: str | None


@dataclass(frozen=True)
class OtpLimits:
    """At least ``pause`` between two codes, at most ``per_hour``."""

    pause: timedelta
    per_hour: int


@dataclass(frozen=True)
class Checked:
    """Result of a code: the user, or how many attempts are left (``None``: ask for a new code)."""

    user: User | None = None
    attempts_left: int | None = None


@dataclass(frozen=True)
class Renewed:
    """A session found by its refresh token; ``rotated`` says that the new token was stored."""

    session_id: str
    user: User
    rotated: bool


def _at(moment: datetime) -> str:
    """Fixed width and always UTC, so texts compare like times."""
    return moment.isoformat(timespec="milliseconds")


def _user(row: Sequence[object]) -> User:
    text = [None if v is None else str(v) for v in row]
    return User(str(row[0]), text[1], bool(row[2]), text[3], text[4])


class AuthStore:
    """Every question the sign-in asks the state file. Each write is one transaction."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _one(self, sql: str, params: Sequence[object]) -> tuple[object, ...] | None:
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path, timeout=10)) as con:
            exists = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'"
            if con.execute(exists).fetchone() is None:
                return None
            row: tuple[object, ...] | None = con.execute(sql, tuple(params)).fetchone()
            return row

    # ---- codes ----

    def add_code(
        self,
        *,
        email: str,
        code_hash: str,
        ip_hash: str,
        now: datetime,
        life: timedelta,
        by_email: OtpLimits,
        by_ip: OtpLimits,
    ) -> timedelta | None:
        """Store a new code, which replaces the earlier ones of this address.

        Returns:
            ``None``, or how long to wait when a limit is reached; then nothing is stored.
        """
        with write_transaction(self.path, DDL) as con:
            con.execute(
                "DELETE FROM email_otp_codes WHERE created_at < ?", (_at(now - KEEP_CODES),)
            )
            waits = [timedelta(0)]
            for sql, value, limits in (
                ("email = ?", email, by_email),
                ("ip_hash = ?", ip_hash, by_ip),
            ):
                hour = timedelta(hours=1)
                times = [
                    datetime.fromisoformat(r[0])
                    for r in con.execute(
                        f"SELECT created_at FROM email_otp_codes WHERE {sql} AND created_at > ? "
                        "ORDER BY created_at DESC",
                        (value, _at(now - hour)),
                    ).fetchall()
                ]
                if times:
                    waits.append(times[0] + limits.pause - now)
                if len(times) >= limits.per_hour:
                    waits.append(times[limits.per_hour - 1] + hour - now)
            if max(waits) > timedelta(0):
                return max(waits)
            con.execute(_END_CODES, (_at(now), email))
            con.execute(
                "INSERT INTO email_otp_codes (id, email, code_hash, ip_hash, expires_at, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, email, code_hash, ip_hash, _at(now + life), _at(now)),
            )
        return None

    def drop_code(self, email: str, now: datetime) -> None:
        """The code did not reach its owner: it cannot be used; it still counts for the limits."""
        with write_transaction(self.path, DDL) as con:
            con.execute(_END_CODES, (_at(now), email))

    def check_code(self, email: str, code_hash: str, now: datetime, max_attempts: int) -> Checked:
        """Count the attempt, then compare. The right code is used up and signs its owner in.

        Counting and comparing are one transaction, so parallel guesses cannot get more attempts.
        """
        with write_transaction(self.path, DDL) as con:
            row = con.execute(
                "SELECT id, code_hash, attempts FROM email_otp_codes WHERE email = ? "
                "AND consumed_at IS NULL AND expires_at > ? AND attempts < ? "
                "ORDER BY created_at DESC LIMIT 1",
                (email, _at(now), max_attempts),
            ).fetchone()
            if row is None:
                return Checked()
            code_id, stored, attempts = str(row[0]), str(row[1]), int(row[2]) + 1
            right = compare_digest(stored, code_hash)
            done = _at(now) if right or attempts >= max_attempts else None
            con.execute(
                "UPDATE email_otp_codes SET attempts = ?, consumed_at = ? WHERE id = ?",
                (attempts, done, code_id),
            )
            if not right:
                return Checked(attempts_left=max_attempts - attempts or None)
            return Checked(user=_by_email(con, email, now) or _add_user(con, now, email, True))

    # ---- identities ----

    def user_of(self, who: Identity, now: datetime) -> User:
        """The user of an identity: known already, linked by a verified address, or new."""
        email = who.email.lower() if who.email else None
        with write_transaction(self.path, DDL) as con:
            row = con.execute(
                f"SELECT {_USER} FROM auth_identities i JOIN users u ON u.id = i.user_id "
                "WHERE i.provider = ? AND i.provider_user_id = ?",
                (who.provider, who.subject),
            ).fetchone()
            if row is None:
                user = _by_email(con, email, now) if email and who.email_verified else None
                if user is None:
                    user = _add_user(con, now, email, who.email_verified and email is not None)
                con.execute(
                    "INSERT INTO auth_identities (id, user_id, provider, provider_user_id, email, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (uuid.uuid4().hex, user.id, who.provider, who.subject, email, _at(now)),
                )
            else:
                user = _user(row)
            con.execute(
                "UPDATE users SET display_name = coalesce(?, display_name), "
                "avatar_url = coalesce(?, avatar_url), last_login_at = ? WHERE id = ?",
                (who.name, who.picture, _at(now), user.id),
            )
            found = con.execute(f"SELECT {_USER} FROM users u WHERE u.id = ?", (user.id,))
            return _user(found.fetchone())

    # ---- sessions ----

    def add_session(
        self,
        *,
        user_id: str,
        token_hash: str,
        now: datetime,
        life: timedelta,
        user_agent: str | None,
        ip_hash: str,
    ) -> str:
        """A new session; returns its id."""
        session_id = uuid.uuid4().hex
        with write_transaction(self.path, DDL) as con:
            con.execute("DELETE FROM sessions WHERE expires_at < ?", (_at(now - KEEP_SESSIONS),))
            con.execute(
                "INSERT INTO sessions (id, user_id, refresh_token_hash, created_at, expires_at, "
                "user_agent, ip_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (session_id, user_id, token_hash, _at(now), _at(now + life), user_agent, ip_hash),
            )
        return session_id

    def session_user(self, session_id: str, now: datetime) -> User | None:
        """The user of a session that is neither revoked nor over."""
        row = self._one(
            f"SELECT {_USER} FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.id = ? AND s.revoked_at IS NULL AND s.expires_at > ?",
            (session_id, _at(now)),
        )
        return None if row is None else _user(row)

    def renew(
        self, token_hash: str, new_hash: str, now: datetime, grace: timedelta
    ) -> Renewed | None:
        """Replace the refresh token of a session.

        Requests that were sent together all carry the old token. Within ``grace`` it still names
        the session, but does not replace the token again. After that somebody holds a copy, and
        the session ends for everybody.
        """
        known = "SELECT 1 FROM sessions WHERE refresh_token_hash = ? OR previous_token_hash = ?"
        if self._one(known, (token_hash, token_hash)) is None:
            return None
        with write_transaction(self.path, DDL) as con:
            row = con.execute(
                f"SELECT {_USER}, s.id, s.refresh_token_hash = ?, s.rotated_at FROM sessions s "
                "JOIN users u ON u.id = s.user_id WHERE (s.refresh_token_hash = ? "
                "OR s.previous_token_hash = ?) AND s.revoked_at IS NULL AND s.expires_at > ?",
                (token_hash, token_hash, token_hash, _at(now)),
            ).fetchone()
            if row is None:
                return None
            user, session_id, current, rotated_at = _user(row[:5]), str(row[5]), row[6], row[7]
            if current:
                con.execute(
                    "UPDATE sessions SET refresh_token_hash = ?, previous_token_hash = ?, "
                    "rotated_at = ? WHERE id = ?",
                    (new_hash, token_hash, _at(now), session_id),
                )
                return Renewed(session_id, user, rotated=True)
            if now - datetime.fromisoformat(rotated_at) <= grace:
                return Renewed(session_id, user, rotated=False)
            con.execute("UPDATE sessions SET revoked_at = ? WHERE id = ?", (_at(now), session_id))
        return None

    def revoke(self, now: datetime, session_id: str | None, token_hash: str | None) -> None:
        """End the session named by its id or by its refresh token."""
        known = (
            "SELECT id FROM sessions WHERE id = ? OR refresh_token_hash = ? "
            "OR previous_token_hash = ?"
        )
        row = self._one(known, (session_id, token_hash, token_hash))
        if row is not None:
            with write_transaction(self.path, DDL) as con:
                con.execute(
                    "UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                    (_at(now), row[0]),
                )


def _by_email(con: sqlite3.Connection, email: str, now: datetime) -> User | None:
    row = con.execute(
        f"SELECT {_USER} FROM users u WHERE u.email = ? AND u.email_verified = 1", (email,)
    ).fetchone()
    if row is None:
        return None
    con.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_at(now), row[0]))
    return _user(row)


def _add_user(con: sqlite3.Connection, now: datetime, email: str | None, verified: bool) -> User:
    user = User(uuid.uuid4().hex, email, verified, None, None)
    con.execute(
        "INSERT INTO users (id, email, email_verified, created_at, last_login_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (user.id, email, int(verified), _at(now), _at(now)),
    )
    return user
