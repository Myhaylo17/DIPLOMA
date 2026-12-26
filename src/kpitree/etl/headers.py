"""Headers of a flat source file: read, normalized and matched with the names of the profile.

A header of ``ingest.column_mapping`` gets the name stated there. Every other header is
normalized. A column the profile does not read never stops a load: without a usable name of its
own it is called ``_column_<position>``.

The names returned here are the only ones that reach SQL; the text of a header never does.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path

from kpitree.common.errors import ConfigError, ContractError
from kpitree.contracts.ingest import FlatIngest, source_name

_OTHER = re.compile(r"[^a-z0-9]+")
_HINT = "state the header of a column as `<name>: <header>` in ingest.column_mapping"


def normalize(header: str) -> str:
    """The name of a header the profile does not map; empty if it has no Latin letter or digit.

    Lower case; every run of other characters than ``a-z0-9`` becomes one ``_``, none at the ends
    (this drops a BOM and spaces); ``col_`` before a leading digit; ``_src`` after an internal name.
    """
    name = _OTHER.sub("_", header.lower()).strip("_")
    return source_name(f"col_{name}" if name[:1].isdigit() else name)


def read_headers(source: Path, delimiter: str) -> list[str]:
    """The headers in file order, without a BOM, quotes and the spaces around them.

    Raises:
        ContractError: if the first line is empty or the file is not UTF-8 text.
    """
    try:
        with source.open(encoding="utf-8-sig", newline="") as file:
            row = next(csv.reader(file, delimiter=delimiter, skipinitialspace=True), [])
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ContractError(
            "the header cannot be read as UTF-8 CSV", file=source.name, error=str(exc)
        ) from exc
    headers = [h.strip() for h in row]
    if not any(headers):
        raise ContractError("the first line of the source file has no headers", file=source.name)
    return headers


def count_rows(source: Path, delimiter: str) -> int:
    """Rows below the header; blank lines do not count.

    A second reader next to DuckDB, which ends the file without a word at a quote that nothing
    closes. This one takes the rest of the file for one row, so the two counts differ.

    Raises:
        ContractError: if the file is not UTF-8 text or a field is longer than 128 KiB.
    """
    try:
        with source.open(encoding="utf-8-sig", newline="") as file:
            rows = csv.reader(file, delimiter=delimiter, skipinitialspace=True)
            return sum(1 for row in rows if row) - 1
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ContractError(
            "the rows cannot be read as UTF-8 CSV", file=source.name, error=str(exc)
        ) from exc


def _positions(names: Iterable[str | None]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = defaultdict(list)
    for i, name in enumerate(names):
        if name:
            found[name].append(i)
    return dict(found)


def column_names(headers: Sequence[str], ingest: FlatIngest) -> list[str]:
    """One distinct name per header, in file order.

    Raises:
        ContractError: if the file lacks a column the profile reads.
        ConfigError: if two headers stand for one column the profile reads.
    """
    mapping = ingest.column_mapping
    by_header = {header: name for name, header in mapping.items()}
    # A mapped name is the stated header and no other, even one that normalizes to it.
    automatic = _positions(None if h in by_header else normalize(h) for h in headers)
    found = {name: at for name, at in automatic.items() if name not in mapping}
    found |= _positions(by_header.get(h) for h in headers)

    missing = [
        f"{name} (mapped to {mapping[name]!r})" if name in mapping else name
        for name in sorted(set(ingest.source_columns) - set(found))
    ]
    if missing:
        raise ContractError(
            "source file lacks columns",
            missing=missing,
            headers=list(headers),
            delimiter=ingest.delimiter,
            hint=_HINT,
        )
    clashes = {
        name: [headers[i] for i in found[name]]
        for name in ingest.source_columns
        if len(found[name]) > 1
    }
    if clashes:
        raise ConfigError(
            "several headers stand for one column of the profile",
            columns=clashes,
            hint=f"{_HINT}; equal headers have to be renamed in the file",
        )
    names = [f"_column_{i + 1}" for i in range(len(headers))]
    for name, at in found.items():
        if len(at) == 1:
            names[at[0]] = name
    return names
