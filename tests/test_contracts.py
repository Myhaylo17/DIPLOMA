"""Contract tests: schemas follow the project conventions and the dictionary is in sync."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest

from kpitree.contracts import pipeline
from kpitree.contracts.dictionary import render_dictionary
from kpitree.contracts.schemas import ALL_TABLES, TABLES_BY_NAME, schema_hash

EVERY_TABLE = ALL_TABLES + pipeline.PIPELINE_TABLES

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("spec", EVERY_TABLE, ids=lambda s: f"{s.layer}.{s.name}")
def test_no_float_money_and_no_naive_timestamps(spec) -> None:  # type: ignore[no-untyped-def]
    for field in spec.schema:
        if pa.types.is_timestamp(field.type):
            assert field.type.tz == "UTC", f"{spec.name}.{field.name} must be UTC"
        if pa.types.is_decimal(field.type):
            assert field.type.scale in (2, 4), f"{spec.name}.{field.name}"


@pytest.mark.parametrize("spec", EVERY_TABLE, ids=lambda s: f"{s.layer}.{s.name}")
def test_key_columns_exist(spec) -> None:  # type: ignore[no-untyped-def]
    assert set(spec.key) <= set(spec.schema.names)


def test_money_columns_are_decimal_12_2() -> None:
    money_names = {"price_total", "price_per_day", "dpu_per_day", "revenue", "profit"}
    money_names |= {"prorated_revenue", "variable_costs", "fixed_costs", "tariff_price_per_day"}
    for spec in EVERY_TABLE:
        for field in spec.schema:
            if field.name in money_names:
                assert field.type == pa.decimal128(12, 2), f"{spec.name}.{field.name}"


def test_clean_bookings_share_the_raw_schema() -> None:
    assert TABLES_BY_NAME["bookings_clean"].schema.equals(TABLES_BY_NAME["bookings"].schema)


def test_table_names_are_unique() -> None:
    names = [t.name for t in ALL_TABLES]
    assert len(names) == len(set(names))
    qualified = [(t.layer, t.name) for t in EVERY_TABLE]
    assert len(qualified) == len(set(qualified))
    # Tables served from analytic.duckdb (gold and dq) share one namespace.
    served = [t.name for t in pipeline.GOLD_TABLES + pipeline.DQ_TABLES]
    assert len(served) == len(set(served))


def test_bronze_carries_raw_columns_and_lineage() -> None:
    for raw, bronze in pipeline.BRONZE_BY_SOURCE.items():
        names = bronze.schema.names
        assert names[: len(TABLES_BY_NAME[raw].schema)] == TABLES_BY_NAME[raw].schema.names
        assert names[-4:] == ["_batch_id", "_ingested_at", "_source_file", "_row_hash"]
        assert bronze.volatile == ("_ingested_at",)
        assert "_ingested_at" not in bronze.hashed_schema.names


def test_silver_bookings_extend_the_raw_schema_in_order() -> None:
    raw = TABLES_BY_NAME["bookings"].schema
    silver = pipeline.SILVER_BOOKINGS.schema
    assert [(f.name, f.type) for f in silver][: len(raw)] == [(f.name, f.type) for f in raw]


def test_scd2_dims_match_their_truth_tables() -> None:
    for dim, truth in (
        (pipeline.DIM_TARIFFS, "tariff_versions_true"),
        (pipeline.DIM_COST_RULES, "cost_versions_true"),
        (pipeline.DIM_FLEET, "fleet_versions_true"),
    ):
        assert dim.schema.equals(TABLES_BY_NAME[truth].schema)


def test_rule_catalog_covers_r01_to_r10_and_order_covers_errors() -> None:
    codes = [r.code for r in pipeline.DQ_RULES]
    assert codes == [f"R{i:02d}" for i in range(1, 11)]
    errors = {r.code for r in pipeline.DQ_RULES if r.severity == "error"}
    assert set(pipeline.ERROR_RULE_ORDER) == errors
    assert len(pipeline.ERROR_RULE_ORDER) == len(errors)
    assert pipeline.DQ_RULES_BY_CODE["R08"].severity == "warning"
    assert pipeline.DQ_RULES_BY_CODE["R09"].severity == "alert"


def test_schema_hash_is_stable() -> None:
    assert schema_hash() == schema_hash()
    assert len(schema_hash()) == 64


def test_data_dictionary_is_in_sync_with_contracts() -> None:
    path = ROOT / "docs" / "data_dictionary.md"
    assert path.read_text(encoding="utf-8") == render_dictionary(), (
        "docs/data_dictionary.md is stale: run `uv run kpitree-gen describe`"
    )
