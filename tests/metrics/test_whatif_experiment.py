"""Smoke test of experiments/whatif_check.py on the tier-T gold (the full run is on tier S)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import duckdb

from kpitree.common.settings import Settings
from kpitree.etl.paths import RunPaths
from kpitree.metrics.models import Catalog

SCRIPT = Path(__file__).resolve().parents[2] / "experiments" / "whatif_check.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("whatif_check", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["whatif_check"] = module
    spec.loader.exec_module(module)
    return module


def test_check_reports_every_class_and_is_deterministic(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, gold_t: tuple[RunPaths, Settings]
) -> None:
    paths, _ = gold_t
    truth = json.loads((paths.truth / "ground_truth.json").read_text(encoding="utf-8"))
    out = _load().check(gold, catalog, truth["true_price_elasticity"], paths.run_id, latency_runs=3)
    assert [c["class"] for c in out["elasticity"]] == sorted(truth["true_price_elasticity"])
    assert out["determinism"]["identical"] and out["determinism"]["seed_changes_with_lever"]
    assert out["latency"]["simulate"]["runs"] == 3
    assert out["covered"] == sum(c["inside"] for c in out["elasticity"])
    json.dumps(out)  # serialisable
