"""Concentration of a change: verdict rules, bounds and a hierarchy that adds up (ADR-0022 F3)."""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from kpitree.common.errors import EngineError
from kpitree.engine.concentration import (
    EXCESS_MIN,
    MIN_SEGMENTS,
    TOP_PART,
    TOP_SHARE_MIN,
    Node,
    concentration,
    hierarchy,
)

TOL = 1e-12
ENTRY_EXIT = "entry_exit"


def spread(n: int, k: int = 0, amount: float = 1.0) -> np.ndarray:
    """``n`` zero effects with ``amount`` in position ``k``."""
    out = np.zeros(n)
    out[k] = amount
    return out


# ---- the verdict ---------------------------------------------------------------------------


def test_constants_are_the_adr_conventions() -> None:
    assert (TOP_PART, TOP_SHARE_MIN, EXCESS_MIN, MIN_SEGMENTS) == (5, 0.50, 0.10, 3)


@pytest.mark.parametrize("n", [0, 1, 2])
def test_fewer_than_three_segments_have_no_verdict(n: int) -> None:
    c = concentration(np.arange(1.0, n + 1), np.ones(n), TOL)
    assert c.verdict == "too_few_segments"
    assert c.gross == pytest.approx(n * (n + 1) / 2)


def test_two_segments_never_count_as_localized_even_when_one_moves_alone() -> None:
    c = concentration(np.array([5.0, 0.0]), np.array([1.0, 1.0]), TOL)
    assert c.verdict == "too_few_segments" and c.top_share == 1.0


@pytest.mark.parametrize("n", [0, 1, 2, 3, 10])
def test_no_change_has_no_ratios_and_no_top(n: int) -> None:
    c = concentration(np.zeros(n), np.ones(n), TOL)
    assert c.verdict == ("too_few_segments" if n < 3 else "no_change")
    assert c.gross == 0.0
    assert (c.hhi, c.hhi_floor, c.effective, c.top_share, c.top_size_share) == (None,) * 5
    assert c.top == ()


def test_effects_within_the_tolerance_count_as_zero() -> None:
    e = np.array([1e-13, -1e-13, 1e-13, 0.0])
    c = concentration(e, np.ones(4), 1e-12)
    assert c.verdict == "no_change" and c.top == ()
    moved = concentration(np.array([1e-13, 5.0, -1e-13, 0.0]), np.ones(4), 1e-12)
    assert moved.gross == pytest.approx(5.0) and moved.hhi == pytest.approx(1.0)


def test_one_moved_segment_is_localized() -> None:
    c = concentration(spread(10, 3, -7.0), np.ones(10), TOL)
    assert c.verdict == "localized"
    assert c.top == (3,)  # K would be 2, but only one segment moved
    assert c.top_share == pytest.approx(1.0)
    assert c.top_size_share == pytest.approx(0.1)
    assert c.hhi == pytest.approx(1.0) and c.effective == pytest.approx(1.0)
    assert c.hhi_floor == pytest.approx(0.1)
    assert c.excess == pytest.approx(0.9)


@pytest.mark.parametrize("moved", range(12))
def test_segments_that_did_not_move_never_fill_the_top(moved: int) -> None:
    weight = np.full(12, 10.0)
    weight[[(moved + 1) % 12, (moved + 2) % 12]] = 450.0  # two heavy segments that stay still
    c = concentration(spread(12, moved, 5.0), weight, TOL)
    assert c.top == (moved,) and c.verdict == "localized"


@given(st.permutations(range(8)))
def test_the_verdict_of_tied_effects_does_not_depend_on_the_order(order: list[int]) -> None:
    e = np.array([3.0, 3.0, 3.0, 1.0, 1.0, 0.0, 0.0, 0.0])
    w = np.array([1.0, 50.0, 20.0, 5.0, 5.0, 90.0, 2.0, 2.0])
    a, b = concentration(e, w, TOL), concentration(e[order], w[order], TOL)
    assert (a.verdict, a.top_share) == (b.verdict, b.top_share)
    assert a.top_size_share == pytest.approx(b.top_size_share)


def test_a_shared_factor_has_no_indices_but_keeps_the_gross_movement() -> None:
    e = np.array([10.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    c = concentration(e, np.ones(6), TOL, shared=True)
    assert c.verdict == "shared_factor" and c.gross == pytest.approx(15.0)
    assert (c.hhi, c.effective, c.top_share, c.excess, c.top) == (None, None, None, None, ())
    assert concentration(np.zeros(6), np.ones(6), TOL, shared=True).verdict == "no_change"
    assert concentration(e[:2], np.ones(2), TOL, shared=True).verdict == "shared_factor"
    assert concentration(e[:1], np.ones(1), TOL, shared=True).verdict == "too_few_segments"


def test_even_change_is_systemic() -> None:
    c = concentration(np.full(10, 2.0), np.ones(10), TOL)
    assert c.verdict == "systemic"
    assert c.hhi_floor is not None and c.hhi == pytest.approx(c.hhi_floor)
    assert c.effective == pytest.approx(10.0)
    assert c.excess == pytest.approx(0.0)


def test_proportional_change_with_one_dominant_segment_is_systemic() -> None:
    weight = np.array([80.0, 5, 5, 4, 3, 1, 1, 0.5, 0.3, 0.2])
    c = concentration(weight * 0.07, weight, TOL)  # every segment moves by 7 % of its size
    assert c.top_share is not None and c.excess is not None
    assert c.top_share >= TOP_SHARE_MIN  # the top fifth carries most of the movement
    assert c.excess == pytest.approx(0.0, abs=1e-12)  # but exactly as much as it weighs
    assert c.verdict == "systemic"


def test_a_big_segment_that_moves_more_than_its_size_is_localized() -> None:
    weight = np.array([40.0, 10, 10, 10, 10, 10, 5, 3, 1, 1])
    effects = np.array([30.0, 1, 1, 1, 1, 1, 0.5, 0.3, 0.1, 0.1])
    c = concentration(effects, weight, TOL)
    assert c.verdict == "localized" and c.top[0] == 0


def test_top_ties_are_broken_by_position() -> None:
    c = concentration(np.array([1.0, -1.0, 1.0, 1.0, 1.0, 1.0]), np.ones(6), TOL)
    assert c.top == (0, 1)


def test_signs_do_not_matter_for_concentration() -> None:
    e = np.array([4.0, -3.0, 2.0, -1.0, 0.5, 0.25, 0.1])
    w = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
    a, b = concentration(e, w, TOL), concentration(np.abs(e), w, TOL)
    assert a == b


def test_shapes_must_match() -> None:
    with pytest.raises(EngineError):
        concentration(np.ones(3), np.ones(4), TOL)


@st.composite
def effects_and_weights(draw: st.DrawFn, min_n: int = 0) -> tuple[np.ndarray, np.ndarray]:
    n = draw(st.integers(min_n, 40))
    e = draw(st.lists(st.floats(-1e6, 1e6), min_size=n, max_size=n))
    w = draw(st.lists(st.floats(1e-3, 1e6), min_size=n, max_size=n))
    return np.array(e), np.array(w)


@given(effects_and_weights(min_n=3))
@example((spread(6, 5), np.ones(6)))  # one of six moved: the top is smaller than the fifth
@settings(max_examples=200, deadline=None)
def test_bounds_of_the_indices(data: tuple[np.ndarray, np.ndarray]) -> None:
    e, w = data
    n = len(e)
    c = concentration(e, w, TOL)
    # Only segments that moved can be in the top (ADR-0022, F3).
    k = min(math.ceil(n / TOP_PART), int(np.count_nonzero(np.abs(e) > TOL)))
    if c.verdict == "no_change":
        assert c.top == () and c.hhi is None
        return
    assert c.hhi is not None and c.hhi_floor is not None and c.effective is not None
    assert c.top_share is not None and c.top_size_share is not None and c.excess is not None
    assert c.hhi_floor == pytest.approx(1 / n)
    assert c.hhi_floor - 1e-12 <= c.hhi <= 1 + 1e-12
    assert 1 - 1e-9 <= c.effective <= n + 1e-9
    assert c.effective == pytest.approx(1 / c.hhi)
    assert len(c.top) == k and len(set(c.top)) == k
    assert k / n - 1e-12 <= c.top_share <= 1 + 1e-12  # the K largest hold at least their count
    assert 0 < c.top_size_share <= 1 + 1e-12
    assert c.excess == pytest.approx(c.top_share - c.top_size_share)
    if c.verdict == "localized":
        assert c.top_share >= TOP_SHARE_MIN and c.excess >= EXCESS_MIN - 1e-12
    else:
        assert c.verdict == "systemic"
        assert c.top_share < TOP_SHARE_MIN or c.excess < EXCESS_MIN


@given(effects_and_weights(min_n=3), st.floats(1e-3, 1e3), st.randoms(use_true_random=False))
@settings(max_examples=150, deadline=None)
def test_scale_and_order_of_segments_change_nothing(
    data: tuple[np.ndarray, np.ndarray], factor: float, rnd: object
) -> None:
    e, w = data
    mag = np.abs(e)
    if len(set(mag.tolist())) < len(mag):  # ties pick by position and their sizes may differ
        return
    base = concentration(e, w, TOL)
    scaled = concentration(e * factor, w * factor, TOL * factor)
    order = list(range(len(e)))
    rnd.shuffle(order)  # type: ignore[attr-defined]
    shuffled = concentration(e[order], w[order], TOL)
    for other in (scaled, shuffled):
        assert other.verdict == base.verdict
        for name in ("gross", "hhi", "top_share", "top_size_share"):
            a, b = getattr(base, name), getattr(other, name)
            if a is None:
                assert b is None
            else:
                assert b == pytest.approx(
                    a * (factor if name == "gross" and other is scaled else 1)
                )


# ---- the hierarchy -------------------------------------------------------------------------


def panel(
    rng: np.random.Generator, n_dims: int, n_factors: int, zero_size: int = 0
) -> dict[str, Any]:
    """A random decomposition-shaped input: a full grid of segments and arbitrary effects."""
    sizes = [int(rng.integers(1, 4)) for _ in range(n_dims)]
    segments = [tuple(f"v{j}" for j in idx) for idx in itertools.product(*map(range, sizes))]
    n = len(segments)
    size = rng.uniform(1.0, 100.0, n)
    size[rng.permutation(n)[: min(zero_size, n - 1)]] = 0.0
    entry_exit = np.where(rng.random(n) < 0.3, rng.normal(0, 10, n), 0.0)
    return {
        "segments": segments,
        "factors": tuple(f"f{k}" for k in range(n_factors)),
        "effects": rng.normal(0, 50, (n, n_factors)),
        "entry_exit": entry_exit,
        "v0": rng.uniform(0, 1000, n),
        "v1": rng.uniform(0, 1000, n),
        "size": size,
        "tolerance": 1e-9,
    }


def children(nodes: tuple[Node, ...]) -> dict[str, list[Node]]:
    out: dict[str, list[Node]] = {}
    for n in nodes:
        if n.parent is not None:
            out.setdefault(n.parent, []).append(n)
    return out


def check_adds_up(nodes: tuple[Node, ...]) -> None:
    scale = max(1.0, *(abs(n.effect) + n.gross + n.size + abs(n.base) for n in nodes))
    kids = children(nodes)
    by_id = {n.id: n for n in nodes}
    for pid, group in kids.items():
        parent = by_id[pid]
        assert abs(parent.effect - sum(k.effect for k in group)) <= 1e-12 * scale
        assert abs(parent.gross - sum(k.gross for k in group)) <= 1e-12 * scale
        if parent.share is not None:
            assert abs(parent.share - sum(k.share or 0.0 for k in group)) <= 1e-12
        if parent.level != "total":  # every factor repeats the totals, so they are not summed
            for name in ("base", "comparison", "size"):
                got = sum(getattr(k, name) for k in group)
                assert abs(getattr(parent, name) - got) <= 1e-12 * scale


@pytest.mark.parametrize("n_dims", [1, 2, 3])
@pytest.mark.parametrize("seed", range(6))
def test_children_add_up_to_the_parent(n_dims: int, seed: int) -> None:
    rng = np.random.default_rng(seed * 10 + n_dims)
    data = panel(rng, n_dims, 4, zero_size=seed % 3)
    nodes = hierarchy(order=tuple(range(n_dims)), **data)
    check_adds_up(nodes)
    total = nodes[0]
    assert total.id == "total" and total.parent is None and total.level == "total"
    assert total.share == pytest.approx(1.0)
    assert total.size == pytest.approx(data["size"].sum())
    assert total.base == pytest.approx(data["v0"].sum())
    assert total.comparison == pytest.approx(data["v1"].sum())
    assert total.effect == pytest.approx(data["effects"].sum() + data["entry_exit"].sum())


@given(st.integers(0, 10_000), st.integers(1, 3), st.integers(1, 5), st.integers(0, 3))
@settings(max_examples=60, deadline=None)
def test_children_add_up_for_any_panel(seed: int, n_dims: int, n_factors: int, zeros: int) -> None:
    data = panel(np.random.default_rng(seed), n_dims, n_factors, zero_size=zeros)
    check_adds_up(hierarchy(order=tuple(range(n_dims)), **data))


def test_parents_come_before_children_and_ids_are_unique() -> None:
    data = panel(np.random.default_rng(3), 3, 3)
    nodes = hierarchy(order=(2, 0, 1), **data)
    seen: set[str] = set()
    for n in nodes:
        assert n.id not in seen
        assert n.parent is None or n.parent in seen
        seen.add(n.id)


def test_levels_ids_and_values_follow_the_order_of_dimensions() -> None:
    segments = [("a", "x"), ("a", "y"), ("b", "x"), ("b", "y"), ("c", "x")]
    n = len(segments)
    nodes = hierarchy(
        segments=segments,
        order=(1, 0),  # the second dimension first
        factors=("g", "h"),
        effects=np.arange(2.0 * n).reshape(n, 2),
        entry_exit=np.zeros(n),
        v0=np.ones(n),
        v1=np.ones(n) * 2,
        size=np.ones(n),
        tolerance=1e-12,
    )
    by_id = {x.id: x for x in nodes}
    assert [x.level for x in nodes if x.parent == "total"] == ["factor", "factor"]
    assert "fx.entry_exit" not in by_id  # nothing entered or left
    first = by_id["fx.g.0"]  # value x of the second dimension, at depth 1
    assert first.values == ("x",) and first.depth == 1 and first.parent == "fx.g"
    leaf = by_id["fx.g.0.2"]  # then value c of the first dimension
    assert leaf.values == ("x", "c") and leaf.depth == 2 and leaf.factor == "g"
    assert leaf.effect == 8.0 and leaf.size == 1.0 and leaf.base == 1.0 and leaf.comparison == 2.0
    assert "fx.g.1.2" not in by_id  # (y, c) is not a segment
    assert len([x for x in nodes if x.depth == 2 and x.factor == "g"]) == n


def test_a_segment_without_any_value_is_left_out_but_keeps_its_position() -> None:
    segments = [("a",), ("b",), ("c",)]
    nodes = hierarchy(
        segments=segments,
        order=(0,),
        factors=("f",),
        effects=np.array([[1.0], [0.0], [3.0]]),
        entry_exit=np.zeros(3),
        v0=np.array([1.0, 0.0, 1.0]),
        v1=np.array([1.0, 0.0, 1.0]),
        size=np.array([1.0, 0.0, 1.0]),  # b has no value in either period
        tolerance=1e-12,
    )
    ids = {x.id for x in nodes}
    assert ids == {"total", "fx.f", "fx.f.0", "fx.f.2"}  # c keeps its position 2


def test_entry_exit_branch_exists_only_when_a_segment_entered_or_left() -> None:
    data = panel(np.random.default_rng(1), 2, 2)
    data["entry_exit"] = np.zeros(len(data["segments"]))
    assert "fx.entry_exit" not in {x.id for x in hierarchy(order=(0, 1), **data)}
    data["entry_exit"][1] = -4.0
    nodes = hierarchy(order=(0, 1), **data)
    branch = next(x for x in nodes if x.id == "fx.entry_exit")
    assert branch.level == "entry_exit" and branch.effect == pytest.approx(-4.0)
    assert branch.factor == ENTRY_EXIT
    assert all(x.factor == ENTRY_EXIT for x in nodes if x.id.startswith("fx.entry_exit."))
    # an entrant has no size, but the tree has to hold the whole change
    data["entry_exit"] = np.zeros(len(data["segments"]))
    data["entry_exit"][1] = 9.0
    data["size"][1] = 0.0
    entered = {x.id: x for x in hierarchy(order=(0, 1), **data)}
    assert entered["fx.entry_exit"].effect == pytest.approx(9.0)
    assert entered["total"].effect == pytest.approx(data["effects"].sum() + 9.0)


def test_shares_are_gross_and_add_up_to_one() -> None:
    segments = [("a",), ("b",)]
    nodes = hierarchy(
        segments=segments,
        order=(0,),
        factors=("f", "g"),
        effects=np.array([[3.0, -1.0], [-1.0, 1.0]]),
        entry_exit=np.zeros(2),
        v0=np.ones(2),
        v1=np.ones(2),
        size=np.ones(2),
        tolerance=1e-12,
    )
    share = {x.id: x.share for x in nodes}
    assert share["total"] == pytest.approx(1.0)
    assert share["fx.f"] == pytest.approx(4 / 6) and share["fx.g"] == pytest.approx(2 / 6)
    assert share["fx.f.0"] == pytest.approx(3 / 6) and share["fx.f.1"] == pytest.approx(1 / 6)
    nodes_by = {x.id: x for x in nodes}
    assert nodes_by["fx.f"].effect == pytest.approx(2.0)  # a net effect, the share is gross


def test_nothing_moved_gives_no_share() -> None:
    nodes = hierarchy(
        segments=[("a",), ("b",)],
        order=(0,),
        factors=("f",),
        effects=np.zeros((2, 1)),
        entry_exit=np.zeros(2),
        v0=np.ones(2),
        v1=np.ones(2),
        size=np.ones(2),
        tolerance=1e-12,
    )
    assert all(x.share is None for x in nodes)


def test_a_selection_without_values_leaves_the_factors_empty() -> None:
    nodes = hierarchy(
        segments=[("a",)],
        order=(0,),
        factors=("f",),
        effects=np.zeros((1, 1)),
        entry_exit=np.zeros(1),
        v0=np.zeros(1),
        v1=np.zeros(1),
        size=np.zeros(1),
        tolerance=1e-12,
    )
    assert [x.id for x in nodes] == ["total", "fx.f"]
    assert all(x.effect == 0.0 and x.size == 0.0 and x.share is None for x in nodes)


def test_the_order_of_dimensions_changes_no_factor_node() -> None:
    data = panel(np.random.default_rng(7), 3, 3, zero_size=1)
    reference = {x.id: x for x in hierarchy(order=(0, 1, 2), **data)}
    for order in itertools.permutations(range(3)):
        nodes = {x.id: x for x in hierarchy(order=order, **data)}
        for key in [k for k in reference if k.count(".") <= 1]:
            a, b = reference[key], nodes[key]
            assert (a.effect, a.gross, a.size, a.base, a.share) == pytest.approx(
                (b.effect, b.gross, b.size, b.base, b.share)
            )
        by_segment = {}
        for x in nodes.values():
            if x.depth == 3:
                by_segment[(x.factor, tuple(x.values[order.index(d)] for d in range(3)))] = x.effect
        want = {}
        for x in reference.values():
            if x.depth == 3:
                want[(x.factor, x.values)] = x.effect
        assert by_segment == pytest.approx(want)


def test_bad_input_is_rejected() -> None:
    data = panel(np.random.default_rng(0), 2, 2)
    with pytest.raises(EngineError):
        hierarchy(order=(0, 5), **data)
    with pytest.raises(EngineError):
        hierarchy(order=(0, 0), **data)
    with pytest.raises(EngineError):
        hierarchy(order=(0, 1), **{**data, "size": data["size"][:-1]})
