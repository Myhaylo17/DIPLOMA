"""What an uploaded file may look like and how its columns map to the metric model (ADR-0026).

Shared by the worker that reads the file and the API that asks the user: file types, rules for
column names, the targets of the mapping, the known status words and the suggested mapping.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from kpitree.contracts.worker import ColumnInfo, ColumnType

FileFormat = Literal["csv", "csv_gz", "parquet", "json", "ndjson"]
EXTENSIONS: Final[dict[str, FileFormat]] = {
    ".csv": "csv",
    ".csv.gz": "csv_gz",
    ".parquet": "parquet",
    ".json": "json",
    ".jsonl": "ndjson",
    ".ndjson": "ndjson",
}
SOURCE_STEM: Final = "source"  # the file as uploaded: source.<ext>
TEXT_COPY: Final = "source.csv"  # what the pipeline reads; the file itself when it is a CSV
FORMAT_LABELS: Final[dict[FileFormat, str]] = {
    "csv": "CSV",
    "csv_gz": "CSV, compressed with gzip",
    "parquet": "Parquet",
    "json": "JSON, a flat list of records",
    "ndjson": "JSON lines, one record per line",
}
# From this many rows on a compact format is worth its trouble: the upload is several times smaller.
COMPACT_FROM_ROWS: Final = 2_000_000
COMPACT_EXTENSIONS: Final = (".parquet", ".csv.gz")


def split_name(name: str) -> tuple[str, str]:
    """``("sales", ".csv.gz")``: the name and the accepted extension in lower case.

    The extension of any other file is its last suffix, which no caller accepts.
    """
    for extension in sorted(EXTENSIONS, key=len, reverse=True):
        if name.lower().endswith(extension):
            return name[: -len(extension)], extension
    stem, dot, last = name.rpartition(".")
    return (stem, f".{last.lower()}") if dot else (name, "")


# ---- names of columns ------------------------------------------------------------------------

MAX_HEADER: Final = 120
# Characters no column name needs and an SQL or shell injection does. This is a second line of
# defence: no header ever reaches SQL (kpitree.etl.headers).
_UNSAFE: Final = (";", '"', "`", "\\", "--", "/*", "*/")
# Cf: direction marks and characters without a width, which make two names look the same.
_NOT_PRINTABLE: Final = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


def printable(text: str) -> bool:
    """One line of visible text: no control or invisible characters and no line separators."""
    return not any(unicodedata.category(c) in _NOT_PRINTABLE for c in text)


def safe_header(header: str) -> bool:
    """Whether a column name is accepted (not empty, short, printable, no SQL punctuation)."""
    return (
        0 < len(header) <= MAX_HEADER
        and printable(header)
        and not any(part in header for part in _UNSAFE)
    )


# ---- status words ----------------------------------------------------------------------------

# In lower case; a value is compared in lower case and without the blanks around it.
CANCELLED_WORDS: Final[tuple[str, ...]] = (
    "cancelled", "canceled", "cancel", "cancellation", "void", "voided", "refunded", "returned",
    "rejected", "declined", "failed",
    "скасовано", "скасований", "скасована", "скасоване", "скасування",
    "відмінено", "відмінений", "відмінена", "відмінене", "анульовано", "анульований",
    "анульована", "повернено", "повернуто", "повернення", "відхилено", "відхилений",
    "відхилена", "відмова",
)  # fmt: skip
KEPT_WORDS: Final[tuple[str, ...]] = (
    "completed", "complete", "confirmed", "paid", "ok", "active", "done", "kept", "delivered",
    "shipped", "fulfilled", "success", "successful", "sold", "approved", "accepted", "closed",
    "finished", "valid",
    "виконано", "виконаний", "виконана", "виконане", "завершено", "завершений", "завершена",
    "завершене", "підтверджено", "підтверджений", "підтверджена", "оплачено", "оплачений",
    "оплачена", "оплачене", "доставлено", "доставлений", "доставлена", "відправлено", "продано",
    "активний", "активна", "активне", "активно", "дійсний", "дійсна", "прийнято", "закрито",
)  # fmt: skip
# What these mean depends on the name of the column: `is_cancelled = 1`, but `paid = 1`.
YES_WORDS: Final[tuple[str, ...]] = ("1", "true", "yes", "y", "t", "так")
NO_WORDS: Final[tuple[str, ...]] = ("0", "false", "no", "n", "f", "ні")
_NEGATIVE_NAME: Final = re.compile(
    r"cancel|void|refund|return|reject|declin|fail|скас|відмін|анул|поверн|відхил|відмов"
)


def yes_means_cancelled(header: str) -> bool:
    """Whether 1, true or yes in the column ``header`` marks a cancelled row."""
    return _NEGATIVE_NAME.search(header.lower()) is not None


def status_words(header: str) -> tuple[list[str], list[str]]:
    """The words for cancelled and for kept in the column ``header``; any other is unknown."""
    yes, no = list(YES_WORDS), list(NO_WORDS)
    if yes_means_cancelled(header):
        return [*CANCELLED_WORDS, *yes], [*KEPT_WORDS, *no]
    return [*CANCELLED_WORDS, *no], [*KEPT_WORDS, *yes]


# ---- targets ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """A field of the metric model that a column can be mapped to.

    Of the targets that share a ``one_of`` group exactly one needs a column. ``words`` are parts
    of a column name that suggest the target, the most telling first.
    """

    id: str
    label: str
    description: str
    required: bool
    one_of: str | None
    accepts: tuple[ColumnType, ...]
    words: tuple[str, ...]


_SEGMENT: Final[tuple[ColumnType, ...]] = ("text", "integer", "boolean")
_MONEY: Final[tuple[ColumnType, ...]] = ("number", "integer")
_GROUPS: Final[tuple[str, ...]] = (
    "product", "category", "segment", "item", "service", "brand", "type", "class", "group",
    "region", "city", "country", "store", "shop", "branch", "department", "channel", "market",
    "customer", "manager", "name",
    "товар", "продукт", "категор", "сегмент", "послуг", "бренд", "тип", "клас", "груп", "регіон",
    "область", "місто", "країна", "магазин", "філія", "відділ", "канал", "ринок", "клієнт",
    "менеджер", "назва",
)  # fmt: skip
TARGETS: Final[tuple[Target, ...]] = (
    Target(
        "date",
        "Date",
        "The day the row belongs to. Its quantity and its value are booked on this day.",
        True,
        None,
        ("date",),
        (
            "date", "day", "period", "month", "time", "created",
            "дата", "день", "період", "місяць", "час",
        ),
    ),
    Target(
        "segment_1",
        "Segment",
        "What the total is split by, such as a product or a region.",
        True,
        None,
        _SEGMENT,
        _GROUPS,
    ),
    Target(
        "segment_2",
        "Second segment",
        "A second way to split the total. Leave it empty if there is none.",
        False,
        None,
        _SEGMENT,
        _GROUPS,
    ),
    Target(
        "quantity",
        "Quantity",
        "Whole units in the row. Without this column every row is one unit.",
        False,
        None,
        ("integer",),
        (
            "quantity", "qty", "units", "pieces", "pcs", "volume", "count", "sold",
            "кількість", "к-сть", "одиниц", "штук", "шт", "обсяг",
        ),
    ),
    Target(
        "amount",
        "Total amount",
        "Money for the whole row. Map either this or the price per unit.",
        False,
        "value",
        _MONEY,
        (
            "amount", "revenue", "total", "sales", "turnover", "sum", "income", "value",
            "сума", "виручка", "дохід", "оборот", "разом", "всього", "вартість",
        ),
    ),
    Target(
        "unit_price",
        "Price per unit",
        "Money for one unit; it is multiplied by the quantity. Map either this or the total "
        "amount.",
        False,
        "value",
        _MONEY,
        ("unit price", "price", "rate", "tariff", "ціна", "тариф"),
    ),
    Target(
        "status",
        "Status",
        "Tells cancelled rows from kept ones, in words such as cancelled and completed. For 1/0 "
        "or yes/no the column name decides: 1 in 'is cancelled' is a cancelled row, 1 in 'paid' "
        "is a kept one.",
        False,
        None,
        ("text", "boolean", "integer"),
        (
            "status", "state", "cancel", "refund", "returned", "paid", "completed",
            "статус", "стан", "скасован", "відмін", "повернен", "оплачен",
        ),
    ),
)  # fmt: skip
TARGET_BY_ID: Final[Mapping[str, Target]] = {t.id: t for t in TARGETS}

_WORD_BREAK: Final = re.compile(r"[\W_]+")
_CAMEL: Final = re.compile(r"(?<=[a-zа-яіїєґ0-9])(?=[A-ZА-ЯІЇЄҐ])")  # noqa: RUF001


def _spaced(header: str) -> str:
    """``orderDate`` and ``ORDER_DATE`` as `` order date ``: words with a space on both sides."""
    return f" {_WORD_BREAK.sub(' ', _CAMEL.sub(' ', header)).lower().strip()} "


def _match(target: Target, header: str) -> int | None:
    """How well a header fits a target, lower is better; ``None`` when no word of it does."""
    text = _spaced(header)
    ranks = []
    for i, word in enumerate(target.words):
        start = _spaced(word).rstrip()
        if f"{start} " in text:
            ranks.append(i)  # a word of its own
        elif start in text:
            ranks.append(100 + i)  # the beginning of a word: "months", "категорія"
    return min(ranks, default=None)


def suggest_mapping(columns: Sequence[ColumnInfo], max_segment_values: int) -> dict[str, str]:
    """``target -> column`` for the headers that name a target and whose type fits it.

    Each column is used once and ``amount`` and ``unit_price`` never both. A column that no word
    points to is suggested only where nothing else could be meant: the one date of the file, and
    a text column with few values as a segment. The user confirms every choice.
    """
    left = {c.name: c for c in columns}
    chosen: dict[str, str] = {}

    def fits(target: Target, c: ColumnInfo) -> bool:
        if c.type not in target.accepts or c.distinct == 0:
            return False
        if target.id.startswith("segment"):
            return c.distinct <= max_segment_values
        return target.id != "status" or c.status_words

    def take(target_id: str, candidates: Iterable[tuple[int, str]]) -> None:
        best = min(candidates, default=None, key=lambda x: x[0])
        if best is not None:
            chosen[target_id] = best[1]
            del left[best[1]]

    def named(target_id: str) -> list[tuple[int, str]]:
        target = TARGET_BY_ID[target_id]
        ranked = ((_match(target, n), n) for n, c in left.items() if fits(target, c))
        return [(rank, n) for rank, n in ranked if rank is not None]

    dates = [c.name for c in columns if c.type == "date"]
    take("date", named("date") or [(0, d) for d in dates if len(dates) == 1])
    take("status", named("status"))
    take("quantity", named("quantity"))
    # A stated total needs no multiplication, so it goes before a price per unit.
    amounts = named("amount")
    take("amount" if amounts else "unit_price", amounts or named("unit_price"))
    for target_id in ("segment_1", "segment_2"):
        target = TARGET_BY_ID[target_id]
        texts = [
            (0, n)
            for n, c in left.items()
            if c.type == "text" and c.distinct > 1 and fits(target, c)
        ]
        take(target_id, named(target_id) or texts)
    return {t.id: chosen[t.id] for t in TARGETS if t.id in chosen}


# ---- currencies ------------------------------------------------------------------------------

CURRENCIES: Final[dict[str, tuple[str, str]]] = {  # code -> name, symbol
    "UAH": ("Ukrainian hryvnia", "₴"),
    "USD": ("US dollar", "$"),
    "EUR": ("Euro", "€"),
    "GBP": ("Pound sterling", "£"),
    "PLN": ("Polish zloty", "zł"),
    "CZK": ("Czech koruna", "Kč"),
    "CHF": ("Swiss franc", "CHF"),
    "RON": ("Romanian leu", "lei"),
    "MDL": ("Moldovan leu", "MDL"),
    "SEK": ("Swedish krona", "SEK"),
    "NOK": ("Norwegian krone", "NOK"),
    "DKK": ("Danish krone", "DKK"),
    "TRY": ("Turkish lira", "₺"),
    "GEL": ("Georgian lari", "₾"),
    "KZT": ("Kazakhstani tenge", "₸"),
    "CAD": ("Canadian dollar", "C$"),
    "AUD": ("Australian dollar", "A$"),
    "JPY": ("Japanese yen", "¥"),
    "CNY": ("Chinese yuan", "CN¥"),
    "INR": ("Indian rupee", "₹"),
}
