"""Typed exception hierarchy. Errors carry context (batch id, rule, file)."""

from __future__ import annotations


class KpiTreeError(Exception):
    """Root of all project errors.

    Args:
        message: Human-readable description.
        **context: Structured context such as ``batch_id``, ``rule`` or ``file``.
    """

    def __init__(self, message: str, **context: object) -> None:
        super().__init__(message)
        self.message = message
        self.context: dict[str, object] = dict(context)

    def __str__(self) -> str:
        if not self.context:
            return self.message
        details = ", ".join(f"{k}={v!r}" for k, v in sorted(self.context.items()))
        return f"{self.message} [{details}]"


class ConfigError(KpiTreeError):
    """Invalid or missing configuration, profile or registry."""


class ContractError(KpiTreeError):
    """Data does not satisfy a schema contract."""


class DataQualityError(KpiTreeError):
    """A data-quality gate failed at batch level."""


class EngineError(KpiTreeError):
    """Invalid input to the analytics engine (e.g. shape mismatch)."""


class RequestError(KpiTreeError):
    """A request cannot be served: unknown metric or dimension, period without data."""
