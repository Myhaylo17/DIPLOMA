"""Stored experiment results for the Methods Lab (KB §4.4, §5 ``GET /benchmarks``).

The API never runs an experiment and never invents a number: it lists the JSON files the
experiment scripts wrote to ``experiments/results/`` and reads headline values out of them. An
experiment without a file is reported as ``not_run``. File names are found by listing the
directory and matching a fixed pattern, never by building a path from a request.

A profile sees only the experiments that say something about its data: results on one data set
must not be read as results on another (:data:`Scope`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from kpitree.common.settings import is_workspace_id

# generator: needs the generator's runs and ground truth (profiles with the SCD2 pipeline).
# engine: a property of the math, true for every profile.
# real: measured on one real file; only the profile named in the result file sees it.
Scope = Literal["generator", "engine", "real"]


@dataclass(frozen=True)
class ExperimentDef:
    """An experiment of KB §4.4.

    Attributes:
        id: Short id (``e1``).
        title: Name for the card.
        priority: ``Must`` (shown live) or ``Should``.
        pattern: Glob of the result files, ``None`` while no script exists.
        command: Command that produces the result.
        note: Status of the experiment in the plan.
        scope: Which profiles the results speak about.
    """

    id: str
    title: str
    priority: str
    pattern: str | None
    command: str
    note: str
    scope: Scope = "generator"


EXPERIMENTS: Final[tuple[ExperimentDef, ...]] = (
    ExperimentDef(
        "e1",
        "E1: planted events recovered",
        "Must",
        "e1_events_*.json",
        "make experiments",
        "Noisy data against the noise-free expectation, tiers S and M.",
    ),
    ExperimentDef(
        "e2",
        "E2: PIT against naive valuation",
        "Must",
        "e2_pit_*.json",
        "make experiments",
        "The past valued at today's versions; also live on the audit page.",
    ),
    ExperimentDef(
        "e3",
        "E3: methods on random scenarios",
        "Must",
        "e3_methods.json",
        "make experiments",
        "10,000 seeded scenarios.",
        "engine",
    ),
    ExperimentDef(
        "whatif",
        "What-If: elasticity recovery",
        "Must",
        "whatif_*.json",
        "make experiments",
        "Gate check of Phase 4 (4 of 5 classes inside the 95 % CI).",
    ),
    ExperimentDef(
        "e4",
        "E4: WAPE backtest",
        "Should",
        "e4_backtest_*.json",
        "make experiments",
        "Trained on 24 months, tested on the next 12. Synthetic data: a test of the method.",
    ),
    ExperimentDef(
        "e5",
        "E5: scale benchmark S / M / L",
        "Should",
        "e5_scale_*.json",
        "make e5",
        "ETL and API on one machine; memory is that of the whole process.",
    ),
    ExperimentDef(
        "e6",
        "E6: real data",
        "Should",
        "e6_*.json",
        "make e6",
        "Universality check on a real booking file (revenue only).",
        "real",
    ),
)


@dataclass(frozen=True)
class Headline:
    """A value read from a result file.

    Attributes:
        label: What it is.
        value: The number as stored.
        unit: ``share``, ``count``, ``microseconds``, ``elasticity`` or ``money``.
        path: Where it sits in the JSON file.
    """

    label: str
    value: float
    unit: str
    path: str


@dataclass(frozen=True)
class RunFile:
    """One result file."""

    stem: str
    file: str
    run_id: str | None
    data_label: str | None
    run_at: str | None
    modified: datetime
    headlines: tuple[Headline, ...]
    payload: dict[str, Any]


@dataclass(frozen=True)
class ExperimentResult:
    """An experiment with its result files (none: ``not_run``)."""

    definition: ExperimentDef
    runs: tuple[RunFile, ...]

    @property
    def status(self) -> str:
        """``available`` or ``not_run``."""
        return "available" if self.runs else "not_run"


def _headlines(exp: str, p: dict[str, Any]) -> list[Headline]:
    """Headline values of a result file; a malformed file or entry is skipped, not fatal."""
    try:
        return _read_headlines(exp, p)
    except (KeyError, TypeError, ValueError):
        return []


def _read_headlines(exp: str, p: dict[str, Any]) -> list[Headline]:
    out: list[Headline] = []
    if exp == "e1":
        for i, e in enumerate(p.get("events", [])):
            out.append(
                Headline(
                    f"{e['event']} ({e['factor']}): error vs planted",
                    e["error"],
                    "share",
                    f"events[{i}].error",
                )
            )
        nums = p.get("dq", {}).get("numbers", {})
        for key in ("recall", "precision"):
            if key in nums:
                out.append(Headline(f"DQ {key}", nums[key], "share", f"dq.numbers.{key}"))
    elif exp == "e3":
        for m, r in p.get("methods", {}).items():
            out.append(
                Headline(
                    f"{m}: largest relative residual",
                    r["relative_residual"]["max"],
                    "share",
                    f"methods.{m}.relative_residual.max",
                )
            )
            out.append(
                Headline(
                    f"{m}: median time per call",
                    r["microseconds_per_call"]["median"],
                    "microseconds",
                    f"methods.{m}.microseconds_per_call.median",
                )
            )
    elif exp == "whatif":
        if "covered" in p:
            out.append(
                Headline(
                    "Classes with the true elasticity inside the 95 % CI",
                    p["covered"],
                    "count",
                    "covered",
                )
            )
        for i, e in enumerate(p.get("elasticity", [])):
            out.append(
                Headline(
                    f"{e['class']}: estimated elasticity",
                    e["estimate"],
                    "elasticity",
                    f"elasticity[{i}].estimate",
                )
            )
    elif exp == "e2":
        for audit, periods in p.get("audits", {}).items():
            at = f"audits.{audit}.whole_history"
            whole = periods["whole_history"]
            if "moved" in whole:  # the total stays, only the split between segments changes
                value, path = whole["moved"]["value"], f"{at}.moved.value"
                out.append(Headline(f"{audit}: value in another segment", value, "money", path))
                continue
            total = whole["total"]
            for key, unit in (("difference", "money"), ("relative", "share")):
                out.append(
                    Headline(f"{audit}: naive minus PIT", total[key], unit, f"{at}.total.{key}")
                )
    elif exp == "e4":
        for label, unit, path in _E4_HEADLINES:
            out.append(Headline(label, _at(p, path), unit, path))
    elif exp == "e5":
        for label, path in _E5_HEADLINES:
            out.append(Headline(label, _at(p, path), "count", path))
        for i, e in enumerate(p["api"]["endpoints"]):
            if e["name"] in _E5_ENDPOINTS:
                path = f"api.endpoints[{i}].warm_ms.p95"
                label = f"{_E5_ENDPOINTS[e['name']]}, p95 in ms"
                out.append(Headline(label, e["warm_ms"]["p95"], "count", path))
    elif exp == "e6":
        for label, unit, section, key in _E6_HEADLINES:
            out.append(Headline(label, p[section][key], unit, f"{section}.{key}"))
    return out


def _at(payload: dict[str, Any], path: str) -> float:
    """The number at a dotted path."""
    value: Any = payload
    for key in path.split("."):
        value = value[key]
    if not isinstance(value, int | float):
        raise TypeError(path)
    return float(value)


_E4_HEADLINES: Final[tuple[tuple[str, str, str], ...]] = (
    ("Revenue: WAPE", "share", "models.kb.revenue.wape"),
    ("Profit: WAPE", "share", "models.kb.profit.wape"),
    (
        "Profit: WAPE with known cost rates",
        "share",
        "models.kb.profit.with_known_cost_rates.wape",
    ),
    ("Revenue: months inside the 90 % interval", "count", "models.kb.revenue.months_inside_90"),
    ("Profit: months inside the 90 % interval", "count", "models.kb.profit.months_inside_90"),
)
_E5_HEADLINES: Final[tuple[tuple[str, str], ...]] = (
    ("Raw bookings", "raw_bookings"),
    ("ETL time, seconds", "etl.median_seconds"),
    ("ETL peak memory, MiB", "etl.peak_rss_mib"),
    ("ETL spill to disk, MiB", "etl.peak_spill_mib"),
)
_E5_ENDPOINTS: Final[dict[str, str]] = {
    "decomposition": "Decomposition request",
    "whatif_simulate": "Simulation request",
}
_E6_HEADLINES: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("Rows in the source file", "count", "dataset", "rows"),
    ("Share of rows quarantined", "share", "dq", "quarantine_share"),
    ("Comparisons decomposed", "count", "lmdi", "comparisons"),
    ("Largest relative LMDI residual", "share", "lmdi", "max_relative_residual"),
    ("Median time of one decomposition request", "microseconds", "latency", "median_us"),
)


_STEM = re.compile(r"^[A-Za-z0-9_.\-]{1,120}$")


def _read(path: Path, exp: str) -> RunFile | None:
    if not _STEM.fullmatch(path.stem):
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    run_at = payload.get("run_at") or payload.get("generated_at")
    return RunFile(
        stem=path.stem,
        file=path.name,
        run_id=payload.get("run_id"),
        data_label=payload.get("data"),
        run_at=run_at if isinstance(run_at, str) else None,
        modified=modified,
        headlines=tuple(_headlines(exp, payload)),
        payload=payload,
    )


def list_experiments(results_dir: Path, profile: str, *, real: bool) -> list[ExperimentResult]:
    """The experiments of KB §4.4 that concern ``profile``, with the result files that exist now.

    Args:
        results_dir: Where the experiment scripts write.
        profile: Profile id.
        real: Whether the profile reads a real flat file instead of generator runs.
    """
    out = []
    skipped = {"generator" if real else "real"}
    if is_workspace_id(profile):  # no experiment ran on an uploaded file
        skipped = {"generator", "real"}
    for d in EXPERIMENTS:
        if d.scope in skipped:
            continue
        runs: list[RunFile] = []
        if d.pattern is not None and results_dir.is_dir():
            for path in sorted(results_dir.glob(d.pattern)):
                run = _read(path, d.id)
                if run is not None and (d.scope != "real" or run.payload.get("profile") == profile):
                    runs.append(run)
        out.append(ExperimentResult(d, tuple(runs)))
    return out
