"""E3: LMDI against Laspeyres, Paasche, sequential substitution and Shapley (KB §4.4).

10,000 random two-period scenarios of ``V = sum_i A_i U_i S_i P_i``. Per method the script
reports the relative residual ``|dV - sum of effects| / sum_i(|V_i^0| + |V_i^T|)``, the largest
change of an effect over the 24 orders of the four factors (relative to the same scale) and the
wall time per decomposition, and, for scenarios with zeros, the share of ``sum_i |dV_i|`` that a
method leaves to entry/exit instead of factors (only LMDI in ``entry_exit`` mode does).
A fifth of the scenarios contain zeros (segments that enter or exit,
or a factor that drops to zero), which logarithmic methods must handle.

Run: ``uv run python experiments/e3_methods.py [--scenarios N] [--seed S] [--out PATH]``.
Synthetic scenarios; the numbers in the output are measured on the machine that runs it.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from kpitree.engine import baselines
from kpitree.engine.lmdi import RESIDUAL_RTOL

FACTORS = ("A", "U", "S", "P")
STREAM = "e3.scenarios"  # named stream (ADR-0006)
OUT = Path(__file__).parent / "results" / "e3_methods.json"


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


def run(n: int, seed: int) -> dict[str, object]:
    """Decompose ``n`` scenarios with every method and collect the statistics."""
    rng = rng_for(seed)
    scenarios = [scenario(rng) for _ in range(n)]
    out: dict[str, object] = {}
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
        "methods": out,
        "environment": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "platform": platform.platform(),
            "processor": platform.processor(),
        },
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def table(report: dict[str, object]) -> str:
    """Markdown summary of a report."""
    methods = report["methods"]
    assert isinstance(methods, dict)
    lines = [
        "| Method | max rel. residual | median rel. residual | share <= 1e-9 | max 24-order spread | median us/call | entry/exit share (zeros, median) |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, m in methods.items():
        lines.append(
            f"| {name} | {m['relative_residual']['max']:.2e} | {m['relative_residual']['median']:.2e} "
            f"| {m['share_within_rtol']:.4f} | {m['order_spread_24']['max']:.2e} "
            f"| {m['microseconds_per_call']['median']:.0f} "
            f"| {(m['entry_exit_share_with_zeros'] or {'median': 0.0})['median']:.2%} |"
        )
    return "\n".join(lines)


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenarios", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    start = time.perf_counter()
    report = run(args.scenarios, args.seed)
    report["wall_seconds"] = round(time.perf_counter() - start, 1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    args.out.with_suffix(".md").write_text(table(report) + "\n", encoding="utf-8", newline="\n")
    print(table(report))
    print(f"{report['scenarios']} scenarios, {report['wall_seconds']} s -> {args.out}")


if __name__ == "__main__":
    main()
