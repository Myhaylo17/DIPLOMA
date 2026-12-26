"""Compare a finished ETL run with the generator's ground truth (Phase 2 gate, E1 for DQ).

Reads only ``silver/<run>/`` (what the pipeline produced) and ``ground_truth/<run>/``. The
pipeline itself never reads the ground truth; this module exists to measure it.

Checks:
    E1 DQ recall and precision per rule against ``defects.parquet`` (target >= 99%).
    E2 Silver bookings equal ``bookings_clean`` exactly (raw columns, content hash and EXCEPT).
    E3 Derived SCD2 equals ``*_versions_true`` (content hash and EXCEPT).
    E4 R08 warnings against the planted price overrides.
    E5 Revenue reconciles: sum of prorated revenue equals completed revenue within 0.01.
    E6 Gold against the noise-free ``expected_gold`` (reported, not a pass/fail target) and R09
       alerts against expected negative-margin cells.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from kpitree.common import db
from kpitree.common.db import fetch_one, scalar
from kpitree.common.sql import ident
from kpitree.contracts import pipeline as pc
from kpitree.contracts import schemas
from kpitree.contracts.schemas import TableSpec
from kpitree.etl.io import hash_query, select_ordered
from kpitree.etl.paths import RunPaths

TARGET = 0.99


@dataclass
class Check:
    """One verification result."""

    code: str
    title: str
    passed: bool
    detail: str
    numbers: dict[str, Any] = field(default_factory=dict)


@dataclass
class Report:
    """All checks of a run."""

    run_id: str
    checks: list[Check]

    @property
    def ok(self) -> bool:
        """True when every check passed."""
        return all(c.passed for c in self.checks)

    def render(self) -> str:
        """Human-readable report."""
        lines = [f"ETL verification of {self.run_id}"]
        for c in self.checks:
            lines.append(f"  [{'PASS' if c.passed else 'FAIL'}] {c.code} {c.title}: {c.detail}")
        lines.append("Result: " + ("all checks passed" if self.ok else "FAILED"))
        return "\n".join(lines)

    def as_json(self) -> dict[str, Any]:
        """Machine-readable report."""
        return {
            "run_id": self.run_id,
            "ok": self.ok,
            "checks": [
                {
                    "code": c.code,
                    "title": c.title,
                    "passed": c.passed,
                    "detail": c.detail,
                    "numbers": c.numbers,
                }
                for c in self.checks
            ],
        }


def _view(con: duckdb.DuckDBPyConnection, name: str, path: Path) -> None:
    con.read_parquet(path.as_posix(), hive_partitioning=False).create_view(name, replace=True)


def _one(con: duckdb.DuckDBPyConnection, sql: str) -> Any:
    return scalar(con, sql)


def verify_etl(paths: RunPaths) -> Report:
    """Run all checks for ``paths.run_id``."""
    con = db.connect()
    try:
        silver, truth = paths.silver, paths.truth
        for spec in (*pc.SILVER_TABLES, *pc.DQ_TABLES):
            path = silver / f"{spec.name}.parquet"
            if path.is_file():
                _view(con, spec.name, path)
        for name in (
            "bookings_clean",
            "tariff_versions_true",
            "cost_versions_true",
            "fleet_versions_true",
            "defects",
            "expected_gold",
        ):
            _view(con, name, truth / f"{name}.parquet")
        gt = json.loads((truth / "ground_truth.json").read_text(encoding="utf-8"))
        checks = [
            _dq_recall_precision(con),
            _silver_equals_clean(con),
            *_scd2_equals_truth(con),
            _r08_against_overrides(con, gt),
            _revenue_reconciles(con, (silver / "vehicle_days.parquet").is_file()),
            _gold_against_expected(paths, con),
        ]
    finally:
        con.close()
    return Report(paths.run_id, checks)


def _dq_recall_precision(con: duckdb.DuckDBPyConnection) -> Check:
    rows = con.execute(
        """
        SELECT coalesce(d.rule_code, q.rule_code) AS rule,
               count(*) FILTER (WHERE d.rule_code = q.rule_code) AS tp,
               count(*) FILTER (WHERE q.extract_seq IS NULL) AS fn,
               count(*) FILTER (WHERE d.extract_seq IS NULL) AS fp,
               count(*) FILTER (WHERE d.rule_code <> q.rule_code) AS wrong_rule
        FROM defects d
        FULL OUTER JOIN quarantine_records q USING (extract_seq)
        GROUP BY ALL ORDER BY rule
        """
    ).fetchall()
    per = {r[0]: {"tp": r[1], "fn": r[2], "fp": r[3], "wrong_rule": r[4]} for r in rows}
    tp = sum(v["tp"] for v in per.values())
    n_def = int(_one(con, "SELECT count(*) FROM defects"))
    n_q = int(_one(con, "SELECT count(*) FROM quarantine_records"))
    recall = tp / n_def if n_def else 1.0
    precision = tp / n_q if n_q else 1.0
    detail = (
        f"recall {recall:.4f} ({tp}/{n_def}), precision {precision:.4f} ({tp}/{n_q}); "
        + ", ".join(f"{k}: tp={v['tp']} fn={v['fn']} fp={v['fp']}" for k, v in per.items())
    )
    return Check(
        "E1",
        "DQ recall and precision against defects.parquet (rule must match)",
        recall >= TARGET and precision >= TARGET,
        detail,
        {
            "recall": recall,
            "precision": precision,
            "per_rule": per,
            "defects": n_def,
            "quarantined": n_q,
        },
    )


def _raw_select(relation: str) -> str:
    cols = ", ".join(ident(n) for n in schemas.BOOKINGS.schema.names)
    return f"SELECT {cols} FROM {ident(relation)} ORDER BY booking_id"


def _except_counts(
    con: duckdb.DuckDBPyConnection, a: str, b: str, cols: list[str]
) -> tuple[int, int]:
    c = ", ".join(ident(n) for n in cols)
    only_a = _one(
        con,
        f"SELECT count(*) FROM (SELECT {c} FROM {ident(a)} EXCEPT ALL SELECT {c} FROM {ident(b)})",
    )
    only_b = _one(
        con,
        f"SELECT count(*) FROM (SELECT {c} FROM {ident(b)} EXCEPT ALL SELECT {c} FROM {ident(a)})",
    )
    return int(only_a), int(only_b)


def _silver_equals_clean(con: duckdb.DuckDBPyConnection) -> Check:
    spec = schemas.BOOKINGS
    h_silver, n_silver = hash_query(con, spec, _raw_select("silver_bookings"))
    h_clean, n_clean = hash_query(con, spec, _raw_select("bookings_clean"))
    extra, missing = _except_counts(con, "silver_bookings", "bookings_clean", spec.schema.names)
    ok = h_silver == h_clean and extra == 0 and missing == 0
    return Check(
        "E2",
        "silver bookings equal bookings_clean",
        ok,
        f"{n_silver} silver vs {n_clean} clean rows; {extra} extra, {missing} missing; "
        f"content hash {h_silver[:12]} vs {h_clean[:12]}",
        {"silver_rows": n_silver, "clean_rows": n_clean, "extra": extra, "missing": missing},
    )


def _scd2_equals_truth(con: duckdb.DuckDBPyConnection) -> list[Check]:
    out = []
    pairs: tuple[tuple[TableSpec, str], ...] = (
        (pc.DIM_TARIFFS, "tariff_versions_true"),
        (pc.DIM_COST_RULES, "cost_versions_true"),
        (pc.DIM_FLEET, "fleet_versions_true"),
    )
    for spec, truth in pairs:
        h_dim, n_dim = hash_query(con, spec, select_ordered(spec, spec.name))
        h_true, n_true = hash_query(con, spec, select_ordered(spec, truth))
        extra, missing = _except_counts(con, spec.name, truth, spec.schema.names)
        out.append(
            Check(
                "E3",
                f"{spec.name} equals {truth}",
                h_dim == h_true and extra == 0 and missing == 0,
                f"{n_dim} vs {n_true} versions; {extra} extra, {missing} missing",
                {"rows": n_dim, "truth_rows": n_true, "extra": extra, "missing": missing},
            )
        )
    return out


def _r08_against_overrides(con: duckdb.DuckDBPyConnection, gt: dict[str, Any]) -> Check:
    overrides = sorted(int(x) for x in gt["price_overrides"])
    con.execute("CREATE OR REPLACE TEMP TABLE overrides (booking_id BIGINT)")
    con.executemany("INSERT INTO overrides VALUES (?)", [(b,) for b in overrides])
    tp = int(_one(con, "SELECT count(*) FROM dq_warnings w JOIN overrides o USING (booking_id)"))
    n_w = int(_one(con, "SELECT count(*) FROM dq_warnings"))
    n_o = len(overrides)
    recall = tp / n_o if n_o else 1.0
    precision = tp / n_w if n_w else 1.0
    return Check(
        "E4",
        "R08 warnings against planted price overrides",
        recall >= TARGET and precision >= TARGET,
        f"recall {recall:.4f} ({tp}/{n_o}), precision {precision:.4f} ({tp}/{n_w})",
        {"recall": recall, "precision": precision, "warnings": n_w, "overrides": n_o},
    )


def _revenue_reconciles(con: duckdb.DuckDBPyConnection, has_vehicle_days: bool) -> Check:
    completed = _one(
        con, "SELECT coalesce(sum(price_total), 0) FROM silver_bookings WHERE status = 'completed'"
    )
    if not has_vehicle_days:
        return Check(
            "E5",
            "revenue reconciles",
            True,
            "vehicle_days is not stored (tier L); checked before publishing",
        )
    prorated = _one(con, "SELECT coalesce(sum(prorated_revenue), 0) FROM vehicle_days")
    diff = abs(prorated - completed)
    return Check(
        "E5",
        "sum(prorated_revenue) equals completed-booking revenue within 0.01",
        diff <= 0.01,
        f"prorated {prorated} vs completed {completed}, difference {diff}",
        {"prorated": str(prorated), "completed": str(completed), "difference": str(diff)},
    )


def _gold_against_expected(paths: RunPaths, con: duckdb.DuckDBPyConnection) -> Check:
    adb = db.connect(paths.analytic_db, read_only=True)
    try:
        meta = dict(adb.execute("SELECT key, value FROM etl_meta").fetchall())
        if meta.get("run_id") != paths.run_id:
            return Check(
                "E6",
                "gold vs expected_gold",
                False,
                f"analytic.duckdb holds run {meta.get('run_id')}, not {paths.run_id}",
            )
        gold = adb.sql("SELECT * FROM gold_kpi_agg").to_arrow_table()
    finally:
        adb.close()
    con.register("gold_kpi_agg", gold)
    row = fetch_one(
        con,
        """
        SELECT count(*), sum(g.revenue), sum(e.revenue),
               sum(g.rented_days) / sum(g.available_days),
               sum(e.rented_days) / sum(e.available_days)
        FROM gold_kpi_agg g JOIN expected_gold e USING (period, class_id, branch_id)
        """,
    )
    assert row is not None
    cells, rev_g, rev_e, util_g, util_e = row
    n_gold = int(_one(con, "SELECT count(*) FROM gold_kpi_agg"))
    n_exp = int(_one(con, "SELECT count(*) FROM expected_gold"))
    neg_exp = int(_one(con, "SELECT count(*) FROM expected_gold WHERE profit < 0"))
    neg_both = int(
        _one(
            con,
            "SELECT count(*) FROM dq_alerts a JOIN expected_gold e USING (period, class_id, branch_id)"
            " WHERE e.profit < 0",
        )
    )
    n_alerts = int(_one(con, "SELECT count(*) FROM dq_alerts"))
    rel = float(rev_g) / float(rev_e) - 1 if rev_e else float("nan")
    return Check(
        "E6",
        "gold vs noise-free expected_gold (reported)",
        n_gold == n_exp == cells,
        f"{cells} matching cells ({n_gold} gold, {n_exp} expected); revenue {rev_g} vs "
        f"{rev_e} ({rel:+.2%}); utilisation {util_g:.4f} vs {util_e:.4f}; R09 alerts {n_alerts}, "
        f"of which {neg_both} on the {neg_exp} expected negative-margin cells",
        {
            "cells": cells,
            "revenue_rel_diff": rel,
            "utilisation": util_g,
            "utilisation_expected": util_e,
            "alerts": n_alerts,
            "alerts_on_expected": neg_both,
            "expected_negative": neg_exp,
        },
    )
