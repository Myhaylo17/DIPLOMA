"""E1: does the decomposition recover the planted events? (KB §3.6, §4.4)

For each planted event of ``ground_truth.json`` the script decomposes the same metric, scope and
pair of months twice with the same code: once on gold (generated with noise and defects, then
cleaned by the ETL) and once on ``expected_gold`` (the generator's noise-free expectation). The
error of a factor is

    error_k = |found_k - planted_k| / |dV_planted|        (KB §4.4, target <= 1-2%)

and, for reading, also relative to the planted effect itself: when other factors offset the
event, |dV| is much smaller than the effect and the first ratio grows although the effect is
recovered closely.

where ``found`` comes from gold and ``planted`` from expected_gold. The base month is the month
before the event starts and the comparison month is the first month of the event, so the
planted effect sits in one factor (the one ``factor_affected`` names) on top of seasonality,
which both sides share. G5 (seasonality) is the background of every comparison and has no
single pair of months.

``localisation`` asks a second question: without any filter, does the ranking of the change
drivers point at the planted place? It gives the rank of every planted value inside the planted
factor, one dimension at a time, on both sides. The rule is not tuned to the events: a low rank is
reported as it is. Capacity and utilization have one value for the whole selection, so their effect
cannot be located (A-053): G2 and G3 get no rank here, and their effect is found with the filter.

DQ recall comes from the ETL verification (check E1 there).

Run: ``uv run python experiments/e1_events.py [--tier S --seed 42] [--db PATH]`` after ``make etl``;
``--db`` names the published database of the run when it is not the live one. The result is written
by :mod:`_store`: the last run per data set, and a dated copy of every run.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from _store import provenance, source_line, store

from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.etl.paths import resolve_run
from kpitree.etl.verify import verify_etl
from kpitree.metrics.decomposition import DecompositionRequest, DecompositionResult, decompose
from kpitree.metrics.drivers import rank_drivers
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period

TARGET = 0.02  # KB §4.4: <= 1-2 %


@dataclass(frozen=True)
class EventCase:
    """How one planted event is looked for."""

    event: str
    metric: str
    factor: str
    filters: dict[str, list[str]] = field(default_factory=dict)
    #: Planted values per dimension; the filters name them unless the event is looked for whole.
    planted: dict[str, list[str]] = field(default_factory=dict)

    @property
    def places(self) -> dict[str, list[str]]:
        """Where the event was planted (empty for an event of the whole company)."""
        return self.planted or self.filters


def cases(events: dict[str, Any]) -> list[EventCase]:
    """Map the events of ``ground_truth.json`` to metric, factor and scope."""
    g1, g2, g3, g6 = events["G1"], events["G2"], events["G3"], events["G6"]
    shifted = sorted(events["G4"]["demand_multipliers"])
    return [
        EventCase("G1", "revenue", "price", {"class": [g1["class_id"]], "branch": g1["branches"]}),
        EventCase("G2", "revenue", "capacity", {"branch": g2["branch"]}),
        EventCase("G3", "revenue", "utilization", {"branch": g3["branch"]}),
        EventCase("G4", "revenue", "demand_mix", planted={"class": shifted}),
        EventCase("G6", "profit", "price", {"class": [g6["class_id"]], "branch": g6["branches"]}),
        EventCase("G7", "profit", "variable_rate"),
    ]


def previous_month(first: date) -> date:
    """First day of the month before ``first``."""
    return date(first.year - (first.month == 1), (first.month - 2) % 12 + 1, 1)


def effects(result: DecompositionResult) -> dict[str, float]:
    """Total effect per factor and the entry/exit term."""
    r = result.result
    out = {f: float(r.factor_totals[k]) for k, f in enumerate(r.factors)}
    out["entry_exit"] = float(r.entry_exit.sum())
    return out


def localise(
    result: DecompositionResult, case: EventCase, shared: frozenset[str]
) -> list[dict[str, Any]]:
    """Rank and effect of every planted value inside the planted factor.

    The rank is ``None`` when the value moved nothing. For a factor with one value for the whole
    selection ``locatable`` is false and both are ``None``: there is nothing to rank (A-053).
    """
    ranking = rank_drivers(result, shared)
    driver = next((d for d in ranking if d.id == case.factor), None)
    locatable = case.factor not in shared
    out = []
    for dimension, values in case.places.items():
        group = (
            next((g for g in driver.groups if g.dimension == dimension), None) if driver else None
        )
        ranked = [v.value for v in group.values] if group else []
        for value in values:
            place = ranked.index(value) if value in ranked else None
            out.append(
                {
                    "dimension": dimension,
                    "value": value,
                    "rank": None if place is None else place + 1,
                    "of": len(result.by_dimension(dimension)),
                    "effect": (group.values[place].effect if group and place is not None else 0.0)
                    if locatable
                    else None,
                    "locatable": locatable,
                }
            )
    return out


def evaluate(
    gold: Any, expected: Any, catalog: Catalog, case: EventCase, start: date
) -> dict[str, Any]:
    """Decompose one event on both sides and compute the errors."""
    request = DecompositionRequest(
        case.metric, Period.month(previous_month(start)), Period.month(start), case.filters
    )
    found, planted = decompose(gold, catalog, request), decompose(expected, catalog, request)
    whole = replace(request, filters={})
    f, p = effects(found), effects(planted)
    dv = planted.result.total_change
    errors = {k: abs(f[k] - p[k]) / abs(dv) for k in p}
    return {
        "event": case.event,
        "metric": case.metric,
        "factor": case.factor,
        "filters": case.filters,
        "base": request.base.start.isoformat(),
        "comparison": request.comparison.start.isoformat(),
        "delta_found": found.result.total_change,
        "delta_planted": dv,
        "effect_found": f[case.factor],
        "effect_planted": p[case.factor],
        "error": errors[case.factor],
        "error_vs_effect": abs(f[case.factor] - p[case.factor]) / abs(p[case.factor]),
        "max_error_any_factor": max(errors.values()),
        "same_sign": (f[case.factor] > 0) == (p[case.factor] > 0),
        "within_target": errors[case.factor] <= TARGET,
        "effects_found": f,
        "effects_planted": p,
        "residual_found": found.result.residual,
        "residual_planted": planted.result.residual,
        "localisation": {
            "found": localise(decompose(gold, catalog, whole), case, catalog.shared_factors),
            "planted": localise(decompose(expected, catalog, whole), case, catalog.shared_factors),
        },
        "notices": [n.code for n in found.notices],
    }


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tier", default="S")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--db", type=Path, default=None, help="published database of the run")
    args = parser.parse_args()
    settings = Settings()
    paths = resolve_run(
        settings.data_dir, args.db or settings.analytic_db, tier=args.tier, seed=args.seed
    )
    truth = json.loads((paths.truth / "ground_truth.json").read_text(encoding="utf-8"))
    catalog = Catalog.load(
        settings.registry_path, settings.profiles_dir / f"{settings.profile}.yaml"
    )
    gold = db.connect(paths.analytic_db, read_only=True, settings=settings)
    expected = db.connect(settings=settings)
    try:
        meta = dict(gold.execute("SELECT key, value FROM etl_meta").fetchall())
        if meta.get("run_id") != paths.run_id:
            sys.exit(
                f"{paths.analytic_db} holds {meta.get('run_id')}, not {paths.run_id}: run make etl first"
            )
        expected.read_parquet((paths.truth / "expected_gold.parquet").as_posix()).create_view(
            "gold_kpi_agg"
        )
        rows = [
            evaluate(
                gold, expected, catalog, c, date.fromisoformat(truth["events"][c.event]["from"])
            )
            for c in cases(truth["events"])
        ]
    finally:
        gold.close()
        expected.close()
    dq = next(c for c in verify_etl(paths).checks if c.code == "E1")
    within = [r["event"] for r in rows if r["within_target"]]
    report = {
        "experiment": "E1",
        "data": "Synthetic (calibrated)",
        "run_id": paths.run_id,
        "content_hash": meta["content_hash"],
        "target_error": TARGET,
        "within_target": {"events": within, "count": len(within), "of": len(rows)},
        "within_target_vs_effect": sum(r["error_vs_effect"] <= TARGET for r in rows),
        "events": rows,
        "not_evaluated": {"G5": "seasonality is the shared background of every comparison"},
        "dq": {"passed": dq.passed, "detail": dq.detail, "numbers": dq.numbers},
        **provenance(),
    }
    lines = [
        f"# E1: planted events, {paths.run_id} (Synthetic, calibrated)",
        "",
        source_line(report),
        "",
        f"Target of KB §4.4: error of at most 1 to 2 % of |dV|. Met by {len(within)} of {len(rows)} "
        f"events ({', '.join(within) or 'none'}); relative to the planted effect "
        f"{report['within_target_vs_effect']} of {len(rows)} are within 2 %.",
        "",
        "| Event | Metric | Factor | Months | dV planted | effect planted | effect found | error (/|dV|) | error (/|effect|) | sign |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['event']} | {r['metric']} | {r['factor']} | {r['base'][:7]} -> {r['comparison'][:7]} "
            f"| {r['delta_planted']:,.0f} | {r['effect_planted']:,.0f} | {r['effect_found']:,.0f} "
            f"| {r['error']:.2%} | {r['error_vs_effect']:.2%} | {'ok' if r['same_sign'] else 'differs'} |"
        )
    lines += [
        "",
        "Localisation: rank of the planted value inside the planted factor, no filter "
        "(one run, one seed; the ranking is not tuned to the events)",
        "",
        "| Event | Factor | Dimension | Value | Rank found | Rank planted | Of | effect found |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        places = r["localisation"]
        for a, b in zip(places["found"], places["planted"], strict=True):
            if not a["locatable"]:
                lines.append(
                    f"| {r['event']} | {r['factor']} | {a['dimension']} | {a['value']} "
                    "| not located: one value for the whole selection | - | - | - |"
                )
                continue
            lines.append(
                f"| {r['event']} | {r['factor']} | {a['dimension']} | {a['value']} "
                f"| {a['rank'] or '-'} | {b['rank'] or '-'} | {a['of']} | {a['effect']:,.0f} |"
            )
    text = "\n".join(lines) + f"\n\nDQ: {dq.detail}\n"
    print(text)
    print(f"-> {store(f'e1_events_{paths.run_id}', report, text)}")


if __name__ == "__main__":
    main()
