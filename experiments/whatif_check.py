"""Phase 4 gate evidence: elasticity recovery, determinism and latency of the What-If (KB §4.3).

1. Elasticity recovery: the fixed-effects model of KB §4.3 is fitted on the published gold and
   each class's 95 % interval is compared with the true elasticity in ``ground_truth.json``.
   Gate: the truth lies inside the interval for at least 4 of 5 classes.
2. Determinism: the demo scenario (SUV price +8 %, KB §13) is simulated twice; the serialised
   results must be byte-identical. A changed lever must change the seed.
3. Latency: fit time (median of 5) and simulation time per request with the fit cached (median
   and 95th percentile of 30 requests over a set of scenarios). KB §5 target: < 300 ms.
4. Sensitivity (not the gate): the same model with one time effect per class and month instead
   of one per month (``time_effects="group_period"``, ADR-0016), which absorbs class-specific
   demand shifts such as the planted G4.

Run: ``uv run python experiments/whatif_check.py [--db data/gold/analytic.duckdb]``. The run id
is read from ``etl_meta`` of the database, the ground truth from ``data/ground_truth/<run id>``.
Writes ``experiments/results/whatif_<run id>.json`` and ``.md``.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.metrics.models import Catalog
from kpitree.metrics.whatif import WhatIfRequest, WhatIfResult, fit_model, simulate_scenario

OUT_DIR = Path(__file__).parent / "results"
GATE_MIN_COVERED = 4
LATENCY_RUNS = 30
SCENARIOS: list[dict[str, dict[str, float]]] = [
    {},
    {"price": {"SUV": 0.08}},
    {"price": {"*": -0.05}, "fleet": {"BR01": 0.1}},
    {"demand": {"*": 0.2}},
    {"costs": {"*": 0.05}, "price": {"PREM": 0.1}},
    {"fleet": {"*": -0.1}, "demand": {"SUV": 0.15}},
]


def _plain(obj: Any) -> Any:
    """JSON-ready copy: dataclasses, numpy arrays, dates, float keys."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _plain(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_plain(v) for v in obj]
    return obj


def result_json(r: WhatIfResult) -> str:
    """Canonical serialisation of a result."""
    return json.dumps(_plain(r), sort_keys=True, separators=(",", ":"))


def _ms(seconds: list[float]) -> dict[str, float]:
    a = np.array(seconds) * 1e3
    return {"median_ms": float(np.median(a)), "p95_ms": float(np.quantile(a, 0.95))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=None, help="analytic DuckDB file")
    args = parser.parse_args(argv)
    settings = Settings()
    path = args.db or settings.analytic_db
    catalog = Catalog.load(
        settings.registry_path, settings.profiles_dir / f"{settings.profile}.yaml"
    )
    con = db.connect(path, read_only=True, settings=settings)
    meta = dict(con.execute("SELECT key, value FROM etl_meta").fetchall())
    run_id = meta["run_id"]
    truth_path = settings.data_dir / "ground_truth" / run_id / "ground_truth.json"
    truth: dict[str, float] = json.loads(truth_path.read_text(encoding="utf-8"))[
        "true_price_elasticity"
    ]
    out = check(con, catalog, truth, run_id)
    con.close()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = OUT_DIR / f"whatif_{run_id}"
    stem.with_suffix(".json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    stem.with_suffix(".md").write_text(_markdown(out), encoding="utf-8")
    sys.stdout.write(_markdown(out))
    return 0 if out["gate_pass"] and out["determinism"]["identical"] else 1


def check(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    truth: dict[str, float],
    run_id: str,
    latency_runs: int = LATENCY_RUNS,
) -> dict[str, Any]:
    """Fit, compare with the truth, check determinism and time the service."""
    fit_times = []
    for _ in range(5):
        t0 = time.perf_counter()
        model = fit_model(con, catalog)
        fit_times.append(time.perf_counter() - t0)
    fit = model.fit
    lo, hi = fit.interval(0.95)
    classes = []
    for k, g in enumerate(fit.groups):
        inside = bool(lo[k] <= truth[g] <= hi[k])
        classes.append(
            {
                "class": g,
                "true": truth[g],
                "estimate": float(fit.estimate[k]),
                "se": float(fit.se[k]),
                "ci95": [float(lo[k]), float(hi[k])],
                "inside": inside,
                "error_in_se": float((fit.estimate[k] - truth[g]) / fit.se[k]),
                "price_range": [
                    float(np.expm1(fit.log_price_low[k])),
                    float(np.expm1(fit.log_price_high[k])),
                ],
            }
        )
    covered = sum(c["inside"] for c in classes)
    alt = fit_model(con, catalog, time_effects="group_period").fit
    alt_lo, alt_hi = alt.interval(0.95)
    sensitivity = [
        {
            "class": g,
            "estimate": float(alt.estimate[k]),
            "se": float(alt.se[k]),
            "ci95": [float(alt_lo[k]), float(alt_hi[k])],
            "inside": bool(alt_lo[k] <= truth[g] <= alt_hi[k]),
        }
        for k, g in enumerate(alt.groups)
    ]

    zero = simulate_scenario(con, catalog, WhatIfRequest(), model, salt=run_id)
    start = zero.baseline_months[0]
    gold_rev, gold_profit = con.execute(
        "SELECT sum(revenue)::DOUBLE, sum(profit)::DOUBLE FROM gold_kpi_agg WHERE period >= $s",
        {"s": start},
    ).fetchall()[0]
    assert zero.profit is not None
    baseline_check = {
        "months_from": start.isoformat(),
        "revenue_baseline": zero.revenue.baseline,
        "revenue_gold": gold_rev,
        "profit_baseline": zero.profit.baseline,
        "profit_gold": gold_profit,
    }
    demo = WhatIfRequest(levers={"price": {"SUV": 0.08}})
    first = simulate_scenario(con, catalog, demo, model, salt=run_id)
    second = simulate_scenario(con, catalog, demo, model, salt=run_id)
    other = simulate_scenario(
        con, catalog, WhatIfRequest(levers={"price": {"SUV": 0.081}}), model, salt=run_id
    )
    h1, h2 = (hashlib.sha256(result_json(r).encode()).hexdigest() for r in (first, second))

    sim_times = []
    for i in range(latency_runs):
        req = WhatIfRequest(levers=SCENARIOS[i % len(SCENARIOS)])
        t0 = time.perf_counter()
        simulate_scenario(con, catalog, req, model, salt=run_id)
        sim_times.append(time.perf_counter() - t0)

    rev, prof = first.revenue, first.profit
    assert prof is not None
    out = {
        "experiment": "phase4_whatif_check",
        "run_id": run_id,
        "data_label": catalog.profile.data_label,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": {
            "formula": "ln R_sm = alpha_s + gamma_m + eps_class ln P_sm + u_sm, SE clustered by segment",
            "window": [model.window.start.isoformat(), model.window.end.isoformat()],
            "cells": fit.n_cells,
            "dropped": fit.n_dropped,
            "clusters": fit.n_clusters,
            "months": fit.n_periods,
            "sigma": fit.sigma,
            "residual_lag1": fit.residual_lag1,
            "residual_cross": fit.residual_cross,
        },
        "baseline_vs_gold": baseline_check,
        "elasticity": classes,
        "covered": covered,
        "gate_pass": covered >= GATE_MIN_COVERED,
        "sensitivity_group_period": {
            "classes": sensitivity,
            "covered": sum(c["inside"] for c in sensitivity),
        },
        "determinism": {
            "scenario": demo.levers,
            "seed": first.seed,
            "sha256_run1": h1,
            "sha256_run2": h2,
            "identical": h1 == h2,
            "seed_changes_with_lever": other.seed != first.seed,
        },
        "demo_scenario": {
            "revenue_baseline": rev.baseline,
            "revenue_delta_median": rev.change.median,
            "revenue_delta_ci95": list(rev.change.interval(0.95)),
            "profit_delta_median": prof.change.median,
            "profit_delta_ci95": list(prof.change.interval(0.95)),
            "probability_profit_delta_positive": prof.change.probability_positive,
            "extrapolation_risk": first.extrapolation_risk,
        },
        "latency": {
            "fit": _ms(fit_times),
            "simulate": _ms(sim_times) | {"runs": latency_runs, "segments": len(first.segments)},
            "target_ms": 300,
        },
    }
    return out


def _markdown(o: dict[str, Any]) -> str:
    lines = [
        f"# What-If check, {o['run_id']} ({o['data_label']})",
        "",
        f"Model: `{o['model']['formula']}`; {o['model']['cells']} cells, "
        f"{o['model']['clusters']} clusters, {o['model']['months']} months, "
        f"sigma {o['model']['sigma']:.4f}; residual correlation lag 1 "
        f"{o['model']['residual_lag1']:+.3f}, between segments {o['model']['residual_cross']:+.3f}.",
        "",
        f"Baseline (no levers) vs gold since {o['baseline_vs_gold']['months_from']}: revenue "
        f"{o['baseline_vs_gold']['revenue_baseline']:,.2f} vs {o['baseline_vs_gold']['revenue_gold']:,.2f}, "
        f"profit {o['baseline_vs_gold']['profit_baseline']:,.2f} vs "
        f"{o['baseline_vs_gold']['profit_gold']:,.2f}.",
        "",
        "| class | true | estimate | SE | 95% CI | inside | (est - true) / SE |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in o["elasticity"]:
        lines.append(
            f"| {c['class']} | {c['true']:+.2f} | {c['estimate']:+.3f} | {c['se']:.3f} | "
            f"[{c['ci95'][0]:+.3f}, {c['ci95'][1]:+.3f}] | {'yes' if c['inside'] else 'no'} | "
            f"{c['error_in_se']:+.2f} |"
        )
    sens = o["sensitivity_group_period"]
    lines += [
        "",
        "Sensitivity (not the gate): class x month effects instead of month effects.",
        "",
        "| class | estimate | SE | 95% CI | inside |",
        "|---|---|---|---|---|",
    ]
    for c in sens["classes"]:
        lines.append(
            f"| {c['class']} | {c['estimate']:+.3f} | {c['se']:.3f} | "
            f"[{c['ci95'][0]:+.3f}, {c['ci95'][1]:+.3f}] | {'yes' if c['inside'] else 'no'} |"
        )
    lines += [
        "",
        f"Covered with class x month effects: {sens['covered']} of {len(sens['classes'])}.",
    ]
    d, lat, demo = o["determinism"], o["latency"], o["demo_scenario"]
    lines += [
        "",
        f"Covered: {o['covered']} of {len(o['elasticity'])} (gate: >= {GATE_MIN_COVERED}): "
        f"{'pass' if o['gate_pass'] else 'FAIL'}.",
        "",
        f"Determinism: SUV +8 % twice, sha256 {d['sha256_run1'][:16]} / {d['sha256_run2'][:16]}, "
        f"identical {d['identical']}; seed changes with the lever {d['seed_changes_with_lever']}.",
        "",
        f"Demo (SUV +8 %): revenue delta median {demo['revenue_delta_median']:,.0f} UAH, 95% CI "
        f"[{demo['revenue_delta_ci95'][0]:,.0f}, {demo['revenue_delta_ci95'][1]:,.0f}]; profit "
        f"delta median {demo['profit_delta_median']:,.0f}, P(profit delta > 0) "
        f"{demo['probability_profit_delta_positive']:.3f}.",
        "",
        f"Latency: fit median {lat['fit']['median_ms']:.1f} ms; simulate median "
        f"{lat['simulate']['median_ms']:.1f} ms, p95 {lat['simulate']['p95_ms']:.1f} ms "
        f"({lat['simulate']['runs']} runs, {lat['simulate']['segments']} segments; target "
        f"< {lat['target_ms']} ms).",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
