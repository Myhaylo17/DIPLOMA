"""Data-quality service: Health Score, Sankey data and the quarantine (KB §3.11, §5, page 6).

Reads the DQ tables published with gold. Health Score = 1 - quarantined / received per batch;
the SLA line is 98 % (KB §3.11). A negative margin is an alert on gold (R09), never a data error.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

import duckdb

from kpitree.common.errors import RequestError
from kpitree.common.sql import statement
from kpitree.common.values import Decimal as DecimalSign
from kpitree.common.values import number_sql, whole_sql
from kpitree.contracts.ingest import FlatIngest
from kpitree.contracts.pipeline import DqRule
from kpitree.metrics.models import QualityDef
from kpitree.metrics.sql import Query

HEALTH_SLA: Final[float] = 0.98
_FILE = "quality.sql"


def _q(name: str, params: dict[str, object] | None = None) -> Query:
    return Query(statement("kpitree.metrics", _FILE, name, folder="queries"), params or {})


def _run(con: duckdb.DuckDBPyConnection, query: Query) -> list[tuple[Any, ...]]:
    return con.execute(query.sql, dict(query.params)).fetchall()


@dataclass(frozen=True)
class BatchRow:
    """Counts of one bronze batch of bookings."""

    batch_id: str
    rows_in: int
    rows_ok: int
    rows_warned: int
    rows_quarantined: int
    health_score: float | None


@dataclass(frozen=True)
class QualitySummary:
    """Health and Sankey inputs for one batch, or for all batches.

    Attributes:
        batch_id: The selected batch, or ``None`` for all.
        batches: Every batch, oldest first.
        selected: Counts of the selection (sums over the batches when ``batch_id`` is ``None``).
        rules: The rule catalog.
        quarantined_by_rule: Rows quarantined per error rule.
        warned_by_rule: Rows flagged per warning rule.
        alert_cells: Segment-months with negative profit (R09).
        total_cells: Segment-months in gold.
        queries: Executed queries.
    """

    batch_id: str | None
    batches: tuple[BatchRow, ...]
    selected: BatchRow
    rules: tuple[DqRule, ...]
    quarantined_by_rule: dict[str, int]
    warned_by_rule: dict[str, int]
    alert_cells: int
    total_cells: int
    queries: tuple[tuple[str, Query], ...]


def _score(rows_in: int, quarantined: int) -> float | None:
    return 1.0 - quarantined / rows_in if rows_in else None


def quality_summary(
    con: duckdb.DuckDBPyConnection, batch_id: str | None, rules: tuple[DqRule, ...]
) -> QualitySummary:
    """Health Score and counts per rule of the profile's catalog ``rules``.

    Raises:
        RequestError: if ``batch_id`` is not a batch.
    """
    q_batches = _q("batches")
    batches = tuple(
        BatchRow(str(r[0]), int(r[1]), int(r[2]), int(r[3]), int(r[4]), r[5])
        for r in _run(con, q_batches)
    )
    if batch_id is not None and batch_id not in {b.batch_id for b in batches}:
        raise RequestError("unknown batch", batch_id=batch_id)
    chosen = [b for b in batches if batch_id in (None, b.batch_id)]
    rows_in = sum(b.rows_in for b in chosen)
    quarantined = sum(b.rows_quarantined for b in chosen)
    selected = BatchRow(
        batch_id or "all",
        rows_in,
        sum(b.rows_ok for b in chosen),
        sum(b.rows_warned for b in chosen),
        quarantined,
        _score(rows_in, quarantined),
    )
    params: dict[str, object] = {"batch_id": batch_id}
    q_quarantine, q_warnings, q_alerts = (
        _q("quarantine_by_rule", params),
        _q("warnings_by_rule", params),
        _q("alerts"),
    )
    alerts, cells = _run(con, q_alerts)[0]
    return QualitySummary(
        batch_id=batch_id,
        batches=batches,
        selected=selected,
        rules=rules,
        quarantined_by_rule={str(r[0]): int(r[1]) for r in _run(con, q_quarantine)},
        warned_by_rule={str(r[0]): int(r[1]) for r in _run(con, q_warnings)},
        alert_cells=int(alerts),
        total_cells=int(cells),
        queries=(
            ("batches", q_batches),
            ("quarantine_by_rule", q_quarantine),
            ("warnings_by_rule", q_warnings),
            ("alerts", q_alerts),
        ),
    )


@dataclass(frozen=True)
class QuarantineRow:
    """One rejected source row with its raw payload."""

    batch_id: str
    detected_batch_id: str
    source_table: str
    extract_seq: int
    booking_id: int
    rule_code: str
    rule_name: str
    severity: str
    reason: str
    raw_payload: dict[str, Any]
    detected_at: datetime


@dataclass(frozen=True)
class QuarantinePage:
    """A page of the quarantine."""

    total: int
    limit: int
    offset: int
    rows: tuple[QuarantineRow, ...]
    query: Query


def quarantine_page(
    con: duckdb.DuckDBPyConnection,
    *,
    batch_id: str | None,
    rule_code: str | None,
    limit: int,
    offset: int,
    rules: tuple[DqRule, ...],
) -> QuarantinePage:
    """Rows of the quarantine in extract order.

    Raises:
        RequestError: for an unknown rule, a negative offset or a limit outside 1-500.
    """
    if rule_code is not None and rule_code not in {r.code for r in rules}:
        raise RequestError("unknown rule", rule_code=rule_code)
    if not 1 <= limit <= 500 or offset < 0:
        raise RequestError("limit must be 1-500 and offset not negative")
    if batch_id is not None and batch_id not in {str(r[0]) for r in _run(con, _q("batches"))}:
        raise RequestError("unknown batch", batch_id=batch_id)
    flt: dict[str, object] = {"batch_id": batch_id, "rule_code": rule_code}
    total = int(_run(con, _q("quarantine_count", flt))[0][0])
    query = _q("quarantine_page", {**flt, "limit": limit, "offset": offset})
    rows = []
    for r in _run(con, query):
        try:
            payload = json.loads(r[9])
            if not isinstance(payload, dict):
                payload = {"value": payload}
        except ValueError:
            payload = {"_unparsed": str(r[9])}
        rows.append(
            QuarantineRow(
                str(r[0]),
                str(r[1]),
                str(r[2]),
                int(r[3]),
                int(r[4]),
                str(r[5]),
                str(r[6]),
                str(r[7]),
                str(r[8]),
                payload,
                r[10],
            )
        )
    return QuarantinePage(total, limit, offset, tuple(rows), query)


@dataclass(frozen=True)
class RejectedValue:
    """Rejected rows by whether they can be valued.

    Attributes:
        value: Sum of amount x quantity over the valued rows; ``None`` when there are none.
        rows_valued: Rows with a usable amount in the profile's currency.
        rows_other_currency: Rows in another currency, or without one.
        rows_no_amount: Rows whose amount or quantity is missing, unreadable or negative.
    """

    value: Decimal | None
    rows_valued: int
    rows_other_currency: int
    rows_no_amount: int


@dataclass(frozen=True)
class QuarantineValue:
    """Value carried by the rejected rows, in total and per rule (ADR-0021).

    Attributes:
        total: All rejected rows of the selection.
        rules: ``(rule_code, counts)`` in the order of ``rules``; only rules with rejected rows.
        query: The executed query.
    """

    total: RejectedValue
    rules: tuple[tuple[str, RejectedValue], ...]
    query: Query


def _payload(parameter: str) -> str:
    """Text of the payload field whose JSON path is the bound ``parameter``."""
    return f"json_extract_string(payload, CAST(${parameter} AS VARCHAR))"


def payload_terms(quality: QualityDef, ingest: FlatIngest | None) -> dict[str, str]:
    """The parts of ``quality.sql`` and ``blast.sql`` that read numbers and words of a payload.

    Numbers are plain SQL literals, or written as people do (``1 234,50``) when the profile's
    ``ingest`` section is ``lenient``; they are then read exactly as the pipeline read them.
    """
    sign: DecimalSign | None = ingest.decimal if ingest is not None and ingest.lenient else None
    terms = []
    for i in range(len(quality.quantity_fields)):
        text = _payload(f"quantity_path_{i}")
        if sign is not None:
            text = whole_sql(number_sql(text, sign))
        terms.append(f"CAST(TRY_CAST({text} AS INTEGER) AS BIGINT)")
    amount, counted = _payload("amount_path"), f"trim({_payload('counted_path')})"
    if sign is not None:
        amount, counted = number_sql(amount, sign), f"lower({counted})"
    return {
        "quantity": " + ".join(terms) or "1",
        "amount": f"TRY_CAST({amount} AS DECIMAL(18, 2))",
        "counted": counted,
    }


def fill(text: str, terms: Mapping[str, str]) -> str:
    """The statement with its ``{name}`` parts put in (constant SQL from :func:`payload_terms`)."""
    for name, term in terms.items():
        text = text.replace(f"{{{name}}}", term)
    return text


def quarantine_value(
    con: duckdb.DuckDBPyConnection,
    batch_id: str | None,
    quality: QualityDef,
    currency: str,
    rules: tuple[DqRule, ...],
    ingest: FlatIngest | None = None,
) -> QuarantineValue:
    """Value of the rejected rows of ``batch_id`` (all batches when ``None``).

    The fields are JSON keys of the raw payload, bound as ``$.<field>`` paths; the text of the
    query depends only on how many quantity fields there are and how ``ingest`` reads numbers.
    """
    text = statement("kpitree.metrics", _FILE, "quarantine_value", folder="queries")
    params: dict[str, object] = {
        "batch_id": batch_id,
        "amount_path": f"$.{quality.amount_field}",
        "currency_path": f"$.{quality.currency_field}" if quality.currency_field else None,
        "currency": currency,
        **{f"quantity_path_{i}": f"$.{f}" for i, f in enumerate(quality.quantity_fields)},
    }
    query = Query(fill(text, payload_terms(quality, ingest)), params)
    order = {r.code: i for i, r in enumerate(rules)}
    rows = sorted(_run(con, query), key=lambda r: (order.get(str(r[0]), len(order)), str(r[0])))
    per_rule = tuple(
        (str(r[0]), RejectedValue(r[1], int(r[2]), int(r[3]), int(r[4]))) for r in rows
    )
    valued = sum(c.rows_valued for _, c in per_rule)
    total = RejectedValue(
        sum((c.value for _, c in per_rule if c.value is not None), Decimal(0)) if valued else None,
        valued,
        sum(c.rows_other_currency for _, c in per_rule),
        sum(c.rows_no_amount for _, c in per_rule),
    )
    return QuarantineValue(total, per_rule, query)
