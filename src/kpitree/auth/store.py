"""Users, identities, passwords, codes and sessions in ``app_state.sqlite`` (ADR-0028, ADR-0029).

The tables appear with the first request for a code or the first sign-in. Reading never makes them,
so an application that only guests use leaves the state file as it is. Passwords, codes, tokens and
network addresses are stored as hashes only.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from hmac import compare_digest
from pathlib import Path
from typing import Literal

from kpitree.auth.oauth import Identity
from kpitree.common.sqlite import write_transaction

Purpose = Literal["otp_login", "register_verify", "password_reset"]
# What a code is for. Codes from before the passwords all sign in.
_PURPOSE = (
    "purpose TEXT NOT NULL DEFAULT 'otp_login' "
    "CHECK (purpose IN ('otp_login', 'register_verify', 'password_reset'))"
)
DDL = f"""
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
  created_at  TEXT NOT NULL,
  {_PURPOSE}
);
CREATE INDEX IF NOT EXISTS email_otp_codes_email ON email_otp_codes (email, created_at);
CREATE INDEX IF NOT EXISTS email_otp_codes_ip ON email_otp_codes (ip_hash, created_at);
CREATE TABLE IF NOT EXISTS sessions (
  id                  TEXT PRIMARY KEY,
  user_id             TEXT NOT NULL REFERENCES users (id),
  refresh_token_hash  TEXT NOT NULL UNIQUE,
  previous_token_hash TEXT,
  rotated_at          TEXT,
  arrived             INTEGER NOT NULL DEFAULT 1,
  created_at          TEXT NOT NULL,
  expires_at          TEXT NOT NULL,
  revoked_at          TEXT,
  user_agent          TEXT,
  ip_hash             TEXT
);
CREATE TABLE IF NOT EXISTS password_credentials (
  user_id       TEXT PRIMARY KEY REFERENCES users (id),
  password_hash TEXT NOT NULL,
  version       INTEGER NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_registrations (
  code_id       TEXT PRIMARY KEY,
  email         TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  display_name  TEXT,
  created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pending_registrations_email
  ON pending_registrations (email, created_at);
CREATE TABLE IF NOT EXISTS login_attempts (
  id         TEXT PRIMARY KEY,
  email_hash TEXT NOT NULL,
  ip_hash    TEXT NOT NULL,
  failed     INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS login_attempts_email ON login_attempts (email_hash, created_at);
CREATE INDEX IF NOT EXISTS login_attempts_ip ON login_attempts (ip_hash, created_at)
"""
KEEP_CODES = timedelta(days=1)  # longer than the hour that the limits look back
KEEP_PENDING = timedelta(days=1)  # so long a login says that the address is not confirmed yet
KEEP_SESSIONS = timedelta(days=7)  # after their end
MAX_SESSIONS = 20  # per person; the oldest ones go
_END_CODE = "UPDATE email_otp_codes SET consumed_at = ? WHERE id = ? AND consumed_at IS NULL"
_OPEN_CODE = (
    "SELECT code_hash, attempts FROM email_otp_codes WHERE id = ? AND email = ? AND purpose = ? "
    "AND consumed_at IS NULL AND expires_at > ? AND attempts < ?"
)
_LIVE = (
    "FROM sessions s JOIN users u ON u.id = s.user_id "
    "WHERE s.id = ? AND s.revoked_at IS NULL AND s.expires_at > ?"
)
_USER = (
    "u.id, u.email, u.email_verified, u.display_name, u.avatar_url, "
    "(SELECT version FROM password_credentials WHERE user_id = u.id)"
)


@dataclass(frozen=True)
class User:
    """A person with an account.

    Attributes:
        password_version: Which password there was when this was read; ``None`` for no password.
    """

    id: str
    email: str | None
    email_verified: bool
    display_name: str | None
    avatar_url: str | None
    password_version: int | None = None


@dataclass(frozen=True)
class OtpLimits:
    """At least ``pause`` between two codes of one purpose, at most ``per_hour`` of all."""

    pause: timedelta
    per_hour: int


@dataclass(frozen=True)
class CodeTry:
    """A code that somebody typed: which one it should be, and the hash of what was typed."""

    code_id: str
    email: str
    code_hash: str
    max_attempts: int


@dataclass(frozen=True)
class Checked:
    """Result of a code: the user, or how many attempts are left (``None``: ask for a new code)."""

    user: User | None = None
    attempts_left: int | None = None


@dataclass(frozen=True)
class Renewed:
    """A session found by its refresh token; ``rotated`` says that the new token was stored."""

    user: User
    rotated: bool


@dataclass(frozen=True)
class Session:
    """A session that is neither revoked nor over; ``arrived``: its last token was received."""

    user: User
    arrived: bool


def _at(moment: datetime) -> str:
    """Fixed width and always UTC, so texts compare like times."""
    return moment.isoformat(timespec="milliseconds")


def _user(row: Sequence[object]) -> User:
    text = [None if v is None else str(v) for v in row]
    version = None if text[5] is None else int(text[5])
    return User(str(row[0]), text[1], bool(row[2]), text[3], text[4], version)


class AuthStore:
    """Every question the sign-in asks the state file. Each write is one transaction."""

    def __init__(self, path: Path) -> None:
        self.path = path
        if self._one("SELECT 1", ()) and not self._current():
            with self._write():  # a file from before the passwords
                pass

    def _current(self) -> bool:
        with closing(sqlite3.connect(self.path, timeout=10)) as con:
            sql = "SELECT 1 FROM sqlite_master WHERE name = 'login_attempts'"
            return _has_purpose(con) and con.execute(sql).fetchone() is not None

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """One write transaction; missing tables and columns are made first."""
        with write_transaction(self.path, DDL) as con:
            if not _has_purpose(con):
                con.execute(f"ALTER TABLE email_otp_codes ADD COLUMN {_PURPOSE}")
            yield con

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
        code_id: str,
        purpose: Purpose,
        earlier: str | None,
        email: str,
        code_hash: str,
        ip_hash: str,
        now: datetime,
        life: timedelta,
        by_email: OtpLimits,
        by_ip: OtpLimits,
    ) -> timedelta | None:
        """Store a new code; the one with the id ``earlier`` ends.

        Returns:
            ``None``, or how long to wait when a limit is reached; then nothing is stored.
        """
        with self._write() as con:
            con.execute(
                "DELETE FROM email_otp_codes WHERE created_at < ?", (_at(now - KEEP_CODES),)
            )
            waits = [timedelta(0)]
            hour = timedelta(hours=1)
            for column, value, limits in (
                ("email", email, by_email),
                ("ip_hash", ip_hash, by_ip),
            ):
                sent = [
                    (datetime.fromisoformat(r[0]), r[1])
                    for r in con.execute(
                        f"SELECT created_at, purpose FROM email_otp_codes WHERE {column} = ? "
                        "AND created_at > ? ORDER BY created_at DESC",
                        (value, _at(now - hour)),
                    ).fetchall()
                ]
                same = [at for at, kind in sent if kind == purpose]
                if same and limits.pause:  # another request may have been first by a moment
                    waits.append(same[0] + limits.pause - now)
                if len(sent) >= limits.per_hour:
                    waits.append(sent[limits.per_hour - 1][0] + hour - now)
            if max(waits) > timedelta(0):
                return max(waits)
            con.execute(_END_CODE, (_at(now), earlier))
            con.execute(
                "INSERT INTO email_otp_codes (id, email, code_hash, ip_hash, expires_at, "
                "created_at, purpose) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (code_id, email, code_hash, ip_hash, _at(now + life), _at(now), purpose),
            )
        return None

    def drop_code(self, code_id: str, now: datetime) -> None:
        """The code did not reach its owner: it cannot be used; it still counts for the limits."""
        with self._write() as con:
            con.execute(_END_CODE, (_at(now), code_id))

    def code_open(self, purpose: Purpose, asked: CodeTry, now: datetime) -> bool:
        """Whether this code can still be tried. A made-up request ends here: it neither waits for
        the write lock nor costs a hash."""
        return self._one(_OPEN_CODE, _open_code(purpose, asked, now)) is not None

    def check_code(self, asked: CodeTry, now: datetime) -> Checked:
        """The right code of a sign-in is used up and signs its owner in."""
        if not self.code_open("otp_login", asked, now):
            return Checked()
        with self._write() as con:
            if refused := _use_code(con, "otp_login", asked, now):
                return refused
            email = asked.email
            return Checked(user=_by_email(con, email, now) or _add_user(con, now, email, True))

    # ---- passwords ----

    def has_account(self, email: str) -> bool:
        """Whether a user has proven this address."""
        sql = "SELECT 1 FROM users WHERE email = ? AND email_verified = 1"
        return self._one(sql, (email,)) is not None

    def add_pending(
        self,
        code_id: str,
        earlier: str | None,
        email: str,
        password_hash: str,
        name: str | None,
        now: datetime,
    ) -> None:
        """What becomes an account once the code of this registration comes back. It takes the place
        of the one with the code ``earlier``."""
        with self._write() as con:
            con.execute(
                "DELETE FROM pending_registrations WHERE created_at < ? OR code_id = ?",
                (_at(now - KEEP_PENDING), earlier),
            )
            con.execute(
                "INSERT INTO pending_registrations (code_id, email, password_hash, display_name, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (code_id, email, password_hash, name, _at(now)),
            )

    def pending_password(self, email: str, now: datetime) -> str | None:
        """The hash of the last registration of this address that nobody has confirmed."""
        row = self._one(
            "SELECT password_hash FROM pending_registrations WHERE email = ? AND created_at > ? "
            "ORDER BY created_at DESC LIMIT 1",
            (email, _at(now - KEEP_PENDING)),
        )
        return None if row is None else str(row[0])

    def confirm_registration(self, asked: CodeTry, now: datetime) -> Checked:
        """The right code makes the account, or gives the one there is its new password: the code
        proves the mailbox, as it does for a reset."""
        if not self.code_open("register_verify", asked, now):
            return Checked()
        with self._write() as con:
            if refused := _use_code(con, "register_verify", asked, now):
                return refused
            pending = con.execute(
                "SELECT password_hash, display_name FROM pending_registrations WHERE code_id = ?",
                (asked.code_id,),
            ).fetchone()
            if pending is None:
                return Checked()
            user = _by_email(con, asked.email, now) or _add_user(con, now, asked.email, True)
            con.execute(
                "UPDATE users SET display_name = coalesce(display_name, ?) WHERE id = ?",
                (pending[1], user.id),
            )
            _set_password(con, user.id, asked.email, str(pending[0]), now)
            con.execute("DELETE FROM pending_registrations WHERE code_id = ?", (asked.code_id,))
            return Checked(user=_by_email(con, asked.email, now))

    def reset_password(self, asked: CodeTry, password_hash: str, now: datetime) -> Checked:
        """The right code gives the account a new password."""
        with self._write() as con:
            if refused := _use_code(con, "password_reset", asked, now):
                return refused
            user = _by_email(con, asked.email, now)
            if user is None:  # nobody was sent this code
                return Checked()
            _set_password(con, user.id, asked.email, password_hash, now)
            return Checked(user=_by_email(con, asked.email, now))

    def password_of(self, email: str) -> tuple[User, str] | None:
        """The user with this proven address and the hash of the password, if there is one."""
        row = self._one(
            f"SELECT {_USER}, p.password_hash FROM users u "
            "JOIN password_credentials p ON p.user_id = u.id "
            "WHERE u.email = ? AND u.email_verified = 1",
            (email,),
        )
        return None if row is None else (_user(row[:6]), str(row[6]))

    def begin_login(
        self,
        *,
        attempt_id: str,
        email_hash: str,
        ip_hash: str,
        now: datetime,
        window: timedelta,
        by_email: int,
        by_ip: int,
        all_by_ip: int,
    ) -> timedelta | None:
        """Count an attempt before the password is looked at, so parallel guesses get no more.

        Args:
            attempt_id: Names the attempt for :meth:`login_worked`.
            email_hash: Whose password is tried.
            ip_hash: From where.
            now: The time.
            window: How long an attempt counts.
            by_email: Failures for one ``email_hash``.
            by_ip: Failures for one ``ip_hash``.
            all_by_ip: Attempts for one ``ip_hash``, also the ones that worked: each costs a hash.

        Returns:
            ``None``, or how long to wait when a limit is reached; then nothing is counted.
        """
        with self._write() as con:
            con.execute("DELETE FROM login_attempts WHERE created_at <= ?", (_at(now - window),))
            waits = []
            for where, value, most in (
                ("email_hash = ? AND failed = 1", email_hash, by_email),
                ("ip_hash = ? AND failed = 1", ip_hash, by_ip),
                ("ip_hash = ?", ip_hash, all_by_ip),
            ):
                row = con.execute(
                    f"SELECT created_at FROM login_attempts WHERE {where} "
                    "ORDER BY created_at DESC LIMIT 1 OFFSET ?",
                    (value, most - 1),
                ).fetchone()
                if row is not None:
                    waits.append(datetime.fromisoformat(row[0]) + window - now)
            if waits:
                return max(waits)
            con.execute(
                "INSERT INTO login_attempts (id, email_hash, ip_hash, created_at) "
                "VALUES (?, ?, ?, ?)",
                (attempt_id, email_hash, ip_hash, _at(now)),
            )
        return None

    def login_worked(self, attempt_id: str, user_id: str, now: datetime) -> None:
        """It was no failure. The ones before still count."""
        with self._write() as con:
            con.execute("UPDATE login_attempts SET failed = 0 WHERE id = ?", (attempt_id,))
            con.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_at(now), user_id))

    # ---- identities ----

    def user_of(self, who: Identity, now: datetime) -> User:
        """The user of an identity: known already, linked by a verified address, or new."""
        email = who.email.lower() if who.email else None
        with self._write() as con:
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
        session_id: str,
        user: User,
        token_hash: str,
        now: datetime,
        life: timedelta,
        user_agent: str | None,
        ip_hash: str,
    ) -> bool:
        """A new session.

        Returns:
            ``False`` if the password was replaced since ``user`` was read: that ended all sessions,
            and one that was about to begin does not outlive them.
        """
        with self._write() as con:
            row = con.execute(f"SELECT {_USER} FROM users u WHERE u.id = ?", (user.id,)).fetchone()
            if row is None or _user(row).password_version != user.password_version:
                return False
            con.execute("DELETE FROM sessions WHERE expires_at < ?", (_at(now - KEEP_SESSIONS),))
            con.execute(
                "INSERT INTO sessions (id, user_id, refresh_token_hash, created_at, expires_at, "
                "user_agent, ip_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (session_id, user.id, token_hash, _at(now), _at(now + life), user_agent, ip_hash),
            )
            con.execute(
                "DELETE FROM sessions WHERE user_id = ? AND id NOT IN (SELECT id FROM sessions "
                "WHERE user_id = ? AND revoked_at IS NULL "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                (user.id, user.id, MAX_SESSIONS),
            )
        return True

    def session(self, session_id: str, now: datetime) -> Session | None:
        """A session that is neither revoked nor over."""
        row = self._one(f"SELECT {_USER}, s.arrived {_LIVE}", (session_id, _at(now)))
        return None if row is None else Session(_user(row[:6]), bool(row[6]))

    def arrived(self, session_id: str, token_hash: str) -> None:
        """The browser has the refresh token of the last renewal."""
        with self._write() as con:
            con.execute(
                "UPDATE sessions SET arrived = 1 WHERE id = ? AND refresh_token_hash = ?",
                (session_id, token_hash),
            )

    def holder(self, session_id: str, token_hash: str, now: datetime) -> User | None:
        """The user of a live session, if this is its refresh token or the one before. Changes
        nothing."""
        row = self._one(
            f"SELECT {_USER} {_LIVE} AND ? IN (s.refresh_token_hash, s.previous_token_hash)",
            (session_id, _at(now), token_hash),
        )
        return None if row is None else _user(row)

    def renew(
        self,
        session_id: str,
        token_hash: str,
        new_hash: str,
        now: datetime,
        grace: timedelta,
        lost: timedelta,
    ) -> Renewed | None:
        """Replace the refresh token of a session.

        Requests that were sent together all carry the old token. Within ``grace`` it still names
        the session, but does not replace the token again. Later it may do that only if the new
        token never arrived, for example because the page was closed, and only for the time
        ``lost``. Any other token means that somebody holds a copy, and the session ends for
        everybody.
        """
        if self.session(session_id, now) is None:
            return None
        with self._write() as con:
            row = con.execute(
                f"SELECT {_USER}, s.refresh_token_hash, s.previous_token_hash, s.rotated_at, "
                f"s.arrived {_LIVE}",
                (session_id, _at(now)),
            ).fetchone()
            if row is None:
                return None
            user, (current, previous, rotated_at, arrived) = _user(row[:6]), row[6:]
            if token_hash == previous:
                age = now - datetime.fromisoformat(rotated_at)
                if age <= grace:
                    return Renewed(user, rotated=False)
                again = not arrived and age <= lost
            else:
                again = token_hash == current
            if again:
                con.execute(
                    "UPDATE sessions SET refresh_token_hash = ?, previous_token_hash = ?, "
                    "rotated_at = ?, arrived = 0 WHERE id = ?",
                    (new_hash, token_hash, _at(now), session_id),
                )
                return Renewed(user, rotated=True)
            con.execute("UPDATE sessions SET revoked_at = ? WHERE id = ?", (_at(now), session_id))
        return None

    def revoke(self, now: datetime, session_id: str) -> None:
        """End a session."""
        with self._write() as con:
            con.execute(
                "UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (_at(now), session_id),
            )


def _has_purpose(con: sqlite3.Connection) -> bool:
    sql = "SELECT 1 FROM pragma_table_info('email_otp_codes') WHERE name = 'purpose'"
    return con.execute(sql).fetchone() is not None


def _open_code(purpose: Purpose, asked: CodeTry, now: datetime) -> tuple[object, ...]:
    return (asked.code_id, asked.email, purpose, _at(now), asked.max_attempts)


def _use_code(
    con: sqlite3.Connection, purpose: Purpose, asked: CodeTry, now: datetime
) -> Checked | None:
    """Count the attempt, then compare. ``None``: it is right, and used up.

    Both happen in the transaction of ``con``, so parallel guesses cannot get more attempts.
    """
    row = con.execute(_OPEN_CODE, _open_code(purpose, asked, now)).fetchone()
    if row is None:
        return Checked()
    stored, attempts = str(row[0]), int(row[1]) + 1
    right = compare_digest(stored, asked.code_hash)
    done = _at(now) if right or attempts >= asked.max_attempts else None
    con.execute(
        "UPDATE email_otp_codes SET attempts = ?, consumed_at = ? WHERE id = ?",
        (attempts, done, asked.code_id),
    )
    return None if right else Checked(attempts_left=asked.max_attempts - attempts or None)


def _set_password(
    con: sqlite3.Connection, user_id: str, email: str, password_hash: str, now: datetime
) -> None:
    """A new password ends all sessions and codes from before it.

    Whoever else has asked for a code or begun a registration must not learn of it. So the
    registrations stay, and the codes are not closed: no number is right any more.
    """
    con.execute(
        "INSERT INTO password_credentials (user_id, password_hash, version, updated_at) "
        "VALUES (?, ?, 1, ?) ON CONFLICT (user_id) DO UPDATE SET "
        "password_hash = excluded.password_hash, version = version + 1, "
        "updated_at = excluded.updated_at",
        (user_id, password_hash, _at(now)),
    )
    con.execute(
        "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
        (_at(now), user_id),
    )
    con.execute(
        "UPDATE email_otp_codes SET code_hash = '' WHERE email = ? AND consumed_at IS NULL",
        (email,),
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
