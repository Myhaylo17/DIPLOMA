"""E2: how far does valuing the past at today's versions distort it? (KB §4.4)

Three audits of the profile (A-029, ADR-0020), each over the whole history and over the last 12
complete months: tariffs (billing days x price per day of completed bookings), cost rules (profit)
and fleet (booking value by class and branch). For each one the script stores the point-in-time
value, the value of the naive method (the version that is current today) and the difference
``naive - pit``, in total, by class, by branch and by month.

The audits run through the same service as the PIT Audit page. As a check of that service the same
totals are computed a second time with separate SQL that takes the versions from the generator's
ground truth (``*_versions_true``) instead of the derived SCD2 tables; the two must agree to the
cent.

Run: ``uv run python experiments/e2_pit_audit.py [--db data/gold/analytic.duckdb ...]``. The ground
truth is read from ``data/ground_truth/<run id>``. One result file per database, written by
:mod:`_store`. Exit code 1 if the cross-check fails.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
from _store import provenance, source_line, store

from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.metrics.audit import AuditResult, pit_audit
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period
from kpitree.metrics.whatif import add_months, months_available

CENT = 0.005  # agreement of two sums of money that are exact to the cent

# Versions come from the ground truth here; the facts come from the published tables.
CROSS_CHECK = {
    "tariffs": """
        SELECT sum(f.billing_days * p.price_per_day)::DOUBLE,
               sum(f.billing_days * c.price_per_day)::DOUBLE
        FROM fact_bookings f
        JOIN tariff_true p ON p.class_id = f.class_id AND p.branch_id = f.branch_id
             AND f.booking_date >= p.valid_from AND f.booking_date < p.valid_to
        JOIN tariff_true c ON c.class_id = f.class_id AND c.branch_id = f.branch_id
             AND c.is_current
        WHERE f.status = 'completed' AND f.booking_date >= $a AND f.booking_date < $b
    """,
    "costs": """
        WITH d AS (
          SELECT g.*, p AS pit, c AS cur FROM gold_kpi_daily g
          JOIN cost_true p ON p.class_id = g.class_id AND p.branch_id = g.branch_id
               AND g.date >= p.valid_from AND g.date < p.valid_to
          JOIN cost_true c ON c.class_id = g.class_id AND c.branch_id = g.branch_id
               AND c.is_current
          WHERE g.date >= $a AND g.date < $b)
        SELECT sum(revenue - round(bookings_count * pit.variable_cost_per_rental, 2)
                   - round(revenue * pit.maintenance_pct, 2)
                   - round(available_days::DECIMAL(18, 6)
                           * (pit.dpu_per_day + pit.fixed_daily_overhead), 2))::DOUBLE,
               sum(revenue - round(bookings_count * cur.variable_cost_per_rental, 2)
                   - round(revenue * cur.maintenance_pct, 2)
                   - round(available_days::DECIMAL(18, 6)
                           * (cur.dpu_per_day + cur.fixed_daily_overhead), 2))::DOUBLE
        FROM d
    """,
    # Value of the bookings that the naive method moves to another class or branch.
    "fleet": """
        WITH last AS (SELECT vehicle_id, arg_max(class_id, version) AS class_id,
                             arg_max(branch_id, version) AS branch_id
                      FROM fleet_true GROUP BY vehicle_id)
        SELECT sum(f.price_total)::DOUBLE,
               coalesce(sum(f.price_total) FILTER (
                 WHERE f.class_id <> l.class_id OR f.branch_id <> l.branch_id), 0)::DOUBLE
        FROM fact_bookings f JOIN last l USING (vehicle_id)
        WHERE f.status = 'completed' AND f.pickup_date >= $a AND f.pickup_date < $b
    """,
}


def _row(pit: float, naive: float) -> dict[str, float | None]:
    diff = naive - pit
    return {
        "pit": round(pit, 2),
        "naive": round(naive, 2),
        "difference": round(diff, 2) + 0.0,  # no "-0.00"
        "relative": diff / abs(pit) if pit else None,
    }


def summary(result: AuditResult) -> dict[str, Any]:
    """Totals and the breakdowns of one audit over one period."""
    c = result.comparison
    months: dict[str, list[float]] = {}
    for cell, pit, naive in zip(result.cells, c.pit, c.naive, strict=True):
        m = months.setdefault(str(cell[0])[:7], [0.0, 0.0])
        m[0] += float(pit)
        m[1] += float(naive)
    out: dict[str, Any] = {
        "total": _row(c.total_pit, c.total_naive),
        "cells": len(result.cells),
        "cells_that_differ": int((abs(c.difference) >= CENT).sum()),
        "largest_relative_month": None,
        "unmatched_quantity": float(sum(result.unmatched_quantity)),
        "by_month": {m: _row(*v) for m, v in sorted(months.items())},
    }
    rows = [r for r in out["by_month"].items() if r[1]["relative"] is not None]
    if rows:
        out["largest_relative_month"] = max(rows, key=lambda r: abs(r[1]["relative"]))[0]
    for key in result.keys:
        out[f"by_{key}"] = {k: _row(*v) for k, v in result.by(key).items()}
    if result.components:
        out["components"] = {k.id: _row(k.pit, k.naive) for k in result.components}
    if result.moves_query is not None:
        moved = float(sum(m.value for m in result.moves))
        out["moved"] = {
            "value": round(moved, 2),
            "share_of_value": moved / c.total_pit if c.total_pit else None,
            "vehicles": len({m.entity for m in result.moves}),
            "bookings": sum(m.records for m in result.moves),
        }
    return out


def cross_check(
    con: duckdb.DuckDBPyConnection, audit: str, period: Period, found: dict[str, Any]
) -> dict[str, Any]:
    """The same totals from the true versions, and whether they agree to the cent."""
    a, b = con.execute(CROSS_CHECK[audit], {"a": period.start, "b": period.end}).fetchall()[0]
    second = found["moved"]["value"] if audit == "fleet" else found["total"]["naive"]
    gaps = (abs(a - found["total"]["pit"]), abs(b - second))
    return {"pit": a, "naive_or_moved": b, "gaps": gaps, "agrees": max(gaps) < CENT}


def measure(path: Path, truth_root: Path, settings: Settings) -> dict[str, Any]:
    """All audits of one database."""
    catalog = Catalog.load(
        settings.registry_path, settings.profiles_dir / f"{settings.profile}.yaml"
    )
    truth_con = db.connect(settings=settings)
    con = db.connect(path, read_only=True, settings=settings)
    try:
        meta = dict(con.execute("SELECT key, value FROM etl_meta").fetchall())
        truth = truth_root / meta["run_id"]
        for name in ("tariff", "cost", "fleet"):
            file = truth / f"{name}_versions_true.parquet"
            con.register(f"{name}_true", truth_con.read_parquet(file.as_posix()).to_arrow_table())
        _, end = months_available(con, catalog)
        whole = Period(
            date.fromisoformat(meta["first_date"]),
            date.fromisoformat(meta["as_of"]) + timedelta(days=1),
        )
        periods = {"whole_history": whole, "last_12_months": Period(add_months(end, -12), end)}
        audits: dict[str, Any] = {}
        for audit in catalog.profile.audit:
            audits[audit] = {}
            for label, period in periods.items():
                found = summary(pit_audit(con, catalog, audit, period))
                found["cross_check"] = cross_check(con, audit, period, found)
                audits[audit][label] = found
    finally:
        con.close()
        truth_con.close()
    return {
        "experiment": "E2",
        "data": catalog.profile.data_label,
        "run_id": meta["run_id"],
        "content_hash": meta["content_hash"],
        "periods": {k: [p.start.isoformat(), p.end.isoformat()] for k, p in periods.items()},
        "audits": audits,
        "cross_check_agrees": all(
            f["cross_check"]["agrees"] for a in audits.values() for f in a.values()
        ),
        **provenance(),
    }


VALUE = {"tariffs": "revenue at tariff", "costs": "profit", "fleet": "booking value"}


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{x:+.2%}"


def markdown(r: dict[str, Any]) -> str:
    """The report for a reader."""
    lines = [
        f"# E2: PIT against naive, {r['run_id']} ({r['data']})",
        "",
        source_line(r),
        "",
        "Naive: every past record valued at the version that is current today. Difference = naive "
        "minus PIT, UAH.",
        "",
        "| Audit | Period | Value | PIT | Naive | Difference | Relative |",
        "|---|---|---|---|---|---|---|",
    ]
    for audit, by_period in r["audits"].items():
        for label, f in by_period.items():
            t = f["total"]
            start, end = r["periods"][label]
            lines.append(
                f"| {audit} | {start} to {end} (excl.) | {VALUE.get(audit, audit)} | {t['pit']:,.2f} "
                f"| {t['naive']:,.2f} | {t['difference']:+,.2f} | {_pct(t['relative'])} |"
            )
    lines += ["", "Fleet keeps the total by construction; what moves is the split:", ""]
    for label, f in r["audits"].get("fleet", {}).items():
        m = f["moved"]
        lines.append(
            f"- {label}: {m['value']:,.2f} UAH ({m['share_of_value']:.2%}) of {m['bookings']:,} "
            f"bookings of {m['vehicles']:,} vehicles go to another class or branch."
        )
    for audit, by_period in r["audits"].items():
        f = by_period["whole_history"]
        lines += ["", f"## {audit}, whole history", ""]
        if "components" in f:
            lines += [
                "| Component | PIT | Naive | Difference | Relative |",
                "|---|---|---|---|---|",
            ]
            lines += [
                f"| {k} | {v['pit']:,.2f} | {v['naive']:,.2f} | {v['difference']:+,.2f} | {_pct(v['relative'])} |"
                for k, v in f["components"].items()
            ]
            lines.append("")
        lines += ["| Class | PIT | Naive | Difference | Relative |", "|---|---|---|---|---|"]
        lines += [
            f"| {k} | {v['pit']:,.2f} | {v['naive']:,.2f} | {v['difference']:+,.2f} | {_pct(v['relative'])} |"
            for k, v in f["by_class"].items()
        ]
        worst = f["largest_relative_month"]
        if worst is not None and audit != "fleet":
            v = f["by_month"][worst]
            lines += [
                "",
                f"Month with the largest relative distortion: {worst}, {v['difference']:+,.2f} UAH "
                f"({_pct(v['relative'])}).",
            ]
    lines += [
        "",
        "Cross-check (separate SQL with the versions of the ground truth): "
        + ("all totals agree to the cent." if r["cross_check_agrees"] else "**DOES NOT AGREE**."),
    ]
    return "\n".join(lines)


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, nargs="*", default=[], help="published databases")
    args = parser.parse_args()
    settings = Settings()
    ok = True
    for path in args.db or [settings.analytic_db]:
        report = measure(path, settings.data_dir / "ground_truth", settings)
        text = markdown(report)
        print(text)
        print(f"-> {store('e2_pit_' + report['run_id'], report, text)}\n")
        ok &= report["cross_check_agrees"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
