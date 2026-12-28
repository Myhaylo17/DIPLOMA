"""What the inspection says about a file: types, separators, digits, suggestions."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from _support import make_settings
from kpitree.contracts.sample import sample_csv
from kpitree.contracts.upload import TARGET_BY_ID, status_words, suggest_mapping
from kpitree.contracts.worker import ColumnInfo, ColumnType, InspectionResult
from kpitree.etl.inspection import inspect_upload
from kpitree.etl.unpack import UnusableFileError


def _inspect(tmp_path: Path, extension: str, data: bytes) -> InspectionResult:
    (tmp_path / f"source{extension}").write_bytes(data)
    with TemporaryDirectory(dir=tmp_path) as work:  # as the API does: a new one every time
        return inspect_upload(tmp_path, extension, make_settings(Path(work)))


def _types(found: InspectionResult) -> dict[str, str]:
    return {c.name: c.type for c in found.columns}


def _copy(tmp_path: Path) -> list[list[str]]:
    with (tmp_path / "source.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def _csv(name: str, values: list[str], delimiter: str = ";") -> bytes:
    text = io.StringIO()
    writer = csv.writer(text, delimiter=delimiter)
    writer.writerow([name, "k"])
    writer.writerows([v, "x"] for v in values)
    return text.getvalue().encode()


@pytest.mark.parametrize(
    ("values", "kind"),
    [
        (["1", "2", "3.0"], "integer"),
        (["1.5", "2"], "number"),
        (["1,5", "2,25"], "number"),
        (["2024-01-01", "2024-01-02"], "date"),
        (["true", "False"], "boolean"),
        (["так", "ні"], "boolean"),
        (["yes", "maybe"], "text"),
        (["", "NULL", "NA"], "text"),
        (["1"] * 19 + ["?"], "integer"),  # 95 % fit: the odd one is for the gate
        (["1"] * 18 + ["?"], "text"),
        (["20240101", "20240102"], "date"),
        (["10000001", "10000002"], "integer"),
        (["007", "012"], "integer"),
    ],
)
def test_the_type_is_the_narrowest_that_nearly_all_values_fit(
    tmp_path: Path, values: list[str], kind: str
) -> None:
    assert _types(_inspect(tmp_path, ".csv", _csv("v", values)))["v"] == kind


def test_the_decimal_separator_is_one_for_the_file(tmp_path: Path) -> None:
    data = b"a;b;c\n1,234;0,5;x\n2,500;1,75;y\n"
    found = _inspect(tmp_path, ".csv", data)
    assert found.decimal_separator == ","  # `b` decides how `a` is read
    assert _types(found) == {"a": "number", "b": "number", "c": "text"}
    grouped = _inspect(tmp_path, ".csv", b'a,b\n"1,234",x\n"2,500",y\n')
    assert (grouped.decimal_separator, _types(grouped)["a"]) == (".", "integer")


@pytest.mark.parametrize(
    ("data", "delimiter"),
    [
        (b"a;b\n1,5;2,5\n1,5;2,5\n", ";"),
        (b'a,b\n"x;y;z",1\n"x;y;z",2\n', ","),
        (b"a\tb\n1,2\t3\n1\t3\n", "\t"),
        (b"a|b|c\n1,2|3|4\n", "|"),
        (b'"a, b";c\n1;2\n', ";"),
        (b'a,b\n"line\nbreak; here",1\n', ","),
    ],
)
def test_the_delimiter_is_found(tmp_path: Path, data: bytes, delimiter: str) -> None:
    assert _inspect(tmp_path, ".csv", data).delimiter == delimiter


def test_a_large_column_is_judged_as_a_whole(tmp_path: Path) -> None:
    """Rare values must be counted although a sample decides which tests are worth running."""
    values = ["1.250"] * 50_000
    for i in range(0, 50_000, 15):  # every 15th row, one after a row of the sample (every 5th)
        values[i + 1] = "12,5"
    found = _inspect(tmp_path, ".csv", _csv("d", values))
    assert found.decimal_separators == [","]


def test_one_odd_row_does_not_choose_the_date_format(tmp_path: Path) -> None:
    values = [f"{1 + i % 12:02d}/{1 + i % 12:02d}/2024" for i in range(50_000)]
    values[33_333] = "31/01/2024"
    found = _inspect(tmp_path, ".csv", _csv("d", values))
    assert found.columns[0].date_formats == ["dmy_slash", "mdy_slash"]
    clear = [f"{1 + i % 28:02d}/01/2024" for i in range(100)]
    found = _inspect(tmp_path, ".csv", _csv("d", clear))
    assert found.columns[0].date_formats == ["dmy_slash"]


@pytest.mark.parametrize(
    ("values", "separators", "kind"),
    [
        (["1.250", "12.500"], [".", ","], "integer"),  # thousands, or three decimals
        (["1,250", "999"], [".", ","], "integer"),
        (["1.250"] * 40 + ["12.5"], [".", ","], "integer"),  # one odd row is no answer
        (["1.250", "12.50"], ["."], "number"),
        (["1.250", "12,50"], [","], "number"),
        (["1.250,50", "7"], [","], "number"),
        (["12.5", "12,5"], [".", ","], "text"),  # both ways of writing in one file
        (["12.5", "12,5"] * 2 + ["5"] * 36, [".", ","], "number"),
        (["100", "200"], ["."], "integer"),  # nothing to ask about
    ],
)
def test_the_decimal_separator_is_asked_for_when_the_file_does_not_say(
    tmp_path: Path, values: list[str], separators: list[str], kind: str
) -> None:
    found = _inspect(tmp_path, ".csv", _csv("v", values))
    assert _types(found)["v"] == kind
    if kind != "text":
        assert found.decimal_separators == separators


def test_json_keeps_every_digit_and_the_order_of_the_fields(tmp_path: Path) -> None:
    data = (
        b'[{"b": 12345678901234567890.123456789, "a": 1.10, "t": "x\\ny"},'
        b' {"a": 1.5e3, "z": true, "b": null}, {"a": 123456789012345678901234567890}]'
    )
    found = _inspect(tmp_path, ".json", data)
    assert _copy(tmp_path) == [
        ["b", "a", "t", "z"],
        ["12345678901234567890.123456789", "1.10", "x\ny", ""],
        ["", "1500", "", "true"],
        ["", "123456789012345678901234567890", "", ""],
    ]
    assert found.rows == 3 and found.preview[1][3] == "true"


def test_a_json_record_may_span_any_chunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("kpitree.etl.unpack.CHUNK", 7)
    data = [{"назва": f"r{i}", "v": -1.5 * i} for i in range(50)]
    for text in (json.dumps(data, ensure_ascii=False, indent=2),
                 "\r\n".join(json.dumps(r) for r in data)):  # fmt: skip
        assert _inspect(tmp_path, ".json", text.encode()).rows == 50
        assert [r[0] for r in _copy(tmp_path)[1:]] == [f"r{i}" for i in range(50)]


def test_parquet_values_become_exact_text(tmp_path: Path) -> None:
    moment = datetime(2024, 1, 31, 22, 30, tzinfo=UTC)
    table = pa.table(
        {
            "day": [date(2024, 1, 31), None],
            "local": pa.array([moment, moment], pa.timestamp("us", tz="Europe/Kyiv")),
            "money": pa.array([Decimal("12345678901234567890.10"), None], pa.decimal128(38, 2)),
            "real": [1e-7, float("nan")],
            "flag": [True, False],
            "word": pa.array(["a", None]).dictionary_encode(),
            "big": pa.array([2**63, 1], pa.uint64()),
            "span": pa.array([1, 2], pa.int8()),
        }
    )
    out = io.BytesIO()
    pq.write_table(table, out)
    _inspect(tmp_path, ".parquet", out.getvalue())
    _, first, second = _copy(tmp_path)
    assert first[0] == "2024-01-31"
    assert first[1].startswith("2024-02-01 00:30:00")  # the day its author meant
    assert first[2:] == ["12345678901234567890.10", "0.0000001", "true", "a", str(2**63), "1"]
    assert second[0] == second[2] == second[3] == second[5] == ""


def test_half_a_character_is_refused_with_a_message(tmp_path: Path) -> None:
    for data, code in (
        (b'[{"\\ud800": 1, "b": 2}]', "unsafe_column_name"),
        (b'[{"a": "\\ud800", "b": 2}]', "unreadable_file"),
    ):
        with pytest.raises(UnusableFileError) as caught:
            _inspect(tmp_path, ".json", data)
        assert caught.value.code == code
        "".join(caught.value.columns).encode("utf-8")


def test_a_duration_has_no_text_form(tmp_path: Path) -> None:
    out = io.BytesIO()
    pq.write_table(pa.table({"a": [timedelta(1)], "b": [1]}), out)
    with pytest.raises(UnusableFileError) as caught:
        _inspect(tmp_path, ".parquet", out.getvalue())
    assert (caught.value.code, caught.value.columns) == ("unreadable_file", ["a"])


# ---- suggestions -----------------------------------------------------------------------------


def _column(name: str, kind: ColumnType, distinct: int = 5, status: bool = False) -> ColumnInfo:
    return ColumnInfo(
        name=name, type=kind, empty=0, distinct=distinct,
        date_formats=["ymd"] if kind == "date" else [], status_words=status,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("columns", "expected"),
    [
        (
            [("Дата", "date"), ("Товар", "text"), ("Кількість", "integer"), ("Сума", "number")],
            {"date": "Дата", "segment_1": "Товар", "quantity": "Кількість", "amount": "Сума"},
        ),
        (
            [("orderDate", "date"), ("sent", "date"), ("Unit Price", "number"), ("cat", "text")],
            {"date": "orderDate", "unit_price": "Unit Price", "segment_1": "cat"},
        ),
        # a total beats a price; both together are never suggested
        ([("price", "number"), ("total_amount", "number")], {"amount": "total_amount"}),
        # types that do not fit are left out
        ([("date", "text"), ("quantity", "number"), ("amount", "text")], {"segment_1": "date"}),
        ([("x", "integer"), ("y", "number")], {}),
        # a word inside another word says nothing
        ([("update", "date"), ("discount", "integer")], {"date": "update"}),
    ],
)
def test_the_suggestion_follows_the_names_and_the_types(
    columns: list[tuple[str, Any]], expected: dict[str, str]
) -> None:
    got = suggest_mapping([_column(n, t) for n, t in columns], 50)
    assert {t: c for t, c in got.items() if t != "segment_2"} == expected
    assert len(set(got.values())) == len(got)
    assert not {"amount", "unit_price"} <= set(got)
    kinds = dict(columns)
    assert all(kinds[c] in TARGET_BY_ID[t].accepts for t, c in got.items())


def test_a_status_is_suggested_only_with_known_words() -> None:
    known = suggest_mapping([_column("status", "text", status=True)], 50)
    assert known == {"status": "status"}
    assert "status" not in suggest_mapping([_column("status", "text")], 50)


def test_one_means_what_the_header_says() -> None:
    cancelled, kept = status_words("is_cancelled")
    assert "1" in cancelled and "0" in kept
    cancelled, kept = status_words("Оплачено")
    assert "1" in kept and "так" in kept and "0" in cancelled
    assert not set(cancelled) & set(kept)


def test_the_sample_is_the_same_on_every_call() -> None:
    first = sample_csv()
    sample_csv.cache_clear()
    assert sample_csv() == first
    lines = first.splitlines()
    assert lines[1].startswith("2024-01-01") and lines[-1].startswith("2025-12-31")
