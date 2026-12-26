"""E4: how accurate is the What-If forecast on 12 months it has not seen? (KB §4.4)

The elasticity is fitted on the first 24 of the 36 months; the last 12 are forecast from the same
months a year earlier with the realised price and fleet changes replayed as levers, as on the
Backtest page (ADR-0022, A-052). The scores compare months (``wape``: sum over the segments first)
and are also given by class and per segment-month (``wape_cells``). Target of the KB: WAPE <= 15 %.

Next to the score, for revenue and profit:

* the split of the error into volume, price and cost rates (LMDI, exact);
* the forecast with the cost rates of the horizon taken as known, which shows what is left of the
  profit error once the frozen rates are removed. It uses information a forecaster would not have,
  so it explains the error and is not a score of the model;
* how many months lie inside the 90 % interval, against the 10.8 of 12 its name promises;
* ``last_year``: the same months of the year before, repeated without any model, as a reference.

Both elasticity models are scored (A-025): ``period``, the model of KB §4.3 that the application
uses, and ``group_period``, with one time effect per class and month.

What this can show is limited: the data are synthetic, so it tests the method and not a market
(KB §4.4), and the realised prices and fleet are taken as known.

Run: ``uv run python experiments/e4_backtest.py [--db data/gold/analytic.duckdb ...]``. One result
file per database plus ``e4_summary`` over all of them, written by :mod:`_store`.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from _store import provenance, source_line, store

from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.engine.backtest import bias, predict, wape
from kpitree.engine.elasticity import TimeEffects
from kpitree.engine.whatif import Baseline, Levers, simulate
from kpitree.metrics.backtest import BacktestDetail, OutcomeRow, resolve_horizon, run_backtest
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period
from kpitree.metrics.whatif import (
    engine_model,
    fit_model,
    history_profit,
    read_baseline,
    whatif_def,
)

TARGET = 0.15  # KB §4.4: WAPE <= 15 %
MODELS: dict[str, TimeEffects] = {"kb": "period", "class_month": "group_period"}


def _levers(detail: BacktestDetail, catalog: Catalog) -> Levers:
    """The replayed levers of a backtest as one value per segment."""
    dims, w = catalog.profile.segment_by, whatif_def(catalog)
    n = len(detail.segments)
    values = {"price": np.zeros(n), "capacity": np.zeros(n)}
    for row in detail.levers:
        by = w.levers[row.lever].by
        for i, segment in enumerate(detail.segments):
            if row.value is not None and (by is None or segment[dims.index(by)] == row.key):
                values[row.kind][i] = row.value
    return Levers(values["price"], values["capacity"], np.zeros(n), np.zeros(n))


def _score(forecast: np.ndarray, actual: np.ndarray, classes: list[str]) -> dict[str, Any]:
    """WAPE by month, by cell and by class, and the bias, of (segments, months) arrays."""
    by_class = {}
    for name in sorted(set(classes)):
        rows = np.array([c == name for c in classes])
        by_class[name] = wape(forecast[rows].sum(axis=0), actual[rows].sum(axis=0))
    return {
        "wape": wape(forecast.sum(axis=0), actual.sum(axis=0)),
        "wape_cells": wape(forecast.ravel(), actual.ravel()),
        "bias": bias(forecast.sum(axis=0), actual.sum(axis=0)),
        "wape_by_class": by_class,
    }


def _outcome(o: OutcomeRow) -> dict[str, Any]:
    return {
        "actual": o.actual,
        "predicted": o.predicted,
        "error": o.error,
        "error_terms": {t.id: t.value for t in o.terms},
        "split_residual": o.residual,
        "months_inside_90": o.months_inside,
        "months_expected_90": o.months_expected,
        "months": [
            {
                "month": m.month.isoformat(),
                "predicted": m.predicted,
                "actual": m.actual,
                "low": m.low,
                "high": m.high,
                "inside": m.inside,
            }
            for m in o.months
        ],
    }


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(abs(a), abs(b), 1.0)


def _known_costs(base: Baseline, actual: Baseline) -> Baseline:
    return dataclasses.replace(
        base,
        unit_cost=actual.unit_cost,
        revenue_share=actual.revenue_share,
        fixed_rate=actual.fixed_rate,
        other_cost=actual.other_cost,
    )


def score_model(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    horizon: Period,
    time_effects: TimeEffects,
    salt: str,
) -> dict[str, Any]:
    """Everything E4 records for one model on one database."""
    detail = run_backtest(con, catalog, horizon, {}, salt=salt, time_effects=time_effects).detail
    if detail is None or detail.profit is None:
        raise SystemExit("the data are too short for a backtest of revenue and profit")
    w = whatif_def(catalog)
    fit = fit_model(con, catalog, time_effects, until=horizon.start)
    base, segments, _, _ = read_baseline(con, catalog, w, detail.base, {}, fit.fit.groups)
    actual, after, _, _ = read_baseline(con, catalog, w, horizon, {}, fit.fit.groups)
    if not segments == after == detail.segments:
        raise SystemExit("segments entered or left; the scores by class need the same segments")
    model, levers = engine_model(catalog, fit.fit), _levers(detail, catalog)
    forecast = predict(base, levers, model)
    assert forecast.profit is not None
    # The arrays rebuilt here must be the ones the service scored.
    if not (
        _close(float(forecast.revenue.sum()), detail.revenue.predicted)
        and _close(float(forecast.profit.sum()), detail.profit.predicted)
    ):
        raise SystemExit("the rebuilt forecast is not the forecast of the backtest")
    position = catalog.profile.segment_by.index(w.elasticity.group_by)
    classes = [s[position] for s in segments]
    actual_profit = history_profit(actual)

    known = _known_costs(base, actual)
    known_forecast = predict(known, levers, model).profit
    simulated = simulate(known, levers, model, n_draws=detail.n_draws, seed=detail.seed).profit
    assert known_forecast is not None and simulated is not None
    low, high = np.quantile(simulated.scenario, (0.05, 0.95), axis=0)
    months = actual_profit.sum(axis=0)
    revenue = _outcome(detail.revenue) | _score(forecast.revenue, actual.revenue, classes)
    profit = _outcome(detail.profit) | _score(forecast.profit, actual_profit, classes)
    profit["wape_of_revenue"] = float(
        np.abs(forecast.profit.sum(axis=0) - months).sum() / actual.revenue.sum()
    )
    profit["with_known_cost_rates"] = {
        "predicted": float(known_forecast.sum()),
        **_score(known_forecast, actual_profit, classes),
        "months_inside_90": int(((low <= months) & (months <= high)).sum()),
    }
    return {
        "training": [detail.training.start.isoformat(), detail.training.end.isoformat()],
        "base": [detail.base.start.isoformat(), detail.base.end.isoformat()],
        "elasticity": {e.group: e.estimate for e in detail.elasticity},
        "seed": str(detail.seed),
        "revenue": revenue,
        "profit": profit,
        "last_year": {
            "revenue": _score(base.revenue, actual.revenue, classes),
            "profit": _score(history_profit(base), actual_profit, classes),
        },
    }


def measure(path: Path, settings: Settings) -> dict[str, Any]:
    """Both models on one database."""
    catalog = Catalog.load(
        settings.registry_path, settings.profiles_dir / f"{settings.profile}.yaml"
    )
    con = db.connect(path, read_only=True, settings=settings)
    try:
        meta = dict(con.execute("SELECT key, value FROM etl_meta").fetchall())
        horizon = resolve_horizon(con, catalog, None)
        if horizon is None:
            raise SystemExit("the data are too short for a backtest")
        models = {
            name: score_model(con, catalog, horizon, effects, meta["content_hash"])
            for name, effects in MODELS.items()
        }
    finally:
        con.close()
    kb = models["kb"]
    return {
        "experiment": "E4",
        "data": catalog.profile.data_label,
        "run_id": meta["run_id"],
        "content_hash": meta["content_hash"],
        "horizon": [horizon.start.isoformat(), horizon.end.isoformat()],
        "target_wape": TARGET,
        "target_met": {
            "revenue": kb["revenue"]["wape"] <= TARGET,
            "revenue_every_class": max(kb["revenue"]["wape_by_class"].values()) <= TARGET,
            "profit": kb["profit"]["wape"] <= TARGET,
        },
        "models": models,
        **provenance(),
    }


def _money(x: float) -> str:
    return f"{x / 1e6:+,.2f}M"


def markdown(r: dict[str, Any]) -> str:
    """The report of one database for a reader."""
    kb = r["models"]["kb"]
    lines = [
        f"# E4: What-If backtest, {r['run_id']} ({r['data']})",
        "",
        source_line(r),
        "",
        f"Trained on {kb['training'][0]} to {kb['training'][1]} (excl.), forecast "
        f"{r['horizon'][0]} to {r['horizon'][1]} (excl.) from the same months a year earlier. "
        f"Target of the KB: WAPE <= {TARGET:.0%}. The data are synthetic: this tests the method, "
        "not a market. Realised prices and fleet are taken as known.",
        "",
        "| Forecast | WAPE months | WAPE cells | Bias | Months in the 90 % interval | Target |",
        "|---|---|---|---|---|---|",
    ]

    def row(name: str, s: dict[str, Any], inside: str, target: bool) -> str:
        verdict = "-" if not target else "met" if s["wape"] <= TARGET else "**not met**"
        return (
            f"| {name} | {s['wape']:.2%} | {s['wape_cells']:.2%} | {s['bias']:+.2%} | {inside} "
            f"| {verdict} |"
        )

    for label, name in (("KB model", "kb"), ("class x month effects", "class_month")):
        for output in ("revenue", "profit"):
            s = r["models"][name][output]
            inside = f"{s['months_inside_90']} of {len(s['months'])} (expected {s['months_expected_90']:.1f})"
            lines.append(row(f"{output}, {label}", s, inside, True))
    known = kb["profit"]["with_known_cost_rates"]
    lines += [
        row(
            "profit, KB model, cost rates of the horizon known (explains, not a score)",
            known,
            f"{known['months_inside_90']} of {len(kb['profit']['months'])}",
            False,
        ),
        row("revenue, last year repeated (reference)", kb["last_year"]["revenue"], "-", False),
        row("profit, last year repeated (reference)", kb["last_year"]["profit"], "-", False),
        "",
        "## By class (KB model, WAPE over months)",
        "",
        "| Class | Revenue | Profit |",
        "|---|---|---|",
    ]
    for c, v in kb["revenue"]["wape_by_class"].items():
        lines.append(f"| {c} | {v:.2%} | {kb['profit']['wape_by_class'][c]:.2%} |")
    lines += [
        "",
        "## Where the error comes from (KB model, actual minus forecast, UAH)",
        "",
        "| Output | Forecast | Actual | Error | Volume | Price | Cost rates |",
        "|---|---|---|---|---|---|---|",
    ]
    for output in ("revenue", "profit"):
        s = kb[output]
        t = s["error_terms"]
        drift = _money(t["cost_drift"]) if "cost_drift" in t else "-"
        lines.append(
            f"| {output} | {s['predicted'] / 1e6:,.2f}M | {s['actual'] / 1e6:,.2f}M "
            f"| {_money(s['error'])} | {_money(t['volume'])} | {_money(t['price'])} | {drift} |"
        )
    lines += [
        "",
        f"The absolute profit error of the months is {kb['profit']['wape_of_revenue']:.2%} of revenue: "
        "profit is a small difference of large sums, so the same error weighs more in its WAPE.",
    ]
    return "\n".join(lines)


def summarise(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """The scores of all databases next to each other."""
    rows = []
    for r in reports:
        row: dict[str, Any] = {"run_id": r["run_id"]}
        for name in MODELS:
            for output in ("revenue", "profit"):
                s = r["models"][name][output]
                row[f"{output}_{name}"] = {
                    "wape": s["wape"],
                    "wape_worst_class": max(s["wape_by_class"].values()),
                    "months_inside_90": s["months_inside_90"],
                }
        known = r["models"]["kb"]["profit"]["with_known_cost_rates"]
        row["profit_known_costs"] = {
            "wape": known["wape"],
            "months_inside_90": known["months_inside_90"],
        }
        for output, score in r["models"]["kb"]["last_year"].items():
            row[f"{output}_last_year"] = {"wape": score["wape"]}
        rows.append(row)
    n = sum(len(r["models"]["kb"]["revenue"]["months"]) for r in reports)
    return {
        "experiment": "E4 summary",
        "data": reports[0]["data"],
        "target_wape": TARGET,
        "runs": rows,
        "months": n,
        "months_expected_90": 0.9 * n,
        "months_inside_90": {
            output: sum(r[f"{output}_kb"]["months_inside_90"] for r in rows)
            for output in ("revenue", "profit")
        },
        **provenance(),
    }


def summary_markdown(s: dict[str, Any]) -> str:
    """The table over all databases."""
    lines = [
        f"# E4: summary over {len(s['runs'])} data sets ({s['data']})",
        "",
        source_line(s),
        "",
        "WAPE over the 12 held-out months; in brackets the worst class; then months inside the "
        "90 % interval. Last year repeated: every month of 2025 taken as the same month of 2024, "
        "without any model.",
        "",
        "| Run | Revenue, KB model | Revenue, last year repeated | Profit, KB model | Profit, last year repeated | Profit, cost rates known | Revenue, class x month | Profit, class x month |",
        "|---|---|---|---|---|---|---|---|",
    ]

    def cell(v: dict[str, Any]) -> str:
        worst = f" ({v['wape_worst_class']:.1%})" if "wape_worst_class" in v else ""
        return f"{v['wape']:.1%}{worst}, {v['months_inside_90']}/12"

    for r in s["runs"]:
        lines.append(
            f"| {r['run_id']} | {cell(r['revenue_kb'])} | {r['revenue_last_year']['wape']:.1%} "
            f"| {cell(r['profit_kb'])} | {r['profit_last_year']['wape']:.1%} "
            f"| {cell(r['profit_known_costs'])} | {cell(r['revenue_class_month'])} "
            f"| {cell(r['profit_class_month'])} |"
        )
    inside = s["months_inside_90"]
    lines += [
        "",
        f"Inside the 90 % interval (KB model): revenue {inside['revenue']} and profit "
        f"{inside['profit']} of {s['months']} months, {s['months_expected_90']:.1f} expected.",
    ]
    return "\n".join(lines)


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, nargs="*", default=[], help="published databases")
    args = parser.parse_args()
    settings = Settings()
    reports = []
    for path in args.db or [settings.analytic_db]:
        report = measure(path, settings)
        reports.append(report)
        text = markdown(report)
        print(text)
        print(f"-> {store('e4_backtest_' + report['run_id'], report, text)}\n")
    if len(reports) > 1:
        summary = summarise(reports)
        text = summary_markdown(summary)
        print(text)
        print(f"-> {store('e4_summary', summary, text)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
