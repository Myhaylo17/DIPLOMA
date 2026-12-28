"""Numbers, dates and texts the way people write them, as DuckDB expressions (ADR-0026).

An uploaded file holds ``1 234,50`` or ``31.01.2024``. The ETL reads such values, the inspection of
a file counts how many of them fit, and the quality queries value a rejected row from its raw
payload. All three use the expressions of this module, so they cannot disagree.

Every function takes an SQL expression built from validated identifiers and returns another one.
The patterns are constants of this module; no value of a file or a request is put into SQL.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

Decimal = Literal[".", ","]
DateFormat = Literal[
    "ymd", "dmy_dot", "dmy_slash", "mdy_slash", "dmy_dash", "ymd_slash", "ymd_compact"
]

DECIMALS: Final[dict[Decimal, str]] = {".": "Point, 1,234.50", ",": "Comma, 1.234,50"}
# Characters around a value that do not belong to it: space, tab, line ends, the no-break spaces.
_BLANKS: Final = "' ' || chr(9) || chr(10) || chr(13) || chr(160) || chr(8239)"
_SPACES: Final = r" \x{00A0}\x{202F}"


def _shape(point: str, comma: str) -> str:
    """Pattern of a number with the decimal separator ``point`` and the grouping ``comma``.

    A grouping separator counts only where the whole number has the shape of thousands: one to
    three digits, not starting with 0, then groups of three. ``1,5`` and ``0,125`` therefore never
    lose their separator.
    """
    whole = (
        rf"([0-9]+|[1-9][0-9]{{0,2}}({comma}[0-9]{{3}})+|[1-9][0-9]{{0,2}}([{_SPACES}][0-9]{{3}})+)"
    )
    return rf"[+-]?({whole}({point}[0-9]*)?|{point}[0-9]+)"


_SHAPES: Final[dict[Decimal, str]] = {".": _shape(r"\.", ","), ",": _shape(",", r"\.")}


@dataclass(frozen=True)
class DateFormatDef:
    """A way to write a date: ``label`` for people, the shape of the date part, ``strptime``."""

    label: str
    shape: str
    strptime: str


DATE_FORMATS: Final[dict[DateFormat, DateFormatDef]] = {
    "ymd": DateFormatDef(
        "Year-month-day, 2024-01-31", r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}", "%Y-%m-%d"
    ),
    "dmy_dot": DateFormatDef(
        "Day.month.year, 31.01.2024", r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}", "%d.%m.%Y"
    ),
    "dmy_slash": DateFormatDef(
        "Day/month/year, 31/01/2024", "[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}", "%d/%m/%Y"
    ),
    "mdy_slash": DateFormatDef(
        "Month/day/year, 01/31/2024", "[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}", "%m/%d/%Y"
    ),
    "dmy_dash": DateFormatDef(
        "Day-month-year, 31-01-2024", "[0-9]{1,2}-[0-9]{1,2}-[0-9]{4}", "%d-%m-%Y"
    ),
    "ymd_slash": DateFormatDef(
        "Year/month/day, 2024/01/31", "[0-9]{4}/[0-9]{1,2}/[0-9]{1,2}", "%Y/%m/%d"
    ),
    # Eight digits are a date only with a year of our time, or an order number would be one.
    "ymd_compact": DateFormatDef(
        "Year, month, day without separators, 20240131",
        "(19[0-9]{2}|20[0-9]{2})(0[1-9]|1[0-2])[0-3][0-9]",
        "%Y%m%d",
    ),
}
# The only thing that may follow a date: a time of day, with a zone or without.
_TIME: Final = (
    r"([T ][0-9]{1,2}:[0-9]{2}(:[0-9]{2}([.,][0-9]+)?)?"
    r"( ?[AaPp][Mm])?( ?(Z|z|[+-][0-9]{2}(:?[0-9]{2})?))?)?"
)


def tidy_sql(text: str) -> str:
    """``text`` without the blanks around it; NULL when nothing is left."""
    return f"nullif(trim({text}, {_BLANKS}), '')"


def number_sql(text: str, decimal: Decimal) -> str:
    """The number in ``text`` as plain digits with a point (``1 234,50`` -> ``1234.50``), or NULL.

    The result is still text, so the caller chooses the type without losing a digit.
    """
    value = tidy_sql(text)
    other = "," if decimal == "." else "."
    plain = f"regexp_replace({value}, '[{other}{_SPACES}]', '', 'g')"
    if decimal == ",":
        plain = f"replace({plain}, ',', '.')"
    return f"CASE WHEN regexp_full_match({value}, '{_SHAPES[decimal]}') THEN {plain} END"


def whole_sql(number: str) -> str:
    """The integer of a text from :func:`number_sql`; NULL for a fraction, which is not rounded."""
    return (
        f"CASE WHEN regexp_full_match({number}, '[+-]?[0-9]+(\\.0*)?') "
        f"THEN TRY_CAST(split_part({number}, '.', 1) AS BIGINT) END"
    )


def date_sql(text: str, date_format: DateFormat) -> str:
    """The date in ``text`` written in one format, with a time of day or without, or NULL.

    The date is taken as written: a time zone after the time does not move it.
    """
    d = DATE_FORMATS[date_format]
    value = tidy_sql(text)
    return (
        f"CASE WHEN regexp_full_match({value}, '{d.shape}{_TIME}') THEN "
        f"CAST(try_strptime(regexp_extract({value}, '^{d.shape}'), '{d.strptime}') AS DATE) END"
    )
