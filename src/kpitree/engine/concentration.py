"""Where a change sits: a hierarchy over a finished LMDI decomposition and a concentration verdict.

Both work on the output of ``engine.lmdi``/``engine.composite`` and add no new attribution. The
effects are an accounting split of the change, not evidence of a cause.

**Hierarchy.** Leaves are ``E[i, k]`` (factor ``k``, segment ``i``) and ``entry_exit[i]``; a node
is the sum of its leaves, so children add up to their parent exactly (up to float64 addition).
The gross movement ``G = sum_leaves |E|`` and the share of a node is ``sum_leaves(node) |E| / G``;
shares of the children add up to the parent's. Segments that entered have size 0: they are in the
tree, so that the total is the whole change, but have no area to draw.

**Concentration** of ``n`` segments with effects ``E_i`` (``|E_i| <= tolerance`` counts as 0) and
weights ``w_i``::

    gross = sum |E_i|,  s_i = |E_i| / gross,  HHI = sum s_i^2  (1/n <= HHI <= 1),
    effective = 1 / HHI,  K = min(ceil(n / 5), number of segments with E_i != 0),
    top_share = sum_{i in top K} |E_i| / gross,  top_size_share = sum_{top K} w_i / sum w_i,
    excess = top_share - top_size_share.

A factor with **one value for the whole selection** (``A``, ``U``: every term is a total) cannot be
located. Its effect in segment ``i`` is ``L(V1_i, V0_i) * ln(x1 / x0)`` with the same logarithm for
every segment, so ``s_i`` is only the size of the segment, whatever segment made the total change.
Such a factor gets the verdict ``shared_factor`` and no indices, and its branch of the hierarchy is
not split (A-053).

Verdict, first match wins: ``shared_factor`` for a factor of the paragraph above that moved in a
selection of two or more segments; ``too_few_segments`` for ``n < 3``; ``no_change`` for
``gross <= tolerance``; ``localized`` for ``top_share >= 0.50`` and ``excess >= 0.10``; else
``systemic``. The second condition keeps a proportional change in a business with one dominant
segment systemic. The limits are conventions, not a test. Reference: Herfindahl (1950) and
Hirschman (1945) for the index; the verdict rule is this project's (ADR-0022).

Units: effects, bases and sizes are in the unit of the metric; shares and indices are unitless.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np

from kpitree.common.errors import EngineError
from kpitree.engine.lmdi import Array

Verdict = Literal["localized", "systemic", "no_change", "too_few_segments", "shared_factor"]
Level = Literal["total", "factor", "entry_exit", "dimension"]

TOP_PART, TOP_SHARE_MIN, EXCESS_MIN, MIN_SEGMENTS = 5, 0.50, 0.10, 3
ENTRY_EXIT = "entry_exit"


@dataclass(frozen=True)
class Concentration:
    """Concentration of a set of segment effects.

    Attributes:
        verdict: ``localized``, ``systemic``, ``no_change``, ``too_few_segments`` or
            ``shared_factor`` (then there are no indices and no top).
        gross: ``sum |E_i|`` (effects within the tolerance count as 0), in the metric's unit.
        hhi: Herfindahl index of ``s_i``, ``None`` when nothing moved.
        hhi_floor: ``1 / n``, the index of a perfectly even change; ``None`` when nothing moved.
        effective: ``1 / hhi``, the number of equally large segments that would give the index.
        top: Positions of the ``K`` segments with the largest ``|E_i|``: at most ``ceil(n / 5)``
            and only segments that moved. Of equal effects the larger weight comes first, so the
            verdict does not depend on the order of the segments. Empty when nothing moved.
        top_share: Share of those segments in ``gross``.
        top_size_share: Share of the same segments in ``sum w_i``.
    """

    verdict: Verdict
    gross: float
    hhi: float | None
    hhi_floor: float | None
    effective: float | None
    top: tuple[int, ...]
    top_share: float | None
    top_size_share: float | None

    @property
    def excess(self) -> float | None:
        """``top_share - top_size_share`` in share points: how much more than its size the top
        part carries."""
        if self.top_share is None or self.top_size_share is None:
            return None
        return self.top_share - self.top_size_share


def concentration(
    effects: Array, weight: Array, tolerance: float, *, shared: bool = False
) -> Concentration:
    """Concentration of ``effects`` over segments of the given ``weight``.

    Args:
        effects: ``E_i`` per segment (segment change for the total, the effect for one factor).
        weight: ``w_i = sum_c (|V0_c,i| + |V1_c,i|)``, same length.
        tolerance: Effects up to this absolute size count as 0 (rounding of stored amounts).
        shared: The effects belong to a factor with one value for the whole selection.

    Raises:
        EngineError: if the arrays differ in length.
    """
    e = np.asarray(effects, dtype=np.float64)
    w = np.asarray(weight, dtype=np.float64)
    if e.ndim != 1 or e.shape != w.shape:
        raise EngineError("effects and weights must be 1-D with equal length", n=e.shape)
    n = int(e.size)
    mag = np.where(np.abs(e) <= tolerance, 0.0, np.abs(e))
    gross = float(mag.sum())
    if n == 0 or gross <= tolerance:
        verdict: Verdict = "too_few_segments" if n < MIN_SEGMENTS else "no_change"
        return Concentration(verdict, gross, None, None, None, (), None, None)
    if shared and n > 1:  # with one segment the selection is that segment
        return Concentration("shared_factor", gross, None, None, None, (), None, None)
    s = mag / gross
    hhi = float((s * s).sum())
    k = min(math.ceil(n / TOP_PART), int(np.count_nonzero(mag)))
    top = tuple(int(i) for i in np.lexsort((-w, -mag))[:k])
    top_share = float(mag[list(top)].sum() / gross)
    total_weight = float(w.sum())
    top_size = float(w[list(top)].sum() / total_weight) if total_weight > 0 else None
    found = Concentration("systemic", gross, hhi, 1 / n, 1 / hhi, top, top_share, top_size)
    if n < MIN_SEGMENTS:
        return replace(found, verdict="too_few_segments")
    if top_share >= TOP_SHARE_MIN and (found.excess or 0.0) >= EXCESS_MIN:
        return replace(found, verdict="localized")
    return found


@dataclass(frozen=True)
class Node:
    """A node of the hierarchy total -> factor -> dimensions.

    Attributes:
        id: ``total``, ``fx.<factor>`` or ``fx.entry_exit``, then ``.<j>`` per level, ``j`` the
            position of the value among the sorted values of that dimension.
        parent: Id of the parent, ``None`` for the total.
        level: ``total``, ``factor``, ``entry_exit`` (the branch) or ``dimension``.
        factor: Factor id of the branch, ``entry_exit`` for that branch, ``None`` for the total.
        depth: Number of dimensions fixed (0 above the dimensions).
        values: The values of the first ``depth`` dimensions of the order.
        base: ``sum V0`` of the segments under the node (every branch repeats the total's).
        comparison: ``sum V1`` of the same segments.
        effect: Sum of the leaf effects.
        gross: ``sum |E|`` of the leaves.
        size: Sum of the sizes of the segments under the node.
        share: ``gross / G``; ``None`` when ``G <= tolerance``.
    """

    id: str
    parent: str | None
    level: Level
    factor: str | None
    depth: int
    values: tuple[str, ...]
    base: float
    comparison: float
    effect: float
    gross: float
    size: float
    share: float | None


def hierarchy(
    *,
    segments: Sequence[Sequence[str]],
    order: Sequence[int],
    factors: Sequence[str],
    effects: Array,
    entry_exit: Array,
    v0: Array,
    v1: Array,
    size: Array,
    tolerance: float,
    whole: Collection[str] = (),
) -> tuple[Node, ...]:
    """Total -> factor (and entry/exit) -> dimensions of a decomposition, parents first.

    Args:
        segments: Segment keys, one tuple of dimension values per row.
        order: Positions in a key, in the order of the levels (a permutation of the dimensions).
        factors: Factor ids for the columns of ``effects``.
        effects: ``E[i, k]``, shape ``(segments, factors)``.
        entry_exit: Entry/exit term per segment.
        v0, v1: Segment values in the base and comparison period.
        size: ``sum_c |V0_c,i|`` per segment, 0 for a segment that entered.
        tolerance: ``G`` up to this value counts as no movement (shares are then ``None``).
        whole: Factors with one value for the whole selection; their node is not split.

    The entry/exit branch exists only when a segment has a non-zero term. A segment that is 0 in
    every array (no value in either period) is left out; positions ``j`` in the ids count it, so
    ids do not depend on what is left out.

    Raises:
        EngineError: if the shapes disagree or ``order`` is not made of distinct key positions.
    """
    fx = np.asarray(effects, dtype=np.float64)
    ee = np.asarray(entry_exit, dtype=np.float64)
    a, b = np.asarray(v0, dtype=np.float64), np.asarray(v1, dtype=np.float64)
    sz = np.asarray(size, dtype=np.float64)
    n = len(segments)
    if (
        fx.shape != (n, len(factors))
        or any(x.shape != (n,) for x in (ee, a, b, sz))
        or not order
        or len(set(order)) != len(order)
        or any(not 0 <= o < len(seg) for seg in segments for o in order)
    ):
        raise EngineError("inconsistent hierarchy input", n=n, order=tuple(order))
    present = (sz > 0) | (a != 0) | (b != 0) | (ee != 0) | (fx != 0).any(axis=1)
    rows_in = [int(i) for i in np.flatnonzero(present)]
    position = [{v: j for j, v in enumerate(sorted({seg[o] for seg in segments}))} for o in order]
    branches: list[tuple[str, Level, Array]] = [
        (f, "factor", fx[:, k]) for k, f in enumerate(factors)
    ]
    if np.any(ee != 0.0):
        branches.append((ENTRY_EXIT, "entry_exit", ee))

    def prefix(i: int, depth: int) -> tuple[str, ...]:
        return tuple(segments[i][o] for o in order[:depth])

    base, comparison, size_all = (
        float(a[rows_in].sum()),
        float(b[rows_in].sum()),
        float(sz[rows_in].sum()),
    )
    gross_all = float(sum(np.abs(leaf[rows_in]).sum() for _, _, leaf in branches))
    moved = gross_all > tolerance

    def share(gross: float) -> float | None:
        return gross / gross_all if moved else None

    nodes = [
        Node(
            "total",
            None,
            "total",
            None,
            0,
            (),
            base,
            comparison,
            float(sum(leaf[rows_in].sum() for _, _, leaf in branches)),
            gross_all,
            size_all,
            share(gross_all),
        )
    ]
    for factor, level, leaf in branches:
        branch_id = f"fx.{factor}"
        gross = float(np.abs(leaf[rows_in]).sum())
        nodes.append(
            Node(
                branch_id,
                "total",
                level,
                factor,
                0,
                (),
                base,
                comparison,
                float(leaf[rows_in].sum()),
                gross,
                size_all,
                share(gross),
            )
        )
        if factor in whole:
            continue
        groups: dict[tuple[str, ...], list[int]] = {}
        for i in rows_in:
            for depth in range(1, len(order) + 1):
                groups.setdefault(prefix(i, depth), []).append(i)
        # Sorting by value positions puts a node right before its descendants.
        for values in sorted(groups, key=lambda v: [position[d][x] for d, x in enumerate(v)]):
            rows = groups[values]
            gross = float(np.abs(leaf[rows]).sum())
            ids = [str(position[d][x]) for d, x in enumerate(values)]
            nodes.append(
                Node(
                    ".".join([branch_id, *ids]),
                    ".".join([branch_id, *ids[:-1]]),
                    "dimension",
                    factor,
                    len(values),
                    values,
                    float(a[rows].sum()),
                    float(b[rows].sum()),
                    float(leaf[rows].sum()),
                    gross,
                    float(sz[rows].sum()),
                    share(gross),
                )
            )
    return tuple(nodes)
