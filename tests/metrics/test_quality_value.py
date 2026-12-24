"""Value carried by rejected rows (ADR-0021 Decision A) on a hand-made quarantine table."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import duckdb
import pytest
import yaml
from pydantic import ValidationError

from _support import PROFILES, REGISTRY
from kpitree.common.errors import ConfigError
from kpitree.contracts.pipeline import DQ_RULES
from kpitree.metrics.models import Catalog, Profile, QualityDef, load_registry
from kpitree.metrics.quality import RejectedValue, quarantine_value

RENTAL = QualityDef(amount_field="price_total", currency_field="currency")
HOTEL = QualityDef(
    amount_field="adr", quantity_fields=["stays_in_weekend_nights", "stays_in_week_nights"]
)


@pytest.fixture
def con() -> Iterator[duckdb.DuckDBPyConnection]:
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE quarantine_records (rule_code VARCHAR, batch_id VARCHAR, raw_payload VARCHAR)"
    )
    yield c
    c.close()


def _add(con: duckdb.DuckDBPyConnection, rule: str, payload: object, batch: str = "B1") -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    con.execute("INSERT INTO quarantine_records VALUES (?, ?, ?)", [rule, batch, text])


def _value(
    con: duckdb.DuckDBPyConnection,
    quality: QualityDef = RENTAL,
    currency: str = "UAH",
    batch: str | None = None,
) -> Any:
    return quarantine_value(con, batch, quality, currency, DQ_RULES)


def test_three_counts_add_up_to_the_rejected_rows(con: duckdb.DuckDBPyConnection) -> None:
    _add(con, "R01", {"price_total": 100.5, "currency": "UAH"})
    _add(con, "R01", {"price_total": 0, "currency": "UAH"})
    _add(con, "R01", {"price_total": 10, "currency": "USD"})
    _add(con, "R01", {"price_total": 10})
    _add(con, "R01", {"price_total": None, "currency": "UAH"})
    _add(con, "R01", {"price_total": "abc", "currency": "UAH"})
    _add(con, "R01", {"price_total": -3, "currency": "UAH"})
    _add(con, "R01", {"currency": "UAH"})
    _add(con, "R01", "not json at all")
    _add(con, "R01", '{"price_total": 5, "currency": ')
    _add(con, "R01", "[1, 2]")
    result = _value(con)
    ((code, counts),) = result.rules
    assert code == "R01"
    assert counts == RejectedValue(Decimal("100.50"), 2, 5, 4)
    assert result.total == counts
    assert (
        result.total.rows_valued + result.total.rows_other_currency + result.total.rows_no_amount
        == 11
    )


def test_a_rule_with_only_foreign_rows_has_no_value(con: duckdb.DuckDBPyConnection) -> None:
    _add(con, "R05", {"price_total": 50, "currency": "USD"})
    _add(con, "R05", {"price_total": 70, "currency": "EUR"})
    _add(con, "R02", {"price_total": 20, "currency": "UAH"})
    result = _value(con)
    by_rule = dict(result.rules)
    assert by_rule["R05"] == RejectedValue(None, 0, 2, 0)
    assert by_rule["R02"].value == Decimal("20.00")
    assert result.total.value == Decimal("20.00")


def test_total_has_no_value_when_nothing_is_valued(con: duckdb.DuckDBPyConnection) -> None:
    _add(con, "R05", {"price_total": 50, "currency": "USD"})
    assert _value(con).total == RejectedValue(None, 0, 1, 0)


def test_empty_quarantine(con: duckdb.DuckDBPyConnection) -> None:
    result = _value(con)
    assert result.rules == ()
    assert result.total == RejectedValue(None, 0, 0, 0)


def test_rules_follow_the_catalog_order_and_unknown_codes_come_last(
    con: duckdb.DuckDBPyConnection,
) -> None:
    for code in ("R07", "Z99", "R02", "R10"):
        _add(con, code, {"price_total": 1, "currency": "UAH"})
    assert [c for c, _ in _value(con).rules] == ["R02", "R07", "R10", "Z99"]


def test_batch_selection(con: duckdb.DuckDBPyConnection) -> None:
    _add(con, "R01", {"price_total": 10, "currency": "UAH"}, batch="B1")
    _add(con, "R01", {"price_total": 32.25, "currency": "UAH"}, batch="B2")
    assert _value(con, batch="B1").total.value == Decimal("10.00")
    assert _value(con, batch="B2").total.value == Decimal("32.25")
    assert _value(con, batch="B3").total == RejectedValue(None, 0, 0, 0)
    assert _value(con).total.value == Decimal("42.25")


def test_hotel_value_is_the_rate_times_the_nights_by_hand(con: duckdb.DuckDBPyConnection) -> None:
    _add(
        con, "H04", {"adr": "5400.00", "stays_in_weekend_nights": "1", "stays_in_week_nights": "2"}
    )
    _add(con, "H04", {"adr": "100.10", "stays_in_weekend_nights": 0, "stays_in_week_nights": 3})
    _add(con, "H05", {"adr": "100.00", "stays_in_weekend_nights": "0", "stays_in_week_nights": "0"})
    _add(con, "H03", {"adr": "-5.00", "stays_in_weekend_nights": "0", "stays_in_week_nights": "1"})
    _add(con, "H01", {"adr": "80", "stays_in_weekend_nights": "1", "stays_in_week_nights": None})
    _add(con, "H01", {"adr": "80", "stays_in_weekend_nights": "x", "stays_in_week_nights": "1"})
    _add(con, "H01", {"adr": "80", "stays_in_weekend_nights": "-1", "stays_in_week_nights": "1"})
    _add(con, "H01", {"adr": "80", "stays_in_week_nights": "1"})
    _add(con, "H01", {"adr": "80", "stays_in_weekend_nights": "2.5", "stays_in_week_nights": "1"})
    result = _value(con, HOTEL, "EUR")
    by_rule = dict(result.rules)
    assert by_rule["H04"] == RejectedValue(Decimal("5400.00") * 3 + Decimal("100.10") * 3, 2, 0, 0)
    assert by_rule["H05"] == RejectedValue(Decimal("0.00"), 1, 0, 0)
    assert by_rule["H03"] == RejectedValue(None, 0, 0, 1)
    # Nights summing to 0 are valued at 0; "2.5" is read as the pipeline reads it (3).
    assert by_rule["H01"] == RejectedValue(Decimal("320.00"), 2, 0, 3)
    assert result.total.value == Decimal("16820.30")
    assert (result.total.rows_valued, result.total.rows_no_amount) == (5, 4)


def test_hostile_amount_and_quantity_do_not_overflow(con: duckdb.DuckDBPyConnection) -> None:
    hostile = {
        "adr": "9999999999999999.99",
        "stays_in_weekend_nights": "2147483647",
        "stays_in_week_nights": "2147483647",
    }
    for _ in range(3):
        _add(con, "H04", hostile)
    _add(con, "H04", {**hostile, "adr": "1e30"})
    _add(con, "H04", {**hostile, "adr": "99999999999999999999999999.99"})
    _add(con, "H04", {**hostile, "stays_in_week_nights": "9999999999999999999"})
    result = _value(con, HOTEL, "EUR")
    assert result.total.rows_valued == 3
    assert result.total.rows_no_amount == 3
    assert result.total.value == Decimal("9999999999999999.99") * 4294967294 * 3


def test_text_never_carries_a_value_and_depends_only_on_the_field_count(
    con: duckdb.DuckDBPyConnection,
) -> None:
    other = QualityDef(amount_field="adr", quantity_fields=["a_b", "c_d"])
    first, second = _value(con, HOTEL, "EUR").query, _value(con, other, "USD").query
    assert first.sql == second.sql
    assert "adr" not in first.sql and "stays_in" not in first.sql and "EUR" not in first.sql
    assert first.params["amount_path"] == "$.adr"
    assert first.params["quantity_path_1"] == "$.stays_in_week_nights"
    assert _value(con).query.sql != first.sql
    assert "quantity_path" not in _value(con).query.sql


@pytest.fixture
def car_yaml() -> dict[str, Any]:
    data = yaml.safe_load((PROFILES / "car_rental.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize("name", ["car_rental", "hotel_bookings"])
def test_the_shipped_profiles_carry_the_block(name: str) -> None:
    profile = Profile.model_validate(
        yaml.safe_load((PROFILES / f"{name}.yaml").read_text(encoding="utf-8"))
    )
    assert profile.quality is not None
    expected = RENTAL if name == "car_rental" else HOTEL
    assert profile.quality.model_copy(update={"impact": None}) == expected
    assert profile.quality.impact is not None and profile.quality.impact.measure == "revenue"


@pytest.mark.parametrize(
    "impact",
    [
        {"measure": "revenue", "counted": {"field": "statsu", "values": ["completed"]}},
        {"measure": "revenue", "counted": {"field": "status", "values": []}},
        {"measure": "revenue", "moves": ["mileage"]},
        {"measure": "revenue", "moves": ["revenue"]},
        {"measure": "revenue", "unknown": 1},
    ],
)
def test_a_wrong_impact_block_is_rejected_at_load(
    car_yaml: dict[str, Any], impact: dict[str, Any]
) -> None:
    car_yaml["quality"]["impact"] = impact
    with pytest.raises(ValidationError):
        Profile.model_validate(car_yaml)


def test_the_impact_measure_must_be_money(car_yaml: dict[str, Any]) -> None:
    car_yaml["quality"]["impact"] = {"measure": "rented_days"}
    with pytest.raises(ConfigError, match="money"):
        Catalog(load_registry(REGISTRY), Profile.model_validate(car_yaml))


@pytest.mark.parametrize(
    "block",
    [
        {"amount_field": "price_totl"},
        {"amount_field": "price_total", "currency_field": "curency"},
        {"amount_field": "price_total", "quantity_fields": ["nights"]},
        {"amount_field": "price_total", "currency_field": "price_total"},
        {"amount_field": "price_total", "quantity_fields": ["booking_id", "booking_id"]},
        {"amount_field": "Price Total"},
        {"amount_field": "price_total", "unit": "x"},
    ],
)
def test_a_wrong_block_is_refused_at_load(car_yaml: dict[str, Any], block: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        Profile.model_validate({**car_yaml, "quality": block})


def test_a_flat_profile_takes_its_fields_from_the_ingest_columns() -> None:
    data = yaml.safe_load((PROFILES / "hotel_bookings.yaml").read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="not in the payload"):
        Profile.model_validate({**data, "quality": {"amount_field": "price_total"}})
    ok = Profile.model_validate({**data, "quality": {"amount_field": "lead_time"}})
    assert ok.quality is not None


def test_a_profile_without_the_block_has_none(car_yaml: dict[str, Any]) -> None:
    del car_yaml["quality"]
    assert Profile.model_validate(car_yaml).quality is None
