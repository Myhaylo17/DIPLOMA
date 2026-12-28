"""Failures of the sign-in. The messages are written for people and name nobody."""

from __future__ import annotations


class AuthError(Exception):
    """A refusal with a stable code; ``retry_after`` in seconds, ``attempts_left`` for a code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retry_after: int | None = None,
        attempts_left: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.attempts_left = attempts_left
