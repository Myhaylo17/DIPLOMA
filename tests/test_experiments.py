"""Smoke test of the experiment scripts (small sizes; the full runs are `make experiments`)."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

from kpitree.engine.lmdi import RESIDUAL_RTOL

EXPERIMENTS = Path(__file__).resolve().parents[1] / "experiments"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EXPERIMENTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(module)
    return module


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
