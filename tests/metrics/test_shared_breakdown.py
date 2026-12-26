"""Measures of shared factors per value of one dimension (A-053): hand-made and gold."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import duckdb
import pytest
import yaml
from pydantic import ValidationError

from _support import PROFILES, REGISTRY
from kpitree.engine.composite import Component, combine
from kpitree.engine.factors import decompose_product
from kpitree.metrics.concentration import analyse
from kpitree.metrics.decomposition import DecompositionRequest, DecompositionResult, decompose
from kpitree.metrics.models import Catalog, Dimension, Profile, load_registry
from kpitree.metrics.shared_breakdown import breakdown_dimension, shared_breakdown
from kpitree.metrics.sql import Period

SEGMENTS = (("ECON", "BR01"), ("SUV", "BR01"), ("ECON", "BR02"), ("ECON", "BR03"), ("SUV", "BR03"))
#            BR01: 60 -> 90    BR02: 30 -> 0     BR03: 0 -> 30 (entered)
AVAILABLE = ([40, 20, 30, 0, 0], [60, 30, 0, 10, 20])
RENTED = ([20, 10, 15, 0, 0], [30, 15, 0, 5, 10])

EXACT = Decimal("1e-15")  # decimal arithmetic with 28 digits


def _made(catalog: Catalog) -> DecompositionResult:
    """A revenue decomposition of five segments with a price of 100."""

    def period(k: int) -> dict[str, list[Decimal]]:
        rented = [Decimal(v) for v in RENTED[k]]
        return {
            "available_days": [Decimal(v) for v in AVAILABLE[k]],
            "rented_days": rented,
            "revenue": [v * 100 for v in rented],
        }

    m0, m1 = period(0), period(1)
    span = Period.month(date(2025, 1, 1))
    return DecompositionResult(
        profile="car_rental",
        request=DecompositionRequest("revenue", span, span),
        grain="monthly",
        table="gold_kpi_agg",
        dimensions=tuple(catalog.profile.segment_by),
        segments=SEGMENTS,
        result=combine(
            "revenue",
            [Component("revenue", 1, decompose_product(catalog.product("revenue"), m0, m1))],
        ),
        notices=(),
        queries=(),
        measures=(m0, m1),
    )


def test_a_case_computed_by_hand(catalog: Catalog) -> None:
    available, rented = shared_breakdown(catalog, _made(catalog))
    assert (available.measure, available.factors) == (
        "available_days",
        ("capacity", "utilization"),
    )
    assert (rented.measure, rented.factors) == ("rented_days", ("utilization",))
    assert available.dimension == rented.dimension == "branch"
    # The three changes are equal in size, so the value decides the order.
    assert [
        (r.value, r.label, r.change.p0, r.change.p1, r.change.delta) for r in available.rows
    ] == [
        ("BR01", "Kyiv", 60, 90, 30),
        ("BR02", "Lviv", 30, 0, -30),
        ("BR03", "Odesa", 0, 30, 30),
    ]
    assert [r.change.delta_pct for r in available.rows] == [Decimal("0.5"), Decimal(-1), None]
    total = available.total
    assert (total.p0, total.p1, total.delta) == (90, 120, 30)
    assert total.delta_pct == Decimal(1) / Decimal(3)
    assert [(r.value, r.change.delta) for r in rented.rows] == [
        ("BR01", 15),
        ("BR02", -15),
        ("BR03", 15),
    ]
    assert (rented.total.p0, rented.total.p1) == (45, 60)


@pytest.mark.parametrize("filters", [{}, {"class": ["ECON", "SUV"]}, {"branch": ["BR01"]}])
@pytest.mark.parametrize("metric", ["revenue", "variable_costs", "fixed_costs", "profit"])
def test_rows_add_up_and_equal_the_gold_table(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, metric: str, filters: dict[str, list[str]]
) -> None:
    months = [
        r[0] for r in gold.execute("SELECT DISTINCT period FROM gold_kpi_agg ORDER BY 1").fetchall()
    ]
    request = DecompositionRequest(
        metric, Period.month(months[0]), Period.month(months[-1]), filters
    )
    found = analyse(gold, catalog, request).shared
    names = [b.measure for b in found]
    assert names == (
        ["available_days"] if metric == "fixed_costs" else ["available_days", "rented_days"]
    )
    classes, branches = filters.get("class"), filters.get("branch")
    for b in found:
        for name, month in (("p0", months[0]), ("p1", months[-1])):
            want = dict(
                gold.execute(
                    f"SELECT branch_id, sum({b.measure}) FROM gold_kpi_agg WHERE period = $m "
                    "AND ($c IS NULL OR list_contains($c, class_id)) "
                    "AND ($b IS NULL OR list_contains($b, branch_id)) GROUP BY 1",
                    {"m": month, "c": classes, "b": branches},
                ).fetchall()
            )
            got = {r.value: getattr(r.change, name) for r in b.rows}
            assert {k: float(v) for k, v in got.items() if v} == pytest.approx(
                {k: float(v) for k, v in want.items() if v}, rel=1e-12
            )
            assert abs(sum(got.values()) - getattr(b.total, name)) < EXACT
        assert abs(sum(r.change.delta for r in b.rows) - b.total.delta) < EXACT


def test_the_total_is_the_number_the_factor_is_computed_from(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    months = [
        r[0] for r in gold.execute("SELECT DISTINCT period FROM gold_kpi_agg ORDER BY 1").fetchall()
    ]
    request = DecompositionRequest("revenue", Period.month(months[0]), Period.month(months[-1]))
    res = decompose(gold, catalog, request)
    available, rented = shared_breakdown(catalog, res)
    component = res.result.components[0].decomposition
    assert component.factors[:2] == ("capacity", "utilization")
    # ln(x1 / x0) of a shared factor is the same in every segment: effect = L(v1, v0) * ln(x1 / x0)
    i = int((component.v0 * component.v1).argmax())
    v0, v1 = component.v0[i], component.v1[i]
    assert v0 != v1
    mean = (v1 - v0) / float(Decimal(v1 / v0).ln())
    ratio = float(available.total.p1 / available.total.p0)
    assert component.effects[i, 0] == pytest.approx(mean * float(Decimal(ratio).ln()))
    used = float((rented.total.p1 / available.total.p1) / (rented.total.p0 / available.total.p0))
    assert component.effects[i, 1] == pytest.approx(mean * float(Decimal(used).ln()))


# ---- the dimension is chosen by the profile ----------------------------------------------------


def _profile(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((PROFILES / f"{name}.yaml").read_text(encoding="utf-8"))
    return data


@pytest.mark.parametrize(
    ("name", "dimension"), [("car_rental", "branch"), ("hotel_bookings", "hotel")]
)
def test_the_organizational_dimension_of_the_shipped_profiles(name: str, dimension: str) -> None:
    catalog = Catalog.load(REGISTRY, PROFILES / f"{name}.yaml")
    assert breakdown_dimension(catalog) == dimension


def test_the_first_segment_dimension_without_an_organizational_one() -> None:
    data = _profile("car_rental")
    del data["dimensions"]["branch"]["kind"]
    catalog = Catalog(load_registry(REGISTRY), Profile.model_validate(data))
    assert breakdown_dimension(catalog) == catalog.profile.segment_by[0] == "class"


def test_kind_is_validated_and_optional() -> None:
    assert Dimension(column="a", label="A").kind == "category"
    with pytest.raises(ValidationError):
        Dimension.model_validate({"column": "a", "label": "A", "kind": "team"})
