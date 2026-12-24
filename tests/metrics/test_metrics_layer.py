"""Registry and profile validation, the SQL allow-list and period routing (ADR-0007)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from _support import PROFILES, REGISTRY
from kpitree.common.errors import ConfigError, RequestError
from kpitree.metrics import sql
from kpitree.metrics.models import Catalog, load_profile, load_registry
from kpitree.metrics.sql import Period

JAN, FEB, MAR, APR = (date(2023, m, 1) for m in (1, 2, 3, 4))


def _profile_dict() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(
        (PROFILES / "car_rental.yaml").read_text(encoding="utf-8")
    )
    return data


def _write(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_the_shipped_registry_and_profile_load(catalog: Catalog) -> None:
    assert catalog.profile.data_label == "Synthetic (calibrated)"
    assert catalog.product("revenue").factor_ids == (
        "capacity",
        "utilization",
        "demand_mix",
        "price",
    )
    assert [m.metric for m, _ in catalog.components("profit")] == [
        "revenue",
        "variable_costs",
        "fixed_costs",
    ]
    assert catalog.measures_of("profit") == [
        "available_days",
        "rented_days",
        "revenue",
        "variable_costs",
        "fixed_costs",
    ]
    assert {
        "gold_kpi_agg",
        "gold_kpi_daily",
        "class_id",
        "branch_id",
        "fact_bookings",
    } <= catalog.allow_list


def test_a_second_domain_needs_only_a_profile(tmp_path: Path) -> None:
    # A hotel-like profile (KB §1.1): N x S_i x P_i over room types, no capacity, no audit.
    data = {
        "id": "hotel_like",
        "label": "Hotel Bookings (Real data)",
        "data_label": "Real data",
        "currency": {"code": "EUR", "symbol": "€"},
        "source": {
            "monthly": {"table": "hotel_kpi_agg", "time_column": "period"},
            "measures": {"rented_days": "room_nights", "revenue": "revenue"},
        },
        "dimensions": {"room_type": {"column": "room_type", "label": "Room type"}},
        "segment_by": ["room_type"],
        "default_metric": "revenue",
        "metrics": {"revenue": {"factors": ["volume", "demand_mix", "price"]}},
        "capabilities": {"scd2_audit": False, "whatif": False, "capacity_cap": False},
    }
    cat = Catalog(load_registry(REGISTRY), load_profile(_write(tmp_path, data)))
    q = sql.segment_measures_query(
        cat,
        cat.measures_of("revenue"),
        [Period.month(JAN), Period.month(FEB)],
        {},
        cat.profile.source.monthly,
    )
    assert '"hotel_kpi_agg"' in q.sql and '"room_nights"' in q.sql and '"room_type"' in q.sql
    with pytest.raises(RequestError, match="whole-month"):
        sql.grain_for(cat, [Period(JAN, date(2023, 1, 15))])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(unexpected=1), "invalid profile"),
        (
            lambda d: d["source"]["monthly"].update(table='gold"; DROP TABLE x; --'),
            "invalid profile",
        ),
        (lambda d: d["dimensions"]["class"].update(column="Class Id"), "invalid profile"),
        (
            lambda d: d["dimensions"]["branch"].update(value_labels={"BR01": "A", "BR02": "A"}),
            "invalid profile",
        ),
        (lambda d: d["dimensions"]["branch"].update(value_labels={"BR01": ""}), "invalid profile"),
        (
            lambda d: d["metrics"]["revenue"].update(factors=["capacity", "utilization", "price"]),
            "telescope",
        ),
        (lambda d: d["metrics"].update(margin={"factors": ["price"]}), "not in the registry"),
        (lambda d: d["source"]["measures"].pop("fixed_costs"), "without a column"),
        (lambda d: d.update(segment_by=["class", "colour"]), "invalid profile"),
        (
            lambda d: d["metrics"]["profit"]["terms"].append({"metric": "profit", "sign": 1}),
            "invalid profile",
        ),
        (
            lambda d: d["metrics"]["revenue"].update(factors=["capacity", "nonsense"]),
            "unknown factor",
        ),
    ],
)
def test_invalid_profiles_are_rejected_at_load(tmp_path: Path, change: Any, message: str) -> None:
    data = _profile_dict()
    change(data)
    with pytest.raises(ConfigError, match=message):
        Catalog.load(REGISTRY, _write(tmp_path, data))


def test_request_values_are_bound_never_part_of_the_text(catalog: Catalog) -> None:
    evil = "ECON') OR 1=1 --"
    periods = [Period.month(JAN), Period(date(2023, 2, 3), date(2023, 2, 17))]
    q = sql.segment_measures_query(
        catalog,
        ["revenue"],
        periods,
        {"class": [evil, "SUV"]},
        catalog.profile.source.daily,  # type: ignore[arg-type]
    )
    assert evil not in q.sql and "2023" not in q.sql and "SUV" not in q.sql
    assert q.params["f_class"] == [evil, "SUV"] and q.params["start_1"] == date(2023, 2, 3)
    rendered = q.render()
    assert rendered.startswith(q.sql) and '"2023-02-03"' in rendered and "OR 1=1" in rendered


def test_unknown_or_empty_filters_are_request_errors(catalog: Catalog) -> None:
    periods = [Period.month(JAN), Period.month(FEB)]
    table = catalog.profile.source.monthly
    with pytest.raises(RequestError, match="unknown filter"):
        sql.segment_measures_query(catalog, ["revenue"], periods, {"colour": ["red"]}, table)
    with pytest.raises(RequestError, match="one or more"):
        sql.segment_measures_query(catalog, ["revenue"], periods, {"class": []}, table)


def test_whole_months_route_to_the_monthly_table_and_ranges_to_the_daily_table(
    catalog: Catalog,
) -> None:
    assert sql.grain_for(catalog, [Period.month(JAN), Period(FEB, APR)])[1].table == "gold_kpi_agg"
    grain, table = sql.grain_for(catalog, [Period.month(JAN), Period(FEB, date(2023, 2, 15))])
    assert (grain, table.table) == ("daily", "gold_kpi_daily")


def test_coverage_is_checked_per_grain() -> None:
    sql.check_coverage("monthly", JAN, MAR, [Period(JAN, APR)])  # March is the last complete month
    with pytest.raises(RequestError, match="outside"):
        sql.check_coverage("monthly", JAN, MAR, [Period(FEB, date(2023, 5, 1))])
    sql.check_coverage("daily", JAN, date(2023, 3, 31), [Period(JAN, APR)])
    with pytest.raises(RequestError, match="outside"):
        sql.check_coverage("daily", FEB, date(2023, 3, 31), [Period(JAN, MAR)])
    with pytest.raises(RequestError, match="empty"):
        sql.check_coverage("daily", None, None, [Period(JAN, MAR)])


def test_periods_are_half_open_and_non_empty() -> None:
    assert Period.month(date(2023, 12, 1)) == Period(date(2023, 12, 1), date(2024, 1, 1))
    assert Period.month(FEB).days == 28
    with pytest.raises(RequestError):
        Period(FEB, FEB)
    with pytest.raises(RequestError):
        Period.month(date(2023, 2, 2))


def test_the_last_month_of_the_calendar_is_a_request_error() -> None:
    """Audit A7-01: its end, year 10000, is not a date."""
    assert Period.month(date(9999, 11, 1)).end == date(9999, 12, 1)
    with pytest.raises(RequestError, match="outside the calendar"):
        Period.month(date(9999, 12, 1))
