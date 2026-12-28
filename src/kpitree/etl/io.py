"""Parquet and Arrow helpers of the ETL: streaming query results to files, views, hashing."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from kpitree.common.errors import ContractError
from kpitree.common.hashing import ContentHasher
from kpitree.common.sql import ident
from kpitree.contracts.schemas import TableSpec

Params = Mapping[str, object] | None
# Texts read as "no value" in a source file.
NULL_TEXTS = ["", "NULL", "NA"]


def read_text(
    con: duckdb.DuckDBPyConnection, source: Path, names: Sequence[str], delimiter: str
) -> duckdb.DuckDBPyRelation:
    """A CSV file with every column as text, in file order.

    ``names`` stand for the headers, whose text never reaches SQL (:mod:`kpitree.etl.headers`).
    The dialect is stated (RFC 4180), never guessed: a guess comes from the start of the file, so
    a value quoted later would keep its quotes and become a segment of its own. Detection also
    fails on a BOM before a quoted header, and takes `#` for a comment (DuckDB 2.0).
    Not parallel: the row number must be the position in the file.
    """
    return con.read_csv(
        source.as_posix(),
        header=True,
        auto_detect=False,
        columns=dict.fromkeys(names, "VARCHAR"),
        na_values=NULL_TEXTS,
        parallel=False,
        delimiter=delimiter,
        quotechar='"',
        escapechar='"',
        skiprows=0,
    )


def reader(
    con: duckdb.DuckDBPyConnection, sql: str, params: Params = None, batch_rows: int = 65_536
) -> pa.RecordBatchReader:
    """Stream the result of ``sql`` (bound ``params``) as Arrow record batches."""
    result: pa.RecordBatchReader = con.sql(
        sql, params=dict(params) if params else None
    ).to_arrow_reader(batch_rows)
    return result


def conform(batch: pa.RecordBatch, spec: TableSpec) -> pa.RecordBatch:
    """Check that ``batch`` has the contract's columns and types, and return it in order.

    Raises:
        ContractError: on a missing column or a type mismatch (nullability is checked by
            Pandera or by the integrity checks, not here).
    """
    names = spec.schema.names
    missing = [n for n in names if n not in batch.schema.names]
    if missing:
        raise ContractError("query result lacks contract columns", table=spec.name, missing=missing)
    batch = batch.select(names)
    wrong = [
        f"{f.name}: {batch.schema.field(f.name).type} != {f.type}"
        for f in spec.schema
        if batch.schema.field(f.name).type != f.type
    ]
    if wrong:
        raise ContractError("query result has wrong types", table=spec.name, columns=wrong)
    return pa.RecordBatch.from_arrays(list(batch.columns), schema=spec.schema)


def write_stream(
    path: Path,
    spec: TableSpec,
    source: pa.RecordBatchReader,
    *,
    row_group_size: int,
    metadata: Mapping[str, str] | None = None,
    on_batch: Callable[[pa.RecordBatch], None] | None = None,
) -> int:
    """Write a stream to one Parquet file (zstd 3, dictionary, statistics), atomically.

    The file is written next to ``path`` and renamed into place, so a crash never leaves a
    half-written file under the final name. Empty streams still produce a file with the schema.

    Returns:
        Number of rows written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    schema = spec.schema.with_metadata(dict(metadata or {}))
    rows = 0
    pending: list[pa.RecordBatch] = []
    pending_rows = 0
    with pq.ParquetWriter(
        tmp,
        schema,
        compression="zstd",
        compression_level=3,
        use_dictionary=True,
        write_statistics=True,
    ) as writer:
        for raw in source:
            batch = conform(raw, spec)
            if on_batch is not None:
                on_batch(batch)
            pending.append(batch)
            pending_rows += batch.num_rows
            rows += batch.num_rows
            if pending_rows >= row_group_size:
                writer.write_table(pa.Table.from_batches(pending, spec.schema), row_group_size)
                pending, pending_rows = [], 0
        if pending:
            writer.write_table(pa.Table.from_batches(pending, spec.schema), row_group_size)
    os.replace(tmp, path)
    return rows


def view_over(
    con: duckdb.DuckDBPyConnection, name: str, files: list[Path], spec: TableSpec
) -> None:
    """Make ``name`` read Parquet ``files``; an empty list gives an empty relation with the
    contract schema. ``name`` comes from the contracts, never from input."""
    if files:
        con.unregister(name)
        rel = con.read_parquet([f.as_posix() for f in files], hive_partitioning=False)
        rel.create_view(name, replace=True)
    else:
        bind_table(con, name, spec.schema.empty_table())


def bind_table(con: duckdb.DuckDBPyConnection, name: str, table: pa.Table) -> None:
    """Make ``name`` read an in-process Arrow table (session-only, never stored in the file).

    A registered table shadows a view of the same name, so any such view is dropped first.
    """
    con.execute(f"DROP VIEW IF EXISTS {ident(name)}")
    con.unregister(name)
    con.register(name, table)


def hash_query(
    con: duckdb.DuckDBPyConnection, spec: TableSpec, sql: str, batch_rows: int = 65_536
) -> tuple[str, int]:
    """Content hash (ADR-0012) and row count of a query result in canonical order.

    ``sql`` must select the contract columns ordered by ``spec.key``; volatile columns are
    left out of the hash.
    """
    hasher = ContentHasher(spec.hashed_schema)
    for raw in reader(con, sql, batch_rows=batch_rows):
        batch = conform(raw, spec)
        hasher.update(pa.Table.from_batches([batch]).select(spec.hashed_schema.names))
    return hasher.hexdigest(), hasher.rows


def select_ordered(spec: TableSpec, relation: str) -> str:
    """``SELECT <contract columns> FROM relation ORDER BY <key>`` with quoted identifiers."""
    cols = ", ".join(ident(n) for n in spec.schema.names)
    keys = ", ".join(ident(k) for k in spec.key)
    return f"SELECT {cols} FROM {ident(relation)} ORDER BY {keys}"


def write_json(path: Path, payload: Any) -> None:
    """Write deterministic JSON (sorted keys, LF) atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    os.replace(tmp, path)
