"""E3: LMDI against Laspeyres, Paasche, sequential substitution and Shapley (KB §4.4).

10,000 random two-period scenarios of ``V = sum_i A_i U_i S_i P_i``. Per method the script
reports the relative residual ``|dV - sum of effects| / sum_i(|V_i^0| + |V_i^T|)``, the largest
change of an effect over the 24 orders of the four factors (relative to the same scale) and the
wall time per decomposition, and, for scenarios with zeros, the share of ``sum_i |dV_i|`` that a
method leaves to entry/exit instead of factors (only LMDI in ``entry_exit`` mode does).
A fifth of the scenarios contain zeros (segments that enter or exit,
or a factor that drops to zero), which logarithmic methods must handle.

Three more checks go with it:

* ``agreement``: how far the total effect of each factor differs from exact Shapley, relative to
  the same scale. The methods answer the same question with different weights, so a small
  difference is expected and a residual is not. Scenarios without zeros only: with zeros LMDI books
  part of the change as entry/exit and the effects are no longer comparable.
* ``telescoping``: in a chain of periods ``V_0 -> V_1 -> ... -> V_n`` the effects of all steps must
  add up to ``V_n - V_0``.
* ``gold`` (with ``--db``): the same residual on published data, for every metric, both zero modes
  and every pair of months (month before, same month a year earlier), and the chain over all months.

Run: ``uv run python experiments/e3_methods.py [--scenarios N] [--seed S] [--db PATH ...]``.
Synthetic scenarios; the numbers in the output are measured on the machine that runs it. The result
is written by :mod:`_store`: the last run and a dated copy of every run.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
from _store import provenance, source_line, store
from numpy.typing import NDArray

from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.engine import baselines
from kpitree.engine.lmdi import RESIDUAL_RTOL
from kpitree.metrics.bridge import BridgeRequest, bridge
from kpitree.metrics.decomposition import DecompositionRequest, decompose
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period
from kpitree.metrics.whatif import add_months, months_available, months_of

FACTORS = ("A", "U", "S", "P")
STREAM = "e3.scenarios"  # named stream (ADR-0006)
STRICT = 1e-12  # the residual LMDI is held to in Phase 8; the KB asks for 1e-9
CHAINS, CHAIN_LENGTH = 1_000, 12


@dataclass(frozen=True)
class Scenario:
    """Two factor matrices and whether zeros were planted."""

    x0: NDArray[np.float64]
    x1: NDArray[np.float64]
    has_zeros: bool


def rng_for(seed: int) -> np.random.Generator:
    """PCG64 generator of the E3 stream, derived from ``seed`` and the stream name."""
    words = [
        int.from_bytes(STREAM.encode()[i : i + 4].ljust(4, b"\0"), "little")
        for i in range(0, len(STREAM), 4)
    ]
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence([seed, *words])))


def scenario(rng: np.random.Generator) -> Scenario:
    """Random segments (1-50) with factor levels over nine orders of magnitude.

    Levels are log-uniform within a factor-specific range; each factor changes by a
    log-normal ratio (sigma 0.25) between periods. In 20% of scenarios some cells are zero.
    """
    n = int(rng.integers(1, 51))
    low = np.array([1e2, 0.05, 1e-3, 1e1])
    high = np.array([1e5, 1.0, 1.0, 1e4])
    x0 = np.exp(rng.uniform(np.log(low), np.log(high), size=(n, 4)))
    x1 = x0 * np.exp(rng.normal(0.0, 0.25, size=(n, 4)))
    has_zeros = bool(rng.random() < 0.2)
    if has_zeros:
        cells = rng.random((2, n, 4)) < 0.1
        x0[cells[0]] = 0.0
        x1[cells[1]] = 0.0
    return Scenario(x0, x1, has_zeros)


def summarise(values: list[float]) -> dict[str, float]:
    """Max, median, 99th percentile and mean of a list."""
    a = np.asarray(values)
    return {
        "max": float(a.max()),
        "p99": float(np.quantile(a, 0.99)),
        "median": float(np.median(a)),
        "mean": float(a.mean()),
    }


def agreement(scenarios: list[Scenario]) -> dict[str, dict[str, float]]:
    """Largest ``|effect - Shapley effect| / scale`` over the factor totals, per method."""
    clean = [s for s in scenarios if not s.has_zeros]
    reference = [baselines.run("shapley", s.x0, s.x1, FACTORS) for s in clean]
    out = {}
    for method in baselines.METHODS:
        if method == "shapley":
            continue
        gaps = []
        for s, ref in zip(clean, reference, strict=True):
            got = baselines.run(method, s.x0, s.x1, FACTORS)
            gaps.append(
                float(np.abs(got.effects.sum(axis=0) - ref.effects.sum(axis=0)).max()) / ref.scale
            )
        out[method] = summarise(gaps)
    return out


def telescoping(seed: int, chains: int = CHAINS, length: int = CHAIN_LENGTH) -> dict[str, Any]:
    """Relative error of ``sum of step effects = V_n - V_0`` over random chains of periods."""
    rng = rng_for(seed)
    worst: dict[str, float] = {}
    for method in ("lmdi", "lmdi_delta"):
        worst[method] = 0.0
    for _ in range(chains):
        start = scenario(rng)
        xs = [start.x0]
        for _ in range(length):
            xs.append(xs[-1] * np.exp(rng.normal(0.0, 0.1, size=start.x0.shape)))
        totals = [float(x.prod(axis=1).sum()) for x in xs]
        for method in ("lmdi", "lmdi_delta"):
            steps = [baselines.run(method, a, b, FACTORS) for a, b in pairwise(xs)]
            booked = sum(float(r.effects.sum() + r.entry_exit.sum()) for r in steps)
            error = abs(totals[-1] - totals[0] - booked) / (sum(map(abs, totals)) or 1.0)
            worst[method] = max(worst[method], error)
    return {"chains": chains, "steps": length, "max_relative_error": worst}


def on_gold(path: Path) -> dict[str, Any]:
    """Residuals of every monthly comparison of a published database (see the module doc)."""
    settings = Settings()
    catalog = Catalog.load(
        settings.registry_path, settings.profiles_dir / f"{settings.profile}.yaml"
    )
    con = db.connect(path, read_only=True, settings=settings)
    try:
        run_id = dict(con.execute("SELECT key, value FROM etl_meta").fetchall())["run_id"]
        first, end = months_available(con, catalog)
        months = months_of(Period(first, end))
        relative: list[float] = []
        absolute: list[float] = []
        chain: dict[str, float] = {}
        for metric in catalog.profile.metrics:
            for month in months:
                for back in (1, 12):
                    base = add_months(month, -back)
                    if base < first:
                        continue
                    for mode in ("entry_exit", "delta"):
                        request = DecompositionRequest(
                            metric, Period.month(base), Period.month(month), {}, mode
                        )
                        r = decompose(con, catalog, request).result
                        relative.append(r.relative_residual)
                        absolute.append(abs(r.residual))
            totals = bridge(con, catalog, BridgeRequest(metric, Period(first, end))).totals
            assert totals is not None
            chain[metric] = abs(totals.residual) / (abs(totals.base) + abs(totals.comparison))
    finally:
        con.close()
    return {
        "run_id": run_id,
        "metrics": list(catalog.profile.metrics),
        "months": len(months),
        "decompositions": len(relative),
        "max_relative_residual": max(relative),
        "max_absolute_residual": max(absolute),
        "within_strict": max(relative) <= STRICT,
        "chain_relative_error": chain,
    }


def run(n: int, seed: int) -> dict[str, Any]:
    """Decompose ``n`` scenarios with every method and collect the statistics."""
    rng = rng_for(seed)
    scenarios = [scenario(rng) for _ in range(n)]
    out: dict[str, Any] = {}
    for method in baselines.METHODS:
        residuals, spreads, seconds, unattributed = [], [], [], []
        within = 0
        for s in scenarios:
            result, elapsed = baselines.timed(method, s.x0, s.x1, FACTORS)
            residuals.append(result.relative_residual)
            moved = float(np.abs(result.v1 - result.v0).sum())
            if s.has_zeros and moved > 0:  # share of the change left to entry/exit, not factors
                unattributed.append(float(np.abs(result.entry_exit).sum()) / moved)
            seconds.append(elapsed)
            within += result.relative_residual <= RESIDUAL_RTOL
            spreads.append(baselines.order_spread(s.x0, s.x1, FACTORS, method))
        zero_res = [r for r, s in zip(residuals, scenarios, strict=True) if s.has_zeros]
        out[method] = {
            "relative_residual": summarise(residuals),
            "relative_residual_with_zeros": summarise(zero_res) if zero_res else None,
            "share_within_rtol": within / n,
            "share_within_strict": sum(r <= STRICT for r in residuals) / n,
            "entry_exit_share_with_zeros": summarise(unattributed) if unattributed else None,
            "order_spread_24": summarise(spreads),
            "microseconds_per_call": {k: v * 1e6 for k, v in summarise(seconds).items()},
        }
    return {
        "experiment": "E3",
        "data": "Synthetic (random scenarios)",
        "scenarios": n,
        "scenarios_with_zeros": sum(s.has_zeros for s in scenarios),
        "segments_total": sum(s.x0.shape[0] for s in scenarios),
        "seed": seed,
        "stream": STREAM,
        "rtol": RESIDUAL_RTOL,
        "strict_rtol": STRICT,
        "methods": out,
        "agreement_with_shapley": agreement(scenarios),
        "telescoping": telescoping(seed),
        **provenance(),
    }


def table(report: dict[str, Any]) -> str:
    """Markdown summary of a report."""
    methods = report["methods"]
    lines = [
        "| Method | max rel. residual | median rel. residual | share <= 1e-9 | share <= 1e-12 | max 24-order spread | median us/call | entry/exit share (zeros, median) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, m in methods.items():
        lines.append(
            f"| {name} | {m['relative_residual']['max']:.2e} | {m['relative_residual']['median']:.2e} "
            f"| {m['share_within_rtol']:.4f} | {m['share_within_strict']:.4f} "
            f"| {m['order_spread_24']['max']:.2e} "
            f"| {m['microseconds_per_call']['median']:.0f} "
            f"| {(m['entry_exit_share_with_zeros'] or {'median': 0.0})['median']:.2%} |"
        )
    lines += [
        "",
        "Agreement with exact Shapley on scenarios without zeros: largest difference of a factor "
        "total, relative to the scale.",
        "",
        "| Method | median | p99 | max |",
        "|---|---|---|---|",
    ]
    for name, a in report["agreement_with_shapley"].items():
        lines.append(f"| {name} | {a['median']:.2e} | {a['p99']:.2e} | {a['max']:.2e} |")
    t = report["telescoping"]
    lines += [
        "",
        f"Telescoping: {t['chains']} chains of {t['steps']} steps, largest relative error "
        + ", ".join(f"{k} {v:.2e}" for k, v in t["max_relative_error"].items())
        + ".",
    ]
    for g in report.get("gold", []):
        lines += [
            "",
            f"Published data {g['run_id']} (Synthetic, calibrated): {g['decompositions']} "
            f"decompositions of {', '.join(g['metrics'])}, largest relative residual "
            f"{g['max_relative_residual']:.2e}, largest absolute residual "
            f"{g['max_absolute_residual']:.2e} UAH; chain over {g['months']} months, relative error "
            + ", ".join(f"{k} {v:.2e}" for k, v in g["chain_relative_error"].items())
            + ".",
        ]
    return "\n".join(lines)


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenarios", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--db", type=Path, nargs="*", default=[], help="published databases")
    args = parser.parse_args()
    start = time.perf_counter()
    report = run(args.scenarios, args.seed)
    report["gold"] = [on_gold(path) for path in args.db]
    report["wall_seconds"] = round(time.perf_counter() - start, 1)
    text = f"# E3: methods on random scenarios\n\n{source_line(report)}\n\n{table(report)}\n"
    print(text)
    print(f"{report['scenarios']} scenarios, {report['wall_seconds']} s")
    print(f"-> {store('e3_methods', report, text)}")


if __name__ == "__main__":
    main()
