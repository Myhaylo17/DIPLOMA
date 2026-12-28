"""How numbers and dates of an uploaded file are read (kpitree.common.values)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import duckdb
import pytest

from _support import make_settings
from kpitree.common import db
from kpitree.common.values import (
    DATE_FORMATS,
    DateFormat,
    Decimal,
    date_sql,
    number_sql,
    tidy_sql,
    whole_sql,
)


@pytest.fixture(scope="module")
def con(tmp_path_factory: pytest.TempPathFactory) -> Iterator[duckdb.DuckDBPyConnection]:
    c = db.connect(settings=make_settings(tmp_path_factory.mktemp("values")))
    yield c
    c.close()


@pytest.mark.parametrize(
    ("text", "dot", "comma"),
    [
        ("1234.5", "1234.5", None),
        ("1,234.50", "1234.50", None),
        ("1234,5", None, "1234.5"),
        ("1 234,50", None, "1234.50"),
        ("1\u00a0234,50", None, "1234.50"),
        ("1\u202f234\u202f567,50", None, "1234567.50"),
        ("1.234,50", None, "1234.50"),
        ("1,5", None, "1.5"),  # never 15
        ("0,125", None, "0.125"),  # never 125
        ("1,234", "1234", "1.234"),  # the file decides
        ("12,34,567", None, None),
        ("1 23", None, None),
        ("-7", "-7", "-7"),
        ("+.5", "+.5", None),
        (" 42 ", "42", "42"),
        ("1e5", None, None),
        ("$5", None, None),
        ("5%", None, None),
        ("-", None, None),
        ("", None, None),
        ("NaN", None, None),
        ("inf", None, None),
        ("0x10", None, None),
        ("١٢", None, None),  # digits of another script
    ],
)
def test_a_number_is_read_with_the_separator_of_the_file(
    con: duckdb.DuckDBPyConnection, text: str, dot: str | None, comma: str | None
) -> None:
    signs: tuple[Decimal, ...] = (".", ",")
    got = [db.scalar(con, f"SELECT {number_sql('$v', s)}", {"v": text}) for s in signs]
    assert got == [dot, comma]


@pytest.mark.parametrize(
    ("text", "value"),
    [("3", 3), ("3.0", 3), ("3.", 3), ("2.5", None), ("-1", -1), ("9" * 30, None), (".5", None)],
)
def test_a_whole_number_is_never_rounded(
    con: duckdb.DuckDBPyConnection, text: str, value: int | None
) -> None:
    assert db.scalar(con, f"SELECT {whole_sql('$v')}", {"v": text}) == value


@pytest.mark.parametrize(
    ("text", "formats"),
    [
        ("2024-01-31", {"ymd"}),
        ("2024-01-31T23:59:59Z", {"ymd"}),
        ("2024-01-31 23:59:59.123+02:00", {"ymd"}),
        ("31.01.2024", {"dmy_dot"}),
        ("31.01.2024 08:15", {"dmy_dot"}),
        ("31/01/2024", {"dmy_slash"}),
        ("01/31/2024", {"mdy_slash"}),
        ("31-01-2024", {"dmy_dash"}),
        ("2024/01/31", {"ymd_slash"}),
        ("20240131", {"ymd_compact"}),
        ("2024-02-30", set()),
        ("2024-01-31 garbage", set()),
        ("2024-01-31T", set()),
        ("31.01.24", set()),
        ("99999999", set()),
        ("Jan 31, 2024", set()),
    ],
)
def test_a_date_fits_its_formats_only(
    con: duckdb.DuckDBPyConnection, text: str, formats: set[DateFormat]
) -> None:
    read = {f: db.scalar(con, f"SELECT {date_sql('$v', f)}", {"v": text}) for f in DATE_FORMATS}
    assert {f for f, d in read.items() if d is not None} == formats
    assert {d for d in read.values() if d is not None} <= {date(2024, 1, 31)}


def test_only_the_blanks_around_a_text_go(con: duckdb.DuckDBPyConnection) -> None:
    sql = f"SELECT {tidy_sql('$v')}"
    assert db.scalar(con, sql, {"v": " \t\u00a0New  York\r\n"}) == "New  York"
    assert db.scalar(con, sql, {"v": " \u202f "}) is None
