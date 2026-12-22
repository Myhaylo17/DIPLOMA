"""Contract tests: schemas follow the project conventions and the dictionary is in sync."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest

from kpitree.contracts.dictionary import render_dictionary
from kpitree.contracts.schemas import ALL_TABLES, TABLES_BY_NAME, schema_hash

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("spec", ALL_TABLES, ids=lambda s: s.name)
def test_no_float_money_and_no_naive_timestamps(spec) -> None:  # type: ignore[no-untyped-def]
    for field in spec.schema:
        if pa.types.is_timestamp(field.type):
            assert field.type.tz == "UTC", f"{spec.name}.{field.name} must be UTC"
        if pa.types.is_decimal(field.type):
            assert field.type.scale in (2, 4), f"{spec.name}.{field.name}"


@pytest.mark.parametrize("spec", ALL_TABLES, ids=lambda s: s.name)
def test_key_columns_exist(spec) -> None:  # type: ignore[no-untyped-def]
    assert set(spec.key) <= set(spec.schema.names)


def test_money_columns_are_decimal_12_2() -> None:
    money_names = {"price_total", "price_per_day", "dpu_per_day", "revenue", "profit"}
    for spec in ALL_TABLES:
        for field in spec.schema:
            if field.name in money_names:
                assert field.type == pa.decimal128(12, 2), f"{spec.name}.{field.name}"


def test_clean_bookings_share_the_raw_schema() -> None:
    assert TABLES_BY_NAME["bookings_clean"].schema.equals(TABLES_BY_NAME["bookings"].schema)


def test_table_names_are_unique() -> None:
    names = [t.name for t in ALL_TABLES]
    assert len(names) == len(set(names))


def test_schema_hash_is_stable() -> None:
    assert schema_hash() == schema_hash()
    assert len(schema_hash()) == 64


def test_data_dictionary_is_in_sync_with_contracts() -> None:
    path = ROOT / "docs" / "data_dictionary.md"
    assert path.read_text(encoding="utf-8") == render_dictionary(), (
        "docs/data_dictionary.md is stale: run `uv run kpitree-gen describe`"
    )
