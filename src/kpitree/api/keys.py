"""``explain_key``: a deterministic, URL-safe description of how to recompute one number.

Format: ``<kind>:<name>=<value>:...:n=<node>`` with the parameters sorted by name and ``n`` (the
node: which number of the response) last. Values are percent-encoded, so they never contain
``:`` or ``=``. A key is not a lookup into server state: ``GET /lineage/explain/{key}`` parses it,
checks it against an allow-list and runs the same service again (ADR-0017). Nothing from a key is
ever put into SQL text.
"""

from __future__ import annotations

import base64
import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any
from urllib.parse import quote, unquote

from pydantic import BaseModel, ConfigDict

from kpitree.api.errors import ApiError
from kpitree.metrics.sql import Period

_KIND = re.compile(r"^[a-z][a-z_]{0,31}$")
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,15}$")
_VALUE = re.compile(r"^[A-Za-z0-9_.,+%~@\-]{0,2048}$")
_NODE = re.compile(r"^[A-Za-z0-9_.\-]{1,160}$")


class Num(BaseModel):
    """A number of a response with the key that explains it (KB §5)."""

    model_config = ConfigDict(allow_inf_nan=False)

    value: float
    explain_key: str


def finite(value: float | None) -> float | None:
    """``None`` for ``None``, NaN and infinities (JSON has no representation for them)."""
    if value is None or not math.isfinite(value):
        return None
    return float(value)


def quote_value(value: str) -> str:
    """Percent-encode a value so that it passes :data:`_VALUE`."""
    return quote(value, safe="").replace("~", "%7E")


def encode_json(value: Any) -> str:
    """Compact, sorted JSON as unpadded URL-safe base64 (for request bodies in keys)."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def decode_json(text: str) -> Any:
    """Inverse of :func:`encode_json`.

    Raises:
        ApiError: 422 ``invalid_explain_key`` if the text is not valid.
    """
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.") from exc


def encode_filters(filters: Mapping[str, Sequence[str]]) -> str:
    """``class@SUV,ECON+branch@BR01`` (dimension ids sorted, values sorted and unique)."""
    parts = []
    for dim in sorted(filters):
        values = ",".join(quote_value(v) for v in sorted(set(filters[dim])))
        parts.append(f"{dim}@{values}")
    return "+".join(parts)


def decode_filters(text: str) -> dict[str, list[str]]:
    """Inverse of :func:`encode_filters` (empty text is no filter)."""
    out: dict[str, list[str]] = {}
    if not text:
        return out
    for part in text.split("+"):
        dim, sep, values = part.partition("@")
        if not sep or not dim or not values:
            raise ApiError(422, "invalid_explain_key", "The explain key is not valid.")
        out[dim] = [unquote(v) for v in values.split(",")]
    return out


class KeyMaker:
    """Builds the keys of one response: shared kind and parameters, one node per number."""

    def __init__(self, kind: str, **params: str) -> None:
        if not _KIND.fullmatch(kind):
            raise ValueError(f"bad key kind {kind!r}")
        for name, value in params.items():
            if not _NAME.fullmatch(name) or name == "n":
                raise ValueError(f"bad key parameter name {name!r}")
            if not _VALUE.fullmatch(value):
                raise ApiError(
                    422,
                    "invalid_request",
                    "A request value is too long or has characters that cannot be explained.",
                    details={"parameter": name},
                )
        self.kind = kind
        self.params = dict(params)
        self._prefix = kind + "".join(f":{k}={params[k]}" for k in sorted(params))

    def key(self, node: str) -> str:
        """Key of the number ``node``."""
        if not _NODE.fullmatch(node):
            raise ValueError(f"bad key node {node!r}")
        return f"{self._prefix}:n={node}"

    def num(self, value: float, node: str) -> Num:
        """A number with its key (the value must be finite)."""
        return Num(value=float(value), explain_key=self.key(node))

    def opt(self, value: float | None, node: str) -> Num | None:
        """A number, or ``None`` when the value is missing or not finite."""
        v = finite(value)
        return None if v is None else self.num(v, node)


class ParsedKey(BaseModel):
    """A parsed explain key."""

    kind: str
    params: dict[str, str]
    node: str


def parse_key(key: str) -> ParsedKey:
    """Parse and validate a key.

    Raises:
        ApiError: 422 ``invalid_explain_key`` for any deviation from the format.
    """
    bad = ApiError(422, "invalid_explain_key", "The explain key is not valid.")
    kind, *fields = key.split(":")
    if not _KIND.fullmatch(kind) or not fields:
        raise bad
    params: dict[str, str] = {}
    for field in fields:
        name, sep, value = field.partition("=")
        if not sep or not _NAME.fullmatch(name) or not _VALUE.fullmatch(value) or name in params:
            raise bad
        params[name] = value
    node = params.pop("n", "")
    if not _NODE.fullmatch(node) or fields[-1] != f"n={node}" or list(params) != sorted(params):
        raise bad
    return ParsedKey(kind=kind, params=params, node=node)


def collect_nums(value: object) -> dict[str, float]:
    """Node to value for every :class:`Num` inside a response (models, lists, dicts).

    Used by Explain: the endpoint builds its response again from the key and the number is looked
    up by the node of its own key, so a key can only ever point at a number the response has.
    """
    out: dict[str, float] = {}

    def walk(item: object) -> None:
        if isinstance(item, Num):
            out[item.explain_key.rsplit(":n=", 1)[1]] = item.value
        elif isinstance(item, BaseModel):
            for name in type(item).model_fields:
                walk(getattr(item, name))
        elif isinstance(item, dict):
            for v in item.values():
                walk(v)
        elif isinstance(item, list | tuple):
            for v in item:
                walk(v)

    walk(value)
    return out


def period_text(p: Period) -> str:
    """``2025-10-01..2025-11-01`` (half-open)."""
    return f"{p.start.isoformat()}..{p.end.isoformat()}"


def parse_period(text: str) -> Period:
    """Inverse of :func:`period_text`.

    Raises:
        ApiError: 422 ``invalid_explain_key``.
    """
    start, sep, end = text.partition("..")
    try:
        if not sep:
            raise ValueError(text)
        return Period(date.fromisoformat(start), date.fromisoformat(end))
    except ValueError as exc:
        raise ApiError(422, "invalid_explain_key", "The explain key is not valid.") from exc
