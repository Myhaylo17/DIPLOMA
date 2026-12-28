"""Parquet, JSON and gzip uploads as the CSV text that the flat pipeline reads (ADR-0026).

The copy holds every value as written: decimals and large integers keep their digits, dates become
ISO text. Both readers stream, so the memory needed does not grow with the file, and both refuse
what is not a flat table before it is unpacked.
"""

from __future__ import annotations

import csv
import gzip
import json
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, NoReturn

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

BATCH_ROWS: Final = 8_192
BATCH_TEXT_BYTES: Final = 64 * 1024 * 1024  # text of one batch after dictionaries are expanded
CHUNK: Final = 1024 * 1024
MAX_OBJECT: Final = 4 * CHUNK  # largest JSON object, in characters
_FLAT = "Only flat tables can be read: every value must be a text, a number, a date or a yes/no."


class UnusableFileError(Exception):
    """The file cannot be used; the message is for people and holds no path and no SQL."""

    def __init__(self, code: str, message: str, columns: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        # A name may hold half of a surrogate pair, which no message can carry.
        shown = [c[:120].encode("utf-8", "replace").decode("utf-8") for c in columns or []]
        self.columns = shown[:10]


@dataclass(frozen=True)
class Limits:
    """How much a file may hold."""

    rows: int
    columns: int
    unpacked_bytes: int

    def check_columns(self, count: int) -> None:
        """Refuse a table that is too wide."""
        if count > self.columns:
            raise UnusableFileError(
                "too_many_columns",
                f"The file has {count:,} columns; at most {self.columns:,} are accepted. "
                "Keep only the columns you need.",
            )

    def check_rows(self, count: int) -> None:
        """Refuse a table that is too long."""
        if count > self.rows:
            raise UnusableFileError(
                "too_many_rows",
                f"The file has more than {self.rows:,} rows. Split it, or add the rows up by day.",
            )

    def check_bytes(self, count: int) -> None:
        """Refuse a small file that unpacks to a huge one."""
        if count > self.unpacked_bytes:
            raise UnusableFileError(
                "file_too_large",
                f"The file unpacks to more than {self.unpacked_bytes // 2**20:,} MB of data. "
                "Keep only the columns and rows you need.",
            )


def _broken(kind: str, more: str = "") -> UnusableFileError:
    text = f"The file cannot be read as {kind}. It may be damaged or of another type."
    return UnusableFileError("unreadable_file", f"{text} {more}".strip())


# ---- gzip ------------------------------------------------------------------------------------


def gzip_to_csv(source: Path, target: Path, limits: Limits) -> None:
    """Unpack a ``.csv.gz``; the size is counted while it grows, so a bomb stops at the limit.

    Reading to the end also checks the length and the checksum that gzip stores.

    Raises:
        UnusableFileError: ``unreadable_file`` for a damaged or cut file, ``file_too_large``.
    """
    size = 0
    try:
        with gzip.open(source, "rb") as packed, target.open("wb") as out:
            while chunk := packed.read(CHUNK):
                size += len(chunk)
                limits.check_bytes(size)
                out.write(chunk)
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise _broken("a gzip file", "Pack the CSV file again.") from exc


def fixed_notation(number: str) -> str:
    """``1.5e3`` as ``1500``; a number too large or too small for that stays as it is."""
    if "e" not in number.lower():
        return number
    value = Decimal(number)
    if not value.is_finite() or abs(value.adjusted()) > 30:
        return number
    return format(value, "f")


# ---- Parquet ---------------------------------------------------------------------------------


# A cast would give these kinds a text, but one that means nothing to a person.
_NO_TEXT: Final = (
    pa.types.is_binary,
    pa.types.is_large_binary,
    pa.types.is_binary_view,
    pa.types.is_fixed_size_binary,
    pa.types.is_duration,
    pa.types.is_interval,
)


def _is_text(kind: pa.DataType) -> bool:
    return bool(
        pa.types.is_string(kind) or pa.types.is_large_string(kind) or pa.types.is_string_view(kind)
    )


def _open_parquet(source: Path) -> pq.ParquetFile:
    # Text columns are read as dictionaries: one long value repeated a million times stays small
    # until its size is known (:func:`_expanded_bytes`).
    try:
        with pq.ParquetFile(source, pre_buffer=False) as probe:
            schema = probe.schema_arrow
        texts = [f.name for f in schema if _is_text(f.type)]
        return pq.ParquetFile(
            source, pre_buffer=False, read_dictionary=texts, page_checksum_verification=True
        )
    except (pa.ArrowException, OSError, ValueError) as exc:
        raise _broken("Parquet") from exc


def _expanded_bytes(column: Any) -> int:
    """Bytes of a dictionary column after it is written out."""
    lengths = pc.binary_length(column.dictionary)
    return int(pc.sum(pc.take(lengths, column.indices)).as_py() or 0)


def _as_text(column: Any, name: str) -> Any:
    """A column as text: ISO dates, plain numbers, true and false, no value for NaN."""
    kind = column.type
    try:
        if isinstance(column, pa.ExtensionArray):
            column, kind = column.storage, column.storage.type
        if pa.types.is_dictionary(kind):
            values = _as_text(column.dictionary, name)
            return pc.take(values, column.indices)
        if pa.types.is_timestamp(kind) and kind.tz is not None:
            # The wall clock of the column's own zone, which is the day its author meant.
            moments = column.cast(pa.timestamp("us", tz=kind.tz), safe=False).to_pylist()
            texts = [None if m is None else m.replace(tzinfo=None).isoformat(" ") for m in moments]
            return pa.array(texts, pa.string())
        if pa.types.is_floating(kind):
            text = column.cast(pa.string())
            text = pc.if_else(pc.is_nan(column), pa.scalar(None, pa.string()), text)
            if pc.any(pc.match_substring(text, "e")).as_py():
                texts = [None if t is None else fixed_notation(t) for t in text.to_pylist()]
                return pa.array(texts, pa.string())
            return text
        if any(test(kind) for test in _NO_TEXT):
            raise pa.ArrowInvalid(str(kind))
        return column.cast(pa.string())
    except (pa.ArrowException, ValueError, OverflowError) as exc:
        raise UnusableFileError(
            "unreadable_file",
            f"The column '{name[:120]}' holds a kind of data that has no text form.",
            [name],
        ) from exc


def parquet_to_csv(
    source: Path, target: Path, limits: Limits, check_names: Callable[[list[str]], None]
) -> None:
    """Write a flat Parquet file as CSV.

    The footer is read first: nested columns, too many rows or columns and a file that unpacks to
    too much are refused before any data are read. What the footer says is not trusted: rows and
    bytes are counted again while the data are read. ``check_names`` gets the column names.

    Raises:
        UnusableFileError: for anything but a flat table within the limits.
    """
    with source.open("rb") as raw:
        if raw.read(4) != b"PAR1":
            raise _broken("Parquet")
    with _open_parquet(source) as file:
        meta, schema = file.metadata, file.schema_arrow
        nested = [f.name for f in schema if pa.types.is_nested(f.type)]
        if nested or meta.num_columns != len(schema):
            raise UnusableFileError(
                "nested_data", f"{_FLAT} A column holds lists or records.", nested
            )
        limits.check_columns(meta.num_columns)
        limits.check_rows(meta.num_rows)
        groups = [meta.row_group(i) for i in range(meta.num_row_groups)]
        limits.check_bytes(sum(g.total_byte_size for g in groups))
        check_names(schema.names)
        out = pa.schema([pa.field(str(i), pa.string()) for i in range(len(schema))])
        # The headers are written with the csv module, so both kinds of copy quote them alike.
        rows = written = 0
        with target.open("wb") as stream:
            stream.write(_header_line(schema.names))
            options = pacsv.WriteOptions(include_header=False, quoting_style="needed")
            try:
                with pacsv.CSVWriter(stream, out, write_options=options) as writer:
                    for batch in file.iter_batches(batch_size=BATCH_ROWS):
                        rows += batch.num_rows
                        limits.check_rows(rows)
                        size = sum(
                            _expanded_bytes(c) if pa.types.is_dictionary(c.type) else c.nbytes
                            for c in batch.columns
                        )
                        written += size
                        limits.check_bytes(written if size <= BATCH_TEXT_BYTES else 2**62)
                        columns = [
                            _as_text(c, n) for c, n in zip(batch.columns, schema.names, strict=True)
                        ]
                        writer.write_batch(pa.RecordBatch.from_arrays(columns, schema=out))
            except (pa.ArrowException, OSError) as exc:
                if isinstance(exc, pa.ArrowMemoryError):
                    raise
                raise _broken("Parquet") from exc


def _header_line(names: list[str]) -> bytes:
    """Column names as one CSV line (names are already checked: no quotes, no line breaks)."""
    return (",".join(f'"{n}"' for n in names) + "\n").encode("utf-8")


# ---- JSON ------------------------------------------------------------------------------------


def _flat_record(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """An object as a dictionary, refused when a value is an object or a list itself."""
    row = dict(pairs)
    if len(row) != len(pairs):
        names = [k for k, _ in pairs]
        raise UnusableFileError(
            "duplicate_column_names",
            "A record names the same field twice. Every field needs a name of its own.",
            sorted({n for n in names if names.count(n) > 1}),
        )
    inner = [k for k, v in pairs if isinstance(v, dict | list)]
    if inner:
        raise UnusableFileError(
            "nested_data", f"{_FLAT} These fields hold lists or records of their own.", inner
        )
    return row


def _no_constant(text: str) -> NoReturn:
    raise json.JSONDecodeError(f"{text} is not JSON", text, 0)


_DECODER: Final = json.JSONDecoder(
    object_pairs_hook=_flat_record,
    parse_float=fixed_notation,  # digits as written, not as a binary fraction
    parse_int=str,
    parse_constant=_no_constant,
)


class _Text:
    """A window on a text file that grows at the end and forgets what was read."""

    def __init__(self, path: Path) -> None:
        self._file = path.open(encoding="utf-8-sig", newline="")
        self.text = ""
        self.at = 0
        self.ended = False

    def close(self) -> None:
        self._file.close()

    def grow(self) -> None:
        more = self._file.read(CHUNK)
        self.ended = not more
        self.text, self.at = self.text[self.at :] + more, 0

    def peek(self) -> str:
        """The next character that is not white space; empty at the end of the file."""
        while True:
            while self.at < len(self.text) and self.text[self.at] in " \t\r\n":
                self.at += 1
            if self.at < len(self.text) or self.ended:
                return self.text[self.at : self.at + 1]
            self.grow()


def _json_rows(path: Path) -> Iterator[dict[str, Any]]:
    """Records of a JSON array of objects, or of objects one after another (NDJSON)."""
    source = _Text(path)
    count = 0
    try:
        first = source.peek()
        if first not in ("[", "{"):
            raise _broken("JSON", "A list of records or one record per line is expected.")
        array = first == "["
        source.at += array
        while True:
            head = source.peek()
            if head == ("]" if array else ""):
                if array:
                    source.at += 1
                    if source.peek():
                        raise _broken("JSON", "There is text after the end of the list.")
                return
            if array and count:
                if head != ",":
                    raise _broken("JSON", f"Look near record {count + 1:,}.")
                source.at += 1
                head = source.peek()
            if head == "[":
                raise UnusableFileError("nested_data", f"{_FLAT} The file is a list of lists.")
            if head != "{":
                raise _broken("JSON", f"Look near record {count + 1:,}.")
            yield _decode(source, count + 1)
            count += 1
    except UnicodeDecodeError as exc:
        raise _broken("JSON", "Save it with the encoding UTF-8.") from exc
    finally:
        source.close()


def _decode(source: _Text, number: int) -> dict[str, Any]:
    while True:
        try:
            row, end = _DECODER.raw_decode(source.text, source.at)
        except json.JSONDecodeError as exc:  # broken, or the window ends inside the record
            if source.ended or len(source.text) - source.at > MAX_OBJECT:
                raise _broken("JSON", f"Look near record {number:,}.") from exc
            source.grow()
            continue
        except RecursionError as exc:
            raise UnusableFileError("nested_data", _FLAT) from exc
        source.at = end
        return dict(row)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if "\0" in text:
        raise _broken("JSON", "A text holds a NUL character.")
    return text


def json_to_csv(
    source: Path, target: Path, limits: Limits, check_names: Callable[[list[str]], None]
) -> None:
    """Write flat JSON records as CSV; the columns are in the order they first appear.

    The file is read twice, one record at a time: once for the names, once for the values. A
    field that a record lacks is empty.

    Raises:
        UnusableFileError: for anything but flat records within the limits.
    """
    names: dict[str, None] = {}
    rows = 0
    for rows, row in enumerate(_json_rows(source), start=1):
        if not row.keys() <= names.keys():
            names |= dict.fromkeys(k for k in row if k not in names)
            limits.check_columns(len(names))
        limits.check_rows(rows)
    if not rows or not names:
        raise UnusableFileError("empty_file", "The file has no records.")
    check_names(list(names))
    try:
        with target.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            stream.write(_header_line(list(names)).decode("utf-8"))
            for number, row in enumerate(_json_rows(source), start=1):
                writer.writerow([_cell(row.get(n)) for n in names])
                if number % BATCH_ROWS == 0:
                    limits.check_bytes(stream.tell())
    except UnicodeEncodeError as exc:
        raise _broken("JSON", "A text is not valid Unicode.") from exc
