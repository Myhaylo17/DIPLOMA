"""Response pieces shared by several endpoints."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from pydantic import BaseModel

from kpitree.metrics.decomposition import Notice
from kpitree.metrics.sql import Period, Query


class PeriodOut(BaseModel):
    """Half-open range of business dates ``[start, end)``."""

    start: date
    end: date
    days: int


class NoticeOut(BaseModel):
    """A non-fatal remark on a result (``code`` is stable, ``message`` is for people)."""

    code: str
    message: str
    context: dict[str, Any]


class QueryOut(BaseModel):
    """A generated query: text and bound parameters, shown separately (KB §6.1)."""

    name: str
    sql: str
    parameters: dict[str, Any]


def period_out(p: Period) -> PeriodOut:
    """API form of a period."""
    return PeriodOut(start=p.start, end=p.end, days=p.days)


def notices_out(notices: tuple[Notice, ...] | list[Notice]) -> list[NoticeOut]:
    """API form of service notices."""
    return [NoticeOut(code=n.code, message=n.message, context=_plain(n.context)) for n in notices]


def _plain(value: Mapping[str, object]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in value.items():
        if isinstance(v, date):
            out[k] = v.isoformat()
        elif isinstance(v, int | float | bool | str) or v is None:
            out[k] = v
        elif isinstance(v, Mapping):
            out[k] = _plain(v)
        elif isinstance(v, list | tuple):
            out[k] = [x.isoformat() if isinstance(x, date) else x for x in v]
        else:
            out[k] = str(v)
    return out


def plain(value: Mapping[str, object]) -> dict[str, Any]:
    """JSON-safe copy of a parameter mapping (dates become ISO text)."""
    return _plain(value)


def query_out(name: str, query: Query) -> QueryOut:
    """API form of a generated query."""
    return QueryOut(name=name, sql=query.sql, parameters=_plain(query.params))
