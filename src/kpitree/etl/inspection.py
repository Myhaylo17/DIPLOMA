"""What an uploaded file holds: shape, column types, date formats, a preview (ADR-0026).

Runs in the ingest worker, never in the API process. A Parquet, JSON or gzip file is written as
CSV text first (:mod:`kpitree.etl.unpack`); everything after that is one path. The file is judged by
the same reader and the same expressions the pipeline uses later, so what is offered here can be
loaded.

A type is given to a column when at least 95 % of its values fit it: a few broken rows are the
business of the data-quality gate, not a reason to refuse a column.
"""

from __future__ import annotations

import codecs
import csv
from pathlib import Path
from typing import Final, Literal

import duckdb

from kpitree.common import db
from kpitree.common.db import fetch_one, scalar
from kpitree.common.errors import ContractError
from kpitree.common.settings import Settings
from kpitree.common.sql import ident
from kpitree.common.values import (
    DATE_FORMATS,
    DateFormat,
    Decimal,
    date_sql,
    number_sql,
    tidy_sql,
    whole_sql,
)
from kpitree.contracts.upload import (
    CANCELLED_WORDS,
    KEPT_WORDS,
    NO_WORDS,
    SOURCE_STEM,
    TEXT_COPY,
    YES_WORDS,
    safe_header,
)
from kpitree.contracts.worker import ColumnInfo, ColumnType, InspectionResult
from kpitree.etl.headers import read_headers
from kpitree.etl.io import read_text
from kpitree.etl.unpack import (
    Limits,
    UnusableFileError,
    gzip_to_csv,
    json_to_csv,
    parquet_to_csv,
)

FITS: Final = 0.95  # share of the values that must fit a type
SAMPLE_BYTES: Final = 256 * 1024  # start of the file the delimiter is found in
SAMPLE_LINES: Final = 200
SAMPLE_ROWS: Final = 10_000  # rows that rule out types before the whole column is read
PREVIEW_ROWS: Final = 5
PREVIEW_CHARS: Final = 200
Delimiter = Literal[",", ";", "\t", "|"]
DELIMITERS: Final[tuple[Delimiter, ...]] = (",", ";", "\t", "|")


def limits_of(settings: Settings) -> Limits:
    """The limits of a file from the settings."""
    return Limits(
        settings.ingest_max_rows, settings.ingest_max_columns, settings.ingest_max_unpacked_bytes
    )


def _unreadable(message: str) -> UnusableFileError:
    return UnusableFileError("unreadable_file", message)


def check_headers(headers: list[str]) -> None:
    """Refuse empty, unsafe and repeated column names.

    Raises:
        UnusableFileError: ``unsafe_column_name`` or ``duplicate_column_names``.
    """
    unsafe = [h or f"(column {i})" for i, h in enumerate(headers, start=1) if not safe_header(h)]
    if unsafe:
        raise UnusableFileError(
            "unsafe_column_name",
            "Some column names cannot be used. A name must not be empty, must have at most 120 "
            'characters on one line, and must not contain ; " ` \\ -- /* or */. Rename these '
            "columns in the file.",
            unsafe,
        )
    repeated = sorted({h for h in headers if headers.count(h) > 1})
    if repeated:
        raise UnusableFileError(
            "duplicate_column_names",
            "Several columns have the same name. Give every column a name of its own.",
            repeated,
        )


# ---- CSV -------------------------------------------------------------------------------------


def _check_text(source: Path) -> None:
    """The whole file is UTF-8 text without NUL bytes, and not only blanks."""
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    visible = False
    try:
        with source.open("rb") as file:
            while chunk := file.read(1024 * 1024):
                if b"\0" in chunk:
                    raise _unreadable(
                        "The file is not a CSV text file with the encoding UTF-8. In Excel, use "
                        '"Save as" and choose "CSV UTF-8".'
                    )
                visible = visible or bool(decoder.decode(chunk).strip())
            decoder.decode(b"", final=True)
    except UnicodeDecodeError as exc:
        raise _unreadable(
            'The file does not have the encoding UTF-8. In Excel, use "Save as" and choose '
            '"CSV UTF-8"; in a text editor, save it with the encoding UTF-8.'
        ) from exc
    if not visible:
        raise UnusableFileError("empty_file", "The file is empty.")


def detect_delimiter(source: Path) -> Delimiter:
    """The separator that splits the first lines into the same number of fields as the header.

    Quotes are respected. Of two separators that fit equally well the one with more fields wins.

    Raises:
        UnusableFileError: if no separator gives more than one column.
    """
    with source.open(encoding="utf-8-sig", newline="") as file:
        sample = file.read(SAMPLE_BYTES)
        cut = bool(file.read(1))
    best: tuple[float, int] = (0.0, 0)
    found: Delimiter | None = None
    for delimiter in DELIMITERS:
        lines = sample.splitlines(keepends=True)
        rows: list[list[str]] = []
        try:
            for row in csv.reader(lines, delimiter=delimiter, skipinitialspace=True):
                if row:
                    rows.append(row)
                if len(rows) > SAMPLE_LINES:
                    break
        except csv.Error:
            continue
        if cut and 1 < len(rows) <= SAMPLE_LINES:
            rows.pop()  # the sample may end inside the last row
        if not rows or len(rows[0]) < 2:
            continue
        width = len(rows[0])
        body = rows[1:]
        same = sum(len(r) == width for r in body) / len(body) if body else 1.0
        if (same, width) > best:
            best, found = (same, width), delimiter
    if found is None:
        raise _unreadable(
            "Only one column was found. The columns of a CSV file must be separated by a comma, "
            "a semicolon, a tab or a vertical bar."
        )
    return found


def _check_rows(source: Path, delimiter: str, width: int, limits: Limits) -> int:
    """Number of data rows; every row must have as many values as there are columns."""
    rows = 0
    line = 0
    try:
        with source.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.reader(file, delimiter=delimiter, skipinitialspace=True, strict=True)
            next(reader, None)
            for row in reader:
                if not row:
                    continue
                rows += 1
                line = reader.line_num
                if len(row) != width:
                    raise _unreadable(
                        f"The row that ends in line {line:,} has {len(row):,} values, but there "
                        f"are {width:,} columns. Put values that contain the separator in quotes."
                    )
                if rows > limits.rows:
                    limits.check_rows(rows)
    except csv.Error as exc:
        raise _unreadable(
            f"The rows after line {line + 1:,} cannot be read. Look for a quote that is not "
            "closed, or for a value that is longer than 128 KB."
        ) from exc
    if not rows:
        raise UnusableFileError("empty_file", "The file has column names but no rows.")
    return rows


# ---- columns ---------------------------------------------------------------------------------

# Conditions on `_v` (the value without blanks), `_dot` and `_comma` (the number in it, read with
# that decimal separator). Constant text; the known words are a bound parameter.
_TESTS: Final[dict[str, str]] = {
    "dot": "_dot IS NOT NULL",
    "comma": "_comma IS NOT NULL",
    "only_dot": "_dot IS NOT NULL AND _comma IS NULL",
    "only_comma": "_comma IS NOT NULL AND _dot IS NULL",
    "unclear": "_dot IS NOT NULL AND _comma IS NOT NULL AND _dot <> _comma",  # 1.250 or 1,250
    "whole_dot": f"{whole_sql('_dot')} IS NOT NULL",
    "whole_comma": f"{whole_sql('_comma')} IS NOT NULL",
    "boolean": "lower(_v) IN ('true', 'false', 'yes', 'no', 'так', 'ні')",
    "status": "list_contains($words, lower(_v))",
    **{f"date_{f}": f"{date_sql('_v', f)} IS NOT NULL" for f in DATE_FORMATS},
}
_STATUS_WORDS: Final = [*CANCELLED_WORDS, *KEPT_WORDS, *YES_WORDS, *NO_WORDS]


def _count(
    con: duckdb.DuckDBPyConnection, column: str, tests: list[str], rows: str
) -> tuple[int, int, dict[str, int]]:
    """Filled values, different values, and the filled values that pass each test.

    Every different value is tested once: a segment of a million rows is judged by a few texts.
    """
    sums = [f"coalesce(sum(_n) FILTER (WHERE {_TESTS[t]}), 0)" for t in tests]
    row = fetch_one(
        con,
        f"SELECT coalesce(sum(_n), 0), count(*){''.join(f', {x}' for x in sums)} "
        f"FROM (SELECT _v, _n, {number_sql('_v', '.')} AS _dot, {number_sql('_v', ',')} AS _comma "
        f"FROM (SELECT {tidy_sql(ident(column))} AS _v, count(*) AS _n FROM {rows} GROUP BY 1) "
        "WHERE _v IS NOT NULL)",
        {"words": _STATUS_WORDS} if "status" in tests else None,
    )
    assert row is not None
    passed = dict.fromkeys(_TESTS, 0) | dict(zip(tests, (int(n) for n in row[2:]), strict=True))
    return int(row[0]), int(row[1]), passed


class _Column:
    """Counts of one column, and the type they give once the decimal separator is known."""

    def __init__(self, con: duckdb.DuckDBPyConnection, column: str, rows: int) -> None:
        tests = list(_TESTS)
        if rows > 2 * SAMPLE_ROWS:
            # A test that most of a sample fails cannot reach the share on the whole column.
            step = rows // SAMPLE_ROWS
            filled, _, seen = _count(
                con, column, tests, f"(SELECT * FROM src_rows WHERE rowid % {step} = 0)"
            )
            if filled:
                tests = [
                    t
                    for t in tests
                    if t.startswith("only") or t == "unclear" or 2 * seen[t] >= filled
                ]
        self.filled, self.distinct, self.passed = _count(con, column, tests, "src_rows")
        self.empty = rows - self.filled

    def fits(self, test: str) -> bool:
        """At least :data:`FITS` of the filled values pass the test."""
        return self.filled > 0 and self.passed[test] >= FITS * self.filled

    @property
    def date_formats(self) -> list[DateFormat]:
        """The formats that nearly all values of the column fit; more than one is a question.

        One odd row must not answer it: ``01/13/2024`` among days up to 12 may be the mistake.
        """
        return [f for f in DATE_FORMATS if self.fits(f"date_{f}")]

    def type(self, decimals: list[Decimal]) -> ColumnType:
        """The narrowest type that fits with one of the possible decimal separators."""
        names = ["dot" if d == "." else "comma" for d in decimals]
        if self.fits("boolean"):
            return "boolean"
        if self.date_formats:
            return "date"
        if any(self.fits(f"whole_{n}") for n in names):
            return "integer"
        return "number" if any(self.fits(n) for n in names) else "text"


def _decimals(columns: list[_Column]) -> list[Decimal]:
    """The decimal separators the numbers of the file may have, the likely one first.

    ``12.5`` can be read in one way only and is a sign; ``1.250`` is one and a quarter or 1,250.
    The signs decide when they agree and are not just a few odd rows among unclear values.
    Otherwise both are possible, and the user is asked: a wrong guess is wrong by a factor of 1000.
    """
    numeric = [c for c in columns if c.fits("dot") or c.fits("comma")]
    point, comma, unclear = (
        sum(c.passed[t] for c in numeric) for t in ("only_dot", "only_comma", "unclear")
    )
    signs = point + comma
    likely: Decimal = "," if comma > point else "."
    if max(point, comma) >= FITS * signs and signs >= (1 - FITS) * unclear:
        return [likely]
    return [likely, "." if likely == "," else ","]


def _cell(value: str | None) -> str | None:
    if value is None or len(value) <= PREVIEW_CHARS:
        return value
    return value[:PREVIEW_CHARS] + "…"


# ---- the whole file --------------------------------------------------------------------------


def inspect_upload(directory: Path, extension: str, settings: Settings) -> InspectionResult:
    """Describe ``source<extension>`` in ``directory``; any other file than a CSV gets a CSV copy.

    Raises:
        UnusableFileError: if the file is not a flat table within the limits.
    """
    source = directory / f"{SOURCE_STEM}{extension}"
    text = directory / TEXT_COPY
    limits = limits_of(settings)
    delimiter: Delimiter = ","
    if source.stat().st_size == 0:
        raise UnusableFileError("empty_file", "The file is empty.")
    is_csv = extension in (".csv", ".csv.gz")
    if is_csv:
        if source != text:
            gzip_to_csv(source, text, limits)
        _check_text(text)
        delimiter = detect_delimiter(text)
    elif extension == ".parquet":
        parquet_to_csv(source, text, limits, check_headers)
    else:
        json_to_csv(source, text, limits, check_headers)

    try:
        headers = read_headers(text, delimiter)
    except ContractError as exc:
        raise _unreadable("The first line of the file has no column names.") from exc
    limits.check_columns(len(headers))
    check_headers(headers)
    rows = _check_rows(text, delimiter, len(headers), limits)

    names = [f"c{i}" for i in range(len(headers))]
    work = settings.duckdb_temp_dir / "inspect.duckdb"
    # A file, so that a large table can leave the memory. The order of its rows means nothing.
    con = db.connect(work, settings=settings, keep_order=False)
    try:
        read_text(con, text, names, delimiter).create_view("src", replace=True)
        con.execute("CREATE TABLE src_rows AS SELECT * FROM src")
        if int(scalar(con, "SELECT count(*) FROM src_rows")) != rows:
            raise _unreadable("Not all rows could be read. Look for a quote that is not closed.")
        columns = [_Column(con, n, rows) for n in names]
        preview = con.execute(f"SELECT * FROM src LIMIT {PREVIEW_ROWS}").fetchall()
    except (duckdb.InvalidInputException, duckdb.ConversionException) as exc:
        raise _unreadable("The rows of the file cannot be read as a table.") from exc
    finally:
        con.close()
    # Parquet and JSON have numbers of their own, always written with a point.
    decimals: list[Decimal] = _decimals(columns) if is_csv else ["."]
    most = settings.ingest_max_segment_values + 1
    return InspectionResult(
        rows=rows,
        delimiter=delimiter,
        decimal_separator=decimals[0],
        decimal_separators=decimals,
        columns=[
            ColumnInfo(
                name=header,
                type=c.type(decimals),
                empty=c.empty,
                distinct=min(c.distinct, most),
                date_formats=c.date_formats,
                status_words=c.fits("status"),
            )
            for header, c in zip(headers, columns, strict=True)
        ],
        preview=[[_cell(v) for v in row] for row in preview],
    )
