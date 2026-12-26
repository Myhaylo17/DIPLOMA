"""Figures of E1 to E6, drawn from the stored results. Nothing is computed or measured here.

Each figure reads the last run of its experiment in ``experiments/results`` and names its run and
its source files at the bottom, so a printed copy still says where the numbers come from. The same
results give the same files.

    uv run python experiments/figures.py

Output: ``experiments/results/figures/<name>.{png,svg}``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from _store import OUT_DIR
from matplotlib.axes import Axes
from matplotlib.dates import DateFormatter, MonthLocator
from matplotlib.figure import Figure
from matplotlib.patheffects import withStroke
from matplotlib.ticker import FuncFormatter, PercentFormatter

DEMO, LARGE = "S-42-92bad0d5", "M-42-f1f021f5"
SYNTHETIC = "Synthetic (calibrated)"

# Two series at most per plot, always in this order; the pair is safe for colour-blind readers.
FIRST, SECOND = "#257de0", "#f47230"
TIER_COLORS = {"S": "#84b9f3", "M": "#257de0", "L": "#0e3d7e"}  # ordered: one hue, light to dark
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"

STYLE: dict[str, Any] = {
    "font.family": "DejaVu Sans",  # shipped with matplotlib, so the same everywhere
    "font.size": 9,
    "text.color": INK,
    "axes.labelcolor": MUTED,
    "axes.titlesize": 10,
    "axes.titleweight": "bold",
    "axes.titlelocation": "left",
    "axes.edgecolor": GRID,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.axisbelow": True,
    "axes.grid": True,
    "grid.color": GRID,
    "grid.linewidth": 0.8,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "xtick.major.size": 0,
    "ytick.major.size": 0,
    "lines.linewidth": 2,
    "legend.frameon": False,
    "figure.dpi": 100,
    "savefig.dpi": 200,
    "svg.hashsalt": "kpitree",
}


def read(stem: str, results: Path) -> dict[str, Any]:
    """The last stored run of ``stem``."""
    report: dict[str, Any] = json.loads((results / f"{stem}.json").read_text(encoding="utf-8"))
    return report


def finish(fig: Figure, title: str, data: str, sources: list[str]) -> Figure:
    """Title above, origin of the numbers below."""
    fig.suptitle(title, x=0.01, ha="left", fontsize=11, fontweight="bold")
    names = ", ".join(f"{s}.json" for s in sources)
    fig.supxlabel(f"{data}. Source: experiments/results/{names}", x=0.01, ha="left", fontsize=7)
    return fig


def reference(ax: Axes, value: float, label: str) -> None:
    """A dashed vertical line for a target, with its name above the plot."""
    ax.axvline(value, color=MUTED, linewidth=1.5, linestyle=(0, (4, 3)), zorder=1)
    ax.annotate(
        label, (value, 1), (3, 2), xycoords=("data", "axes fraction"),
        textcoords="offset points", fontsize=7.5, color=MUTED,
    )  # fmt: skip


def pairs_of_bars(
    ax: Axes, names: list[str], series: list[tuple[str, str, list[float]]], fmt: str
) -> None:
    """Horizontal bars, one or two per name, with the value at the end of each."""
    height = min(0.8 / len(series), 0.5)
    for i, (label, color, values) in enumerate(series):
        at = [y + (i - (len(series) - 1) / 2) * height for y in range(len(names))]
        bars = ax.barh(at, values, height * 0.86, color=color, label=label)
        ax.bar_label(
            bars, labels=[fmt.format(v) for v in values], padding=3, fontsize=7.5,
            path_effects=[withStroke(linewidth=3, foreground="white")],
        )  # fmt: skip
    ax.set_yticks(range(len(names)), names)
    ax.set_ylim(len(names) - 0.4, -0.6)  # the first name on top, also on a shared axis
    ax.grid(visible=False, axis="y")
    ax.margins(x=0.16)


def e1(results: Path) -> Figure:
    """Error of the recovered effect of every planted event, against both denominators."""
    stems = [f"e1_events_{run}" for run in (DEMO, LARGE)]
    small, large = (read(s, results)["events"] for s in stems)
    names = [f"{e['event']}  {e['factor'].replace('_', ' ')}" for e in small]
    fig, axes = plt.subplots(1, 2, figsize=(9, 4), layout="constrained", sharey=True)
    for ax, field, title in (
        (axes[0], "error_vs_effect", "Relative to the planted effect"),
        (axes[1], "error", "Relative to the change of the metric (KB)"),
    ):
        series = [
            ("Tier S", FIRST, [e[field] * 100 for e in small]),
            ("Tier M", SECOND, [e[field] * 100 for e in large]),
        ]
        pairs_of_bars(ax, names, series, "{:.1f}")
        ax.set_title(title, pad=16)
        ax.set_xlabel("Error, %")
    reference(axes[1], 2, "target 2 %")  # the KB sets it for this ratio only
    axes[0].legend(loc="lower right")
    return finish(fig, "E1: error of the recovered effect of planted events", SYNTHETIC, stems)


def e2(results: Path) -> Figure:
    """What the versions that are current today do to the past, month by month."""
    stem = f"e2_pit_{DEMO}"
    audits = read(stem, results)["audits"]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), layout="constrained")
    tariffs = audits["tariffs"]["whole_history"]["by_month"]
    months = [date.fromisoformat(f"{m}-01") for m in tariffs]
    axes[0].plot(months, [v["relative"] * 100 for v in tariffs.values()], color=FIRST)
    axes[0].axhline(0, color=MUTED, linewidth=0.8)
    axes[0].set_title("Revenue at tariff: naive against point-in-time")
    axes[0].set_ylabel("Difference, %")
    costs = audits["costs"]["whole_history"]["by_month"]
    for label, color, field in (("Point-in-time", FIRST, "pit"), ("Naive", SECOND, "naive")):
        axes[1].plot(months, [v[field] / 1e6 for v in costs.values()], color=color, label=label)
    axes[1].axhline(0, color=MUTED, linewidth=0.8)
    axes[1].set_title("Profit by the version of the cost rules")
    axes[1].set_ylabel("Million UAH per month")
    axes[1].legend(loc="upper right")
    for ax in axes:
        ax.xaxis.set_major_locator(MonthLocator(bymonth=(1, 7)))
        ax.xaxis.set_major_formatter(DateFormatter("%Y-%m"))
    title = f"E2: today's tariffs and cost rules applied to the past, {DEMO}"
    return finish(fig, title, SYNTHETIC, [stem])


def e3(results: Path) -> Figure:
    """Residual and dependence on the order of the factors, median to maximum."""
    report = read("e3_methods", results)
    methods = report["methods"]
    names = {
        "lmdi": "LMDI (entry/exit)",
        "lmdi_delta": "LMDI (delta)",
        "shapley": "Shapley",
        "sequential": "Sequential",
        "laspeyres": "Laspeyres",
        "paasche": "Paasche",
    }
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4), layout="constrained", sharey=True)
    for ax, field, title in (
        (axes[0], "relative_residual", "Relative residual"),
        (axes[1], "order_spread_24", "Spread over the 24 orders of the factors"),
    ):
        low = [methods[m][field]["median"] for m in names]
        high = [methods[m][field]["max"] for m in names]
        rows = range(len(names))
        ax.hlines(rows, low, high, color=GRID, linewidth=3, zorder=1)
        dots: dict[str, Any] = {"s": 48, "edgecolor": "white", "linewidth": 1.5, "zorder": 3}
        ax.scatter(low, rows, color=FIRST, label="Median", **dots)
        ax.scatter(high, rows, color=SECOND, label="Maximum", **dots)
        ax.set_xscale("log")
        ax.set_xlim(1e-18, 1e6)
        ax.set_yticks(rows, list(names.values()))
        ax.grid(visible=False, axis="y")
        ax.set_title(title, pad=16)
    reference(axes[0], report["rtol"], "target 1e-9")
    axes[0].invert_yaxis()
    axes[0].legend(loc="lower left")
    title = f"E3: methods on {report['scenarios']:,} random scenarios (log scale)"
    return finish(fig, title, report["data"], ["e3_methods"])


def e4_wape(results: Path) -> Figure:
    """Forecast error of 12 held-out months on every data set."""
    report = read("e4_summary", results)
    names = [r["run_id"].rsplit("-", 1)[0] for r in report["runs"]]
    fig, axes = plt.subplots(1, 2, figsize=(9, 4), layout="constrained", sharey=True)
    for ax, metric in ((axes[0], "revenue"), (axes[1], "profit")):
        series = [
            (label, color, [r[f"{metric}_{model}"]["wape"] * 100 for r in report["runs"]])
            for label, color, model in (
                ("Model of the KB", FIRST, "kb"),
                ("Class x month effects", SECOND, "class_month"),
            )
        ]
        pairs_of_bars(ax, names, series, "{:.1f}")
        repeated = [r[f"{metric}_last_year"]["wape"] * 100 for r in report["runs"]]
        ax.vlines(
            repeated, [y - 0.4 for y in range(len(names))], [y + 0.4 for y in range(len(names))],
            color=INK, linewidth=2, label="Last year repeated, no model",
        )  # fmt: skip
        ax.set_title(metric.capitalize(), pad=16)
        ax.set_xlabel("WAPE, %")
        reference(ax, report["target_wape"] * 100, "target 15 %")
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside upper right", ncols=3)
    title = "E4: error of the What-If forecast for 2025"
    return finish(fig, title, SYNTHETIC, ["e4_summary"])


def e4_months(results: Path) -> Figure:
    """Forecast with its 90 % interval against the held-out months of the demo run."""
    stem = f"e4_backtest_{DEMO}"
    model = read(stem, results)["models"]["kb"]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), layout="constrained")
    for ax, metric in ((axes[0], "revenue"), (axes[1], "profit")):
        rows = model[metric]["months"]
        months = [date.fromisoformat(r["month"]) for r in rows]
        low, high = ([r[k] / 1e6 for r in rows] for k in ("low", "high"))
        ax.fill_between(
            months, low, high, color=FIRST, alpha=0.15, linewidth=0, label="90 % interval"
        )
        ax.plot(months, [r["predicted"] / 1e6 for r in rows], color=FIRST, label="Forecast")
        ax.plot(months, [r["actual"] / 1e6 for r in rows], color=SECOND, label="Held-out months")
        inside = model[metric]["months_inside_90"]
        ax.set_title(f"{metric.capitalize()}: {inside} of {len(rows)} months inside")
        ax.set_ylabel("Million UAH per month")
        ax.xaxis.set_major_formatter(DateFormatter("%b"))
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside upper right", ncols=3)
    return finish(fig, f"E4: forecast for 2025, {DEMO}", SYNTHETIC, [stem])


def e5(results: Path) -> Figure:
    """ETL time and memory against the size, and every endpoint against its target."""
    tiers = read("e5_table", results)["tiers"]
    stems = [f"e5_scale_{t['run_id']}" for t in tiers]
    reports = [read(s, results) for s in stems]
    fig, axes = plt.subplots(1, 3, figsize=(11, 4), layout="constrained", width_ratios=(1, 1, 1.5))
    names = [f"{t['tier']}: {t['raw_bookings'] / 1e6:.2g}M rows" for t in tiers]
    pairs_of_bars(axes[0], names, [("", FIRST, [t["etl_seconds"] for t in tiers])], "{:,.0f}")
    axes[0].set_title("ETL, seconds", pad=16)
    axes[0].xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    memory = [
        ("Peak RAM", FIRST, [t["etl_peak_rss_mib"] / 1024 for t in tiers]),
        ("Spill to disk", SECOND, [t["etl_peak_spill_mib"] / 1024 for t in tiers]),
    ]
    pairs_of_bars(axes[1], names, memory, "{:.1f}")
    axes[1].set_title("ETL, GiB", pad=16)
    axes[1].legend(loc="upper right")
    ax = axes[2]
    timed = [e["name"] for e in reports[0]["api"]["endpoints"] if e["target_ms"] is not None]
    for i, report in enumerate(reports):
        found = {e["name"]: e for e in report["api"]["endpoints"]}
        share = [found[n]["warm_ms"]["p95"] / found[n]["target_ms"] for n in timed]
        ax.scatter(
            share, [y + (i - 1) * 0.18 for y in range(len(timed))], s=48, color=TIER_COLORS[report["tier"]],
            edgecolor="white", linewidth=1.5, zorder=3, label=f"Tier {report['tier']}",
        )  # fmt: skip
    ax.set_yticks(range(len(timed)), [n.replace("_", " ") for n in timed])
    ax.invert_yaxis()
    ax.set_xlim(left=0)
    ax.xaxis.set_major_formatter(PercentFormatter(1))
    ax.set_title("API: p95 as a share of the target", pad=16)
    ax.legend(loc="lower right")
    reference(ax, 1, "target")
    return finish(fig, "E5: tiers S, M and L", SYNTHETIC, ["e5_table", "e5_scale_*"])


def e6(results: Path) -> Figure:
    """Rows of the real file by the rule they broke."""
    report = read("e6_hotel_bookings", results)
    rules = {k: r for k, r in report["dq"]["rules"].items() if r["rows"]}
    fig, ax = plt.subplots(figsize=(7, 3.4), layout="constrained")
    names = [f"{k}  {r['name'].replace('_', ' ')}" for k, r in rules.items()]
    colors = {"error": SECOND, "warning": FIRST}
    bars = ax.barh(
        names, [r["rows"] for r in rules.values()], 0.6,
        color=[colors[r["severity"]] for r in rules.values()],
    )  # fmt: skip
    ax.bar_label(bars, labels=[f"{r['rows']:,}" for r in rules.values()], padding=3, fontsize=7.5)
    ax.invert_yaxis()
    ax.grid(visible=False, axis="y")
    ax.margins(x=0.12)
    ax.set_xlabel("Rows")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (SECOND, FIRST)]
    ax.legend(handles, ["Error: quarantined", "Warning: kept"], loc="upper right")
    title = f"E6: rules broken in {report['dataset']['rows']:,} hotel bookings"
    return finish(fig, title, "Real data", ["e6_hotel_bookings"])


FIGURES: dict[str, Callable[[Path], Figure]] = {
    "e1_planted_events": e1,
    "e2_pit_against_naive": e2,
    "e3_methods": e3,
    "e4_wape": e4_wape,
    "e4_months": e4_months,
    "e5_scale": e5,
    "e6_quality_rules": e6,
}


def draw(results: Path, out: Path) -> list[Path]:
    """Draw every figure; returns the files written."""
    out.mkdir(parents=True, exist_ok=True)
    written = []
    with plt.rc_context(STYLE):
        for name, figure in FIGURES.items():
            fig = figure(results)
            for suffix, metadata in (("png", {"Software": None}), ("svg", {"Date": None})):
                path = out / f"{name}.{suffix}"
                fig.savefig(path, metadata=metadata)
                written.append(path)
            plt.close(fig)
    return written


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT_DIR / "figures")
    args = parser.parse_args()
    for path in draw(OUT_DIR, args.out):
        print(path)


if __name__ == "__main__":
    main()
