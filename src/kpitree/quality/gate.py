"""DQ gate: ordered error rules with quarantine, R08 warnings, R09 alerts (KB §3.11).

The gate works on views and tables that the ETL prepares in the same DuckDB connection:
``bronze_bookings`` (all committed batches), ``dim_tariffs`` and ``dim_fleet`` (derived SCD2).
It never reads the ground truth.

Error rules run in :data:`~kpitree.contracts.pipeline.ERROR_RULE_ORDER`. A row is rejected by
the first rule it fails and later rules do not see it, so a clean row is never blamed for
overlapping or duplicating a row that is itself defective.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import duckdb

from kpitree.common.db import BUSINESS_TZ, scalar
from kpitree.common.sql import statement
from kpitree.contracts.pipeline import DQ_RULES_BY_CODE, ERROR_RULE_ORDER

PACKAGE = "kpitree.quality"
FILE = "rules.sql"


@dataclass(frozen=True)
class GateResult:
    """Rows rejected per rule (in application order) and rows left."""

    rejected: dict[str, int]
    accepted: int


def rule_sql(code: str) -> str:
    """Text of one rule's query (for the Explain drawer and the docs)."""
    return statement(PACKAGE, FILE, code.lower())


def apply_error_rules(con: duckdb.DuckDBPyConnection, *, currency: str) -> GateResult:
    """Run the error rules over ``bronze_bookings``.

    Creates temp tables ``dq_candidates`` (rows still accepted, with ``booking_date``) and
    ``dq_hits`` (``extract_seq``, ``rule_code``, ``reason``).

    Args:
        con: Connection holding ``bronze_bookings``, ``dim_tariffs`` and ``dim_fleet``.
        currency: The single valid currency code (R05).
    """
    con.execute(statement(PACKAGE, FILE, "candidates"), {"tz": BUSINESS_TZ})
    con.execute(
        "CREATE OR REPLACE TEMP TABLE dq_hits "
        "(extract_seq BIGINT NOT NULL, rule_code VARCHAR NOT NULL, reason VARCHAR NOT NULL)"
    )
    rejected: dict[str, int] = {}
    for code in ERROR_RULE_ORDER:
        sql = rule_sql(code)
        params = {"currency": currency} if code == "R05" else None
        con.execute(
            f"INSERT INTO dq_hits SELECT extract_seq, $code, reason FROM ({sql})",
            {"code": code, **(params or {})},
        )
        con.execute(
            "DELETE FROM dq_candidates WHERE extract_seq IN "
            "(SELECT extract_seq FROM dq_hits WHERE rule_code = $code)",
            {"code": code},
        )
        rejected[code] = int(
            scalar(con, "SELECT count(*) FROM dq_hits WHERE rule_code = $code", {"code": code})
        )
    accepted = int(scalar(con, "SELECT count(*) FROM dq_candidates"))
    return GateResult(rejected, accepted)


def warning_sql() -> str:
    """Text of the R08 warning query."""
    return statement(PACKAGE, FILE, "r08")


def r08_params(max_discount: Decimal, max_markup: Decimal, tolerance: Decimal) -> dict[str, object]:
    """Bound parameters of the R08 query."""
    return {"max_discount": max_discount, "max_markup": max_markup, "tolerance": tolerance}


def rule_meta(code: str) -> tuple[str, str]:
    """``(name, severity)`` of a rule."""
    rule = DQ_RULES_BY_CODE[code]
    return rule.name, rule.severity
