"""Smoke test of the experiment scripts (small sizes; the full runs are `make experiments`)."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import duckdb
import numpy as np
import pytest

from kpitree.common.settings import Settings
from kpitree.engine.lmdi import RESIDUAL_RTOL
from kpitree.etl.paths import RunPaths
from kpitree.metrics.benchmarks import list_experiments
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period
from kpitree.metrics.whatif import add_months, months_available

EXPERIMENTS = Path(__file__).resolve().parents[1] / "experiments"
sys.path.append(str(EXPERIMENTS))  # the scripts import each other by name


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EXPERIMENTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(module)
    return module


def _profiles(settings: Settings) -> Settings:
    root = EXPERIMENTS.parent
    return settings.model_copy(
        update={"profiles_dir": root / "profiles", "registry_path": root / "metrics/registry.yaml"}
    )


def test_e3_is_seeded_and_lmdi_stays_within_tolerance() -> None:
    e3 = load("e3_methods")
    a, b = e3.run(40, seed=1), e3.run(40, seed=1)
    for method in ("lmdi", "lmdi_delta", "shapley", "sequential"):
        assert (
            a["methods"][method]["relative_residual"] == b["methods"][method]["relative_residual"]
        )
    for method in ("lmdi", "lmdi_delta"):
        assert a["methods"][method]["relative_residual"]["max"] <= RESIDUAL_RTOL
        assert a["methods"][method]["order_spread_24"]["max"] <= RESIDUAL_RTOL
    assert a["methods"]["sequential"]["order_spread_24"]["max"] > RESIDUAL_RTOL
    assert "| lmdi |" in e3.table(a)


def test_e1_maps_every_scored_event() -> None:
    e1 = load("e1_events")
    events = {
        "G1": {"class_id": "SUV", "branches": ["BR01"]},
        "G2": {"branch": ["BR01"]},
        "G3": {"branch": ["BR03"]},
        "G4": {"demand_multipliers": {"SUV": 1.2, "ECON": 0.95}},
        "G6": {"class_id": "PREM", "branches": ["BR03"]},
    }
    assert [c.event for c in e1.cases(events)] == ["G1", "G2", "G3", "G4", "G6", "G7"]
    places = {c.event: c.places for c in e1.cases(events)}
    assert places["G1"] == {"class": ["SUV"], "branch": ["BR01"]}
    assert places["G4"] == {"class": ["ECON", "SUV"]}
    assert places["G7"] == {}  # the cost shock is planted everywhere
    assert e1.previous_month(date(2024, 1, 1)) == date(2023, 12, 1)
    assert e1.previous_month(date(2024, 8, 1)) == date(2024, 7, 1)


def test_e3_agreement_and_telescoping() -> None:
    e3 = load("e3_methods")
    rng = e3.rng_for(3)
    gaps = e3.agreement([e3.scenario(rng) for _ in range(30)])
    assert "shapley" not in gaps and 0 < gaps["lmdi"]["median"] < gaps["laspeyres"]["median"]
    chain = e3.telescoping(3, chains=20)
    assert max(chain["max_relative_error"].values()) <= RESIDUAL_RTOL


def test_e2_agrees_with_the_true_versions(gold_t: tuple[RunPaths, Settings]) -> None:
    paths, settings = gold_t
    e2 = load("e2_pit_audit")
    # Tier T has six months of data, so the audits of the last twelve months do not exist there.
    e2.add_months = lambda first, n: add_months(first, max(n, -3))
    report = e2.measure(paths.analytic_db, paths.truth.parent, _profiles(settings))
    assert report["cross_check_agrees"] and set(report["audits"]) == {"tariffs", "costs", "fleet"}
    fleet = report["audits"]["fleet"]["whole_history"]
    assert fleet["total"]["difference"] == 0
    tariffs = report["audits"]["tariffs"]["whole_history"]
    for rows in (tariffs["by_month"], tariffs["by_class"], tariffs["by_branch"]):
        parts = sum(r["difference"] for r in rows.values())
        assert parts == pytest.approx(tariffs["total"]["difference"], abs=0.02 * len(rows))
    assert "all totals agree" in e2.markdown(report)
    json.dumps(report)


def test_e2_notices_a_wrong_total(
    gold: duckdb.DuckDBPyConnection, gold_t: tuple[RunPaths, Settings]
) -> None:
    e2 = load("e2_pit_audit")
    truth = gold_t[0].truth / "tariff_versions_true.parquet"
    con = duckdb.connect()
    gold.register("tariff_true", con.read_parquet(truth.as_posix()).to_arrow_table())
    con.close()
    whole = Period(date(2020, 1, 1), date(2030, 1, 1))
    found = {"total": {"pit": 1.0, "naive": 1.0}}
    assert not e2.cross_check(gold, "tariffs", whole, found)["agrees"]


def test_e4_scores_the_forecast_of_the_backtest(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    e4 = load("e4_backtest")
    end = months_available(gold, catalog)[1]
    s = e4.score_model(gold, catalog, Period(add_months(end, -2), end), "period", "x")
    # score_model stops when its arrays are not those of the service; the totals must follow.
    for output in ("revenue", "profit"):
        o = s[output]
        assert o["error"] == pytest.approx(o["actual"] - o["predicted"])
        assert sum(o["error_terms"].values()) == pytest.approx(o["error"])
        assert set(o["wape_by_class"]) == set(s["elasticity"])
        assert o["months_inside_90"] == sum(m["inside"] for m in o["months"])
    known = s["profit"]["with_known_cost_rates"]
    assert known["predicted"] != s["profit"]["predicted"]


def test_e5_measures_memory_and_growth(tmp_path: Path) -> None:
    e5 = load("e5_scale")
    before = e5.own_memory()
    block = np.ones(64 * e5.MIB // 8)
    after = e5.own_memory()
    assert before["rss"] > 1 and after["peak_rss"] >= before["peak_rss"]
    assert after["peak_rss"] > 60 and block.size
    (tmp_path / "a").write_bytes(b"x" * 10)
    assert e5.size_of(tmp_path) == 10 and e5.size_of(tmp_path / "missing") == 0
    flat = [{"rss": 100.0 + 50 * (i < 3)} for i in range(10)]
    assert e5.growth(flat, "rss") == 0  # warm-up of the first rounds is not a leak
    assert e5.growth([{"rss": 5.0 * i} for i in range(10)], "rss") == pytest.approx(5)


def test_a_stored_run_is_never_lost(tmp_path: Path) -> None:
    store = load("_store")
    old = {"run_at": "2026-01-01T00:00:00+00:00", "value": 1}
    (tmp_path / "e9.json").write_text(json.dumps(old), encoding="utf-8")
    (tmp_path / "e9.md").write_text("old\n", encoding="utf-8")
    new = {"run_at": "2026-01-02T03:04:05+00:00", "value": 2}
    kept = store.store("e9", new, "new", tmp_path)
    assert kept.name == "e9_20260102T030405Z.json"
    history = {p.name for p in (tmp_path / "history").iterdir()}
    assert history == {
        "e9_20260101T000000Z.json",
        "e9_20260101T000000Z.md",
        "e9_20260102T030405Z.json",
        "e9_20260102T030405Z.md",
    }
    assert json.loads((tmp_path / "e9.json").read_text(encoding="utf-8")) == new
    assert (tmp_path / "history" / "e9_20260101T000000Z.md").read_text(encoding="utf-8") == "old\n"
    with pytest.raises(FileExistsError):
        store.store("e9", new, "again", tmp_path)


def test_headlines_of_the_stored_experiments_are_the_numbers_of_the_files() -> None:
    """Every headline points at its value, for whatever results this checkout has."""
    for experiment in list_experiments(EXPERIMENTS / "results", "car_rental", real=False):
        for run in experiment.runs:
            assert run.headlines, run.file
            for h in run.headlines:
                value: object = run.payload
                for part in h.path.replace("[", ".[").split("."):
                    if part.startswith("["):
                        assert isinstance(value, list)
                        value = value[int(part[1:-1])]
                    else:
                        assert isinstance(value, dict)
                        value = value[part]
                assert value == h.value, (run.file, h.path)


def test_every_figure_is_drawn_from_the_stored_results_and_repeats(tmp_path: Path) -> None:
    figures = load("figures")
    first = figures.draw(EXPERIMENTS / "results", tmp_path / "a")
    second = figures.draw(EXPERIMENTS / "results", tmp_path / "b")
    assert {p.suffix for p in first} == {".png", ".svg"}
    assert {p.stem[:2] for p in first} == {"e1", "e2", "e3", "e4", "e5", "e6"}
    for a, b in zip(first, second, strict=True):
        assert a.read_bytes() == b.read_bytes(), a.name


def test_e4_summary_shows_the_reference_without_a_model() -> None:
    e4 = load("e4_backtest")
    stored = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((EXPERIMENTS / "results").glob("e4_backtest_*.json"))
    ]
    summary = e4.summarise(stored)
    for report, row in zip(stored, summary["runs"], strict=True):
        last_year = report["models"]["kb"]["last_year"]
        assert row["revenue_last_year"]["wape"] == last_year["revenue"]["wape"]
        assert row["profit_last_year"]["wape"] == last_year["profit"]["wape"]
    lines = [x for x in e4.summary_markdown(summary).splitlines() if x.startswith("|")]
    assert len({x.count("|") for x in lines}) == 1  # as many cells as headings
