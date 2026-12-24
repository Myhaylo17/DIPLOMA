"""Concentration service: the hierarchy on real and hand-made decompositions (ADR-0022 F3)."""

from __future__ import annotations

import itertools
from datetime import date

import duckdb
import numpy as np
import pytest

from kpitree.common.errors import RequestError
from kpitree.engine.composite import Component, combine
from kpitree.engine.lmdi import ZERO_MODES
from kpitree.engine.lmdi import decompose as lmdi
from kpitree.metrics.concentration import (
    ROUNDING_RTOL,
    ConcentrationResult,
    NodeView,
    analyse,
    concentrate,
    resolve_dims,
)
from kpitree.metrics.decomposition import DecompositionRequest, DecompositionResult
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period

REL = 1e-12


def months(gold: duckdb.DuckDBPyConnection) -> list[date]:
    return [
        r[0] for r in gold.execute("SELECT DISTINCT period FROM gold_kpi_agg ORDER BY 1").fetchall()
    ]


def kids(nodes: tuple[NodeView, ...]) -> dict[str, list[NodeView]]:
    out: dict[str, list[NodeView]] = {}
    for n in nodes:
        if n.parent is not None:
            out.setdefault(n.parent, []).append(n)
    return out


def check_adds_up(res: ConcentrationResult) -> None:
    """Effect, share and size of the children add up to the parent, relative to the scale."""
    scale = res.decomposition.result.scale
    by_id = {n.id: n for n in res.nodes}
    assert len(by_id) == len(res.nodes)
    for pid, group in kids(res.nodes).items():
        p = by_id[pid]
        assert abs(p.effect - sum(k.effect for k in group)) <= REL * scale
        if p.share is not None:
            assert abs(p.share - sum(k.share or 0.0 for k in group)) <= REL
        if p.level != "total":
            for name in ("base", "comparison", "size"):
                assert abs(getattr(p, name) - sum(getattr(k, name) for k in group)) <= REL * scale


@pytest.mark.parametrize("mode", ZERO_MODES)
@pytest.mark.parametrize("metric", ["revenue", "variable_costs", "profit"])
def test_children_add_up_on_gold_for_every_order_of_dimensions(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, metric: str, mode: str
) -> None:
    m = months(gold)
    request = DecompositionRequest(
        metric,
        Period.month(m[0]),
        Period.month(m[-1]),
        zero_mode=mode,  # type: ignore[arg-type]
    )
    results = [
        analyse(gold, catalog, request, order)
        for order in itertools.permutations(catalog.profile.segment_by)
    ]
    assert len(results) == 2
    for res in results:
        check_adds_up(res)
        total = res.nodes[0]
        assert total.id == "total" and total.share == pytest.approx(1.0)
        # nothing entered here, so the tree holds the whole explained change
        assert res.not_drawn == 0
        assert total.effect == pytest.approx(res.change - res.residual, abs=1e-6)
    a, b = results
    assert [s.id for s in a.scopes] == ["total", *a.decomposition.result.factors]
    assert a.scopes == b.scopes  # the order of the levels changes no scope
    top = {n.id: n for n in a.nodes if n.parent in (None, "total")}
    other = {n.id: n for n in b.nodes if n.parent in (None, "total")}
    assert top == other  # so do the total and the factor nodes


def test_labels_paths_and_levels_follow_the_order(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    m = months(gold)
    request = DecompositionRequest("revenue", Period.month(m[0]), Period.month(m[1]))
    res = analyse(gold, catalog, request, ["branch", "class"])
    assert res.dims == ("branch", "class")
    reg = catalog.registry
    by_id = {n.id: n for n in res.nodes}
    assert by_id["total"].label == reg.metrics["revenue"].label
    assert by_id["fx.price"].label == reg.factors["price"].label
    assert by_id["fx.price"].level == "factor" and by_id["fx.price"].path == {}
    top = [n for n in res.nodes if n.parent == "fx.price"]
    assert {n.dimension for n in top} == {"branch"}
    shown = catalog.profile.dimensions["branch"].value_labels
    assert all(n.label == shown.get(n.path["branch"], n.path["branch"]) for n in top)
    leaves = [n for n in res.nodes if n.id.startswith("fx.price.") and n.dimension == "class"]
    assert leaves and all(set(n.path) == {"branch", "class"} for n in leaves)
    assert len(leaves) == res.segments


def test_scope_top_lists_the_largest_segments(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    m = months(gold)
    res = analyse(
        gold, catalog, DecompositionRequest("profit", Period.month(m[0]), Period.month(m[-1]))
    )
    for s in res.scopes:
        c = s.concentration
        assert len(s.top) == len(c.top) and (s.top_count >= len(s.top))
        effects = [abs(t.effect) for t in s.top]
        assert effects == sorted(effects, reverse=True)
        if c.verdict not in ("no_change", "shared_factor"):
            assert sum(t.share for t in s.top) == pytest.approx(c.top_share)
            assert sum(t.size_share for t in s.top) == pytest.approx(c.top_size_share)
        assert all(set(t.key) == set(catalog.profile.segment_by) for t in s.top)
    total = res.scopes[0]
    assert total.effect == pytest.approx(res.change)


def test_dims_must_be_a_permutation_of_segment_by(catalog: Catalog) -> None:
    assert resolve_dims(catalog, None) == tuple(catalog.profile.segment_by)
    assert resolve_dims(catalog, []) == tuple(catalog.profile.segment_by)
    for bad in (["class"], ["class", "class"], ["class", "branch", "branch"], ["class", "x"]):
        with pytest.raises(RequestError):
            resolve_dims(catalog, bad)


# ---- hand-made decompositions: n = 0, 1, 2, entrants, no change -------------------------------


def made(
    catalog: Catalog, segments: list[tuple[str, str]], x0: np.ndarray, x1: np.ndarray
) -> DecompositionResult:
    """A revenue decomposition of given factor values (rows = segments)."""
    spec = catalog.components("revenue")[0][0]
    request = DecompositionRequest(
        "revenue",
        Period(date(2025, 1, 1), date(2025, 2, 1)),
        Period(date(2025, 2, 1), date(2025, 3, 1)),
    )
    comp = Component("revenue", 1, lmdi(x0, x1, spec.factor_ids))
    return DecompositionResult(
        profile="car_rental",
        request=request,
        grain="monthly",
        table="gold_kpi_agg",
        dimensions=tuple(catalog.profile.segment_by),
        segments=tuple(segments),
        result=combine("revenue", [comp]),
        notices=(),
        queries=(),
    )


def grid(n_class: int, n_branch: int) -> list[tuple[str, str]]:
    return [(f"C{i}", f"B{j}") for i in range(n_class) for j in range(n_branch)]


def factors(n: int, scale: float = 1.0) -> np.ndarray:
    base = np.array([10.0, 0.5, 2.0, 100.0])
    return np.tile(base, (n, 1)) * scale


@pytest.mark.parametrize("n", [1, 2])
def test_one_or_two_segments_have_no_verdict(catalog: Catalog, n: int) -> None:
    x0, x1 = factors(n), factors(n) * np.array([1.0, 1.0, 1.0, 1.2])
    res = concentrate(catalog, made(catalog, grid(1, n), x0, x1))
    assert res.segments == n
    assert {s.concentration.verdict for s in res.scopes} == {"too_few_segments"}
    check_adds_up(res)


def test_no_segments_at_all(catalog: Catalog) -> None:
    res = concentrate(catalog, made(catalog, [], np.zeros((0, 4)), np.zeros((0, 4))))
    assert (res.segments, res.not_drawn, res.change) == (0, 0, 0.0)
    assert {s.concentration.verdict for s in res.scopes} == {"too_few_segments"}
    assert next(iter(res.nodes)).id == "total"
    assert all(s.top == () for s in res.scopes)


def test_no_change_in_any_scope(catalog: Catalog) -> None:
    x = factors(6)
    res = concentrate(catalog, made(catalog, grid(3, 2), x, x.copy()))
    assert {s.concentration.verdict for s in res.scopes} == {"no_change"}
    assert all(n.share is None for n in res.nodes)
    assert res.change == 0.0


def test_a_factor_that_moves_only_by_rounding_is_no_change_but_a_small_real_one_is_not(
    catalog: Catalog,
) -> None:
    x0 = factors(10)
    cent = x0.copy()
    cent[:, 3] *= 1 + ROUNDING_RTOL / 10  # about a hundredth of the tolerance, as scale share
    small = x0.copy()
    small[:, 3] *= 1 + ROUNDING_RTOL * 1e4
    noise_res = concentrate(catalog, made(catalog, grid(5, 2), x0, cent))
    real_res = concentrate(catalog, made(catalog, grid(5, 2), x0, small))
    for res in (noise_res, real_res):
        assert res.decomposition.result.scale > 0
        check_adds_up(res)  # the hierarchy stays exact either way
    noise = noise_res.scopes[-1]
    assert noise.id == "price" and noise.effect != 0.0
    assert noise.concentration.verdict == "no_change"
    assert noise.concentration.hhi is None and noise.concentration.top_share is None
    assert noise.top == () and noise_res.scopes[0].concentration.verdict == "no_change"
    assert next(n for n in noise_res.nodes if n.id == "fx.price").effect == noise.effect
    real = real_res.scopes[-1]
    assert real.concentration.verdict in ("systemic", "localized")
    assert real.concentration.hhi is not None and len(real.top) == real.top_count


def test_a_shared_factor_gets_no_verdict_and_no_segments(catalog: Catalog) -> None:
    x0 = factors(10)
    x1 = x0 * np.array([1.3, 0.9, 1.0, 1.0])
    x1[4, 3] *= 1.5  # the price of one segment
    res = concentrate(catalog, made(catalog, grid(5, 2), x0, x1))
    scopes = {s.id: s for s in res.scopes}
    for fid in ("capacity", "utilization"):
        c = scopes[fid].concentration
        assert (c.verdict, c.hhi, c.top_share, c.excess) == ("shared_factor", None, None, None)
        assert scopes[fid].top == () and c.gross > 0
        assert scopes[fid].effect != 0.0  # the total of the factor stays
        node = next(n for n in res.nodes if n.id == f"fx.{fid}")
        assert node.effect == pytest.approx(scopes[fid].effect)
        assert not [n for n in res.nodes if n.parent == node.id]
    assert scopes["price"].concentration.verdict == "localized"
    assert [n for n in res.nodes if n.parent == "fx.price"]
    (note,) = [n for n in res.notices if n.code == "shared_factors"]
    assert note.context["factors"] == [scopes["capacity"].label, scopes["utilization"].label]
    check_adds_up(res)


def test_the_effect_of_a_shared_factor_follows_the_size_of_the_segment(catalog: Catalog) -> None:
    """Why there is no verdict: the split is the same whichever segment made the total change."""
    x0 = factors(4)
    x0[:, 2] = [4.0, 3.0, 2.0, 1.0]
    x1 = x0 * np.array([1.4, 1.0, 1.0, 1.0])
    r = made(catalog, grid(2, 2), x0, x1).result
    assert r.effects[:, 0] / r.effects[:, 0].sum() == pytest.approx([0.4, 0.3, 0.2, 0.1])


def test_one_segment_moving_alone_is_localized(catalog: Catalog) -> None:
    x0 = factors(10)
    x1 = x0.copy()
    x1[4, 3] *= 1.5  # the price of one segment
    res = concentrate(catalog, made(catalog, grid(5, 2), x0, x1))
    verdicts = {s.id: s.concentration.verdict for s in res.scopes}
    assert verdicts["total"] == verdicts["price"] == "localized"
    assert verdicts["utilization"] == "no_change"
    total = res.scopes[0]
    assert total.top[0].key == {"class": "C2", "branch": "B0"}
    assert total.concentration.top_share == pytest.approx(1.0)
    check_adds_up(res)


def test_proportional_change_with_a_dominant_segment_is_systemic(catalog: Catalog) -> None:
    x0 = factors(10)
    x0[0, 2] *= 100.0  # one segment is a hundred times larger
    x1 = x0.copy()
    x1[:, 1] *= 1.1  # every segment gains 10 % utilization
    res = concentrate(catalog, made(catalog, grid(5, 2), x0, x1))
    total = res.scopes[0]
    assert total.concentration.top_share is not None and total.concentration.top_share > 0.5
    assert total.concentration.verdict == "systemic"
    assert total.concentration.excess == pytest.approx(0.0, abs=1e-9)


def test_entrants_are_in_the_tree_but_have_no_area(catalog: Catalog) -> None:
    x0 = factors(6)
    x1 = x0 * np.array([1.0, 1.0, 1.0, 1.1])
    x0[5] = 0.0  # the last segment did not exist in the base period
    res = concentrate(catalog, made(catalog, grid(3, 2), x0, x1))
    assert (res.segments, res.not_drawn) == (6, 1)
    assert "segments_not_drawn" in [n.code for n in res.notices]
    assert {"accounting_split", "conventions"} <= {n.code for n in res.notices}
    total = res.nodes[0]
    assert total.comparison == pytest.approx(res.decomposition.result.v1.sum())
    leaves = [n for n in res.nodes if n.path == {"class": "C2", "branch": "B1"}]
    assert leaves and all(n.size == 0.0 for n in leaves)  # in the table, without area
    assert any(n.level == "entry_exit" for n in res.nodes)
    entered = res.decomposition.result.entry_exit[5]
    assert entered == pytest.approx(x1[5].prod())
    assert res.scopes[0].effect == pytest.approx(res.change)  # the total scope still has it
    # the tree holds the whole change, the entrant's too
    assert total.effect == pytest.approx(res.change - res.residual)
    branch = next(n for n in res.nodes if n.id == "fx.entry_exit")
    assert branch.effect == pytest.approx(entered)
    check_adds_up(res)


def test_an_exit_makes_an_entry_exit_branch(catalog: Catalog) -> None:
    x0 = factors(6)
    x1 = x0 * np.array([1.0, 1.0, 1.0, 1.1])
    x1[2] = 0.0  # segment left
    res = concentrate(catalog, made(catalog, grid(3, 2), x0, x1))
    assert res.not_drawn == 0
    branch = next(n for n in res.nodes if n.level == "entry_exit")
    assert branch.label == "Entry/Exit" and branch.factor == "entry_exit"
    assert branch.effect == pytest.approx(-x0[2].prod())
    assert sum(n.effect for n in res.nodes if n.parent == "total") == pytest.approx(
        res.nodes[0].effect
    )
    check_adds_up(res)
