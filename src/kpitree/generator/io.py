"""Parquet writing, canonical content hashing and manifests.

Parquet: zstd level 3, dictionary encoding, statistics on, explicit Arrow schemas, key-value
metadata with no wall-clock values. The *content hash* is independent of row-group layout and
file bytes: every column is hashed as a byte stream (nulls zero-filled, validity hashed
separately), so equal logical content in the same row order gives equal hashes (ADR-0006).
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from kpitree.common.errors import ContractError

GENERATOR_VERSION = "1.0.0"


def _fixed_width_bytes(arr: Any) -> bytes:
    """Value bytes of a fixed-width column (nulls zero-filled so garbage never leaks in)."""
    if pa.types.is_boolean(arr.type):
        filled = arr.fill_null(False) if arr.null_count else arr
        return np.asarray(filled.to_numpy(zero_copy_only=False), dtype=np.uint8).tobytes()
    zero: Any = 0
    if pa.types.is_decimal(arr.type):
        zero = Decimal(0)
    elif pa.types.is_floating(arr.type):
        zero = 0.0
    if arr.null_count:
        arr = arr.fill_null(pa.scalar(zero, type=arr.type))
    width = arr.type.bit_width // 8
    buf = arr.buffers()[1]
    if buf is None or len(arr) == 0:
        return b""
    return bytes(memoryview(buf)[arr.offset * width : (arr.offset + len(arr)) * width])


def _string_parts(arr: Any) -> tuple[bytes, bytes]:
    """Lengths and UTF-8 payload of a string column (independent of slicing and offsets)."""
    arr = arr.cast(pa.string())
    if arr.null_count:
        arr = arr.fill_null("")
    offsets_buf, data_buf = arr.buffers()[1], arr.buffers()[2]
    if offsets_buf is None or data_buf is None or len(arr) == 0:
        return b"", b""
    offsets = np.frombuffer(offsets_buf, dtype=np.int32)[arr.offset : arr.offset + len(arr) + 1]
    lengths = np.diff(offsets).astype(np.int64)
    return lengths.tobytes(), bytes(memoryview(data_buf)[int(offsets[0]) : int(offsets[-1])])


def column_parts(arr: Any) -> tuple[bytes, ...]:
    """Byte streams of one column chunk: validity, then values (or lengths and payload).

    Each stream is hashed separately, so concatenating chunks of any size yields the same
    streams and therefore the same digest.
    """
    if pa.types.is_dictionary(arr.type):
        arr = arr.dictionary_decode()
    validity = np.asarray(arr.is_valid().to_numpy(zero_copy_only=False), dtype=np.uint8).tobytes()
    if pa.types.is_string(arr.type) or pa.types.is_large_string(arr.type):
        return (validity, *_string_parts(arr))
    return (validity, _fixed_width_bytes(arr))


class ContentHasher:
    """Streaming, row-group-independent hash of a table's logical content."""

    def __init__(self, schema: pa.Schema) -> None:
        self._schema = schema
        self._streams: dict[str, list[Any]] = {name: [] for name in schema.names}
        self.rows = 0

    def update(self, table: pa.Table) -> None:
        """Feed the next rows (in canonical order)."""
        for name in self._schema.names:
            streams = self._streams[name]
            for chunk in table.column(name).chunks:
                for i, part in enumerate(column_parts(chunk)):
                    while len(streams) <= i:
                        streams.append(hashlib.sha256())
                    streams[i].update(part)
        self.rows += table.num_rows

    def hexdigest(self) -> str:
        """Digest over schema, row count and the per-column stream digests."""
        top = hashlib.sha256()
        top.update(repr([(f.name, str(f.type)) for f in self._schema]).encode())
        top.update(str(self.rows).encode())
        for name in self._schema.names:
            for stream in self._streams[name]:
                top.update(stream.digest())
        return top.hexdigest()


def file_sha256(path: Path) -> str:
    """SHA-256 of a file's bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def content_hash_of_files(files: list[Path], schema: pa.Schema) -> tuple[str, int]:
    """Content hash and row count of Parquet files read in the given order."""
    hasher = ContentHasher(schema)
    for path in files:
        pf = pq.ParquetFile(path)
        for batch in pf.iter_batches(batch_size=65_536):
            table = pa.Table.from_batches([batch])
            hasher.update(table.select(schema.names).cast(schema))
    return hasher.hexdigest(), hasher.rows


class TableWriter:
    """Writes one logical table as one or more Parquet files, optionally partitioned.

    Args:
        root: Directory of the table (files go to ``root/<partition>/part-0000.parquet``).
        schema: Arrow schema (written with ``metadata`` as key-value metadata).
        metadata: Key-value metadata for every file.
        row_group_size: Rows per row group.
        partition_key: Name of the partition column used in directory names, or ``None``.
    """

    def __init__(
        self,
        root: Path,
        schema: pa.Schema,
        metadata: dict[str, str],
        row_group_size: int,
        partition_key: str | None = None,
    ) -> None:
        self.root = root
        self.schema = schema.with_metadata(metadata)
        self.row_group_size = row_group_size
        self.partition_key = partition_key
        self._writers: dict[str, pq.ParquetWriter] = {}
        self._paths: dict[str, Path] = {}
        self._buffers: dict[str, list[pa.Table]] = {}
        self._buffered: dict[str, int] = {}
        self.hasher = ContentHasher(schema)

    def _path(self, partition: str | None) -> Path:
        if self.partition_key is None or partition is None:
            return self.root / "part-0000.parquet" if self.root.suffix != ".parquet" else self.root
        return self.root / f"{self.partition_key}={partition}" / "part-0000.parquet"

    def write(self, table: pa.Table, partition: str | None = None) -> None:
        """Append rows to the file of ``partition``."""
        if table.num_rows == 0:
            return
        key = partition or ""
        if key not in self._writers:
            path = self._path(partition)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._paths[key] = path
            self._writers[key] = pq.ParquetWriter(
                path,
                self.schema,
                compression="zstd",
                compression_level=3,
                use_dictionary=True,
                write_statistics=True,
            )
        table = table.select(self.schema.names).cast(self.schema.remove_metadata())
        self.hasher.update(table)
        # Buffer until a full row group is available so that files carry row groups of
        # ``row_group_size`` rows regardless of how the caller chunks the data.
        self._buffers.setdefault(key, []).append(table)
        self._buffered[key] = self._buffered.get(key, 0) + table.num_rows
        if self._buffered[key] >= self.row_group_size:
            self._flush(key, final=False)

    def _flush(self, key: str, *, final: bool) -> None:
        parts = self._buffers.get(key)
        if not parts:
            return
        table = pa.concat_tables(parts)
        size = self.row_group_size
        full = table.num_rows if final else (table.num_rows // size) * size
        if full:
            self._writers[key].write_table(
                table.slice(0, full).cast(self.schema), row_group_size=size
            )
        rest = table.slice(full)
        self._buffers[key] = [rest] if rest.num_rows else []
        self._buffered[key] = rest.num_rows

    def close_partitions(self, keep: set[str] | None = None) -> None:
        """Close writers of partitions not in ``keep`` (all if ``keep`` is ``None``)."""
        for key in list(self._writers):
            if keep is None or key not in keep:
                self._flush(key, final=True)
                self._writers.pop(key).close()
                self._buffers.pop(key, None)
                self._buffered.pop(key, None)

    def close(self) -> None:
        """Close every open file."""
        self.close_partitions(None)

    @property
    def files(self) -> list[Path]:
        """Written files in canonical (sorted by path) order."""
        return sorted(self._paths.values())


def write_single(path: Path, table: pa.Table, schema: pa.Schema, metadata: dict[str, str]) -> None:
    """Write a whole small table to one Parquet file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    table = table.select(schema.names).cast(schema)
    pq.write_table(
        table.replace_schema_metadata(metadata),
        path,
        compression="zstd",
        compression_level=3,
        use_dictionary=True,
        write_statistics=True,
    )


def library_versions() -> dict[str, str]:
    """Versions of the libraries that influence generated content."""
    import duckdb
    import pydantic

    return {
        "numpy": np.__version__,
        "pyarrow": pa.__version__,
        "duckdb": duckdb.__version__,
        "pydantic": pydantic.__version__,
    }


def _file_rows(path: Path) -> int:
    return int(pq.ParquetFile(path).metadata.num_rows)


def write_manifest(
    directory: Path,
    *,
    meta: dict[str, Any],
    tables: dict[str, tuple[list[Path], str, int]],
    extras: tuple[Path, ...] = (),
) -> dict[str, Any]:
    """Write ``manifest.json`` for a directory.

    Args:
        directory: Directory holding the files (paths in the manifest are relative to it).
        meta: Run metadata (tier, seed, config hash, schema hash, ...).
        tables: ``name -> (files, content_hash, rows)``.
        extras: Non-table files (configuration, ground-truth JSON) that are covered by file
            hashes and by the overall ``content_hash``.

    Returns:
        The manifest (``generated_at`` is informational and not part of ``content_hash``).
    """
    files: list[dict[str, Any]] = []
    table_info: dict[str, Any] = {}
    for name in sorted(tables):
        paths, chash, rows = tables[name]
        table_info[name] = {"rows": rows, "content_hash": chash}
        for path in sorted(paths):
            files.append(
                {
                    "table": name,
                    "path": path.relative_to(directory).as_posix(),
                    "bytes": path.stat().st_size,
                    "rows": _file_rows(path),
                    "sha256": file_sha256(path),
                }
            )
    extra_hashes = {p.relative_to(directory).as_posix(): file_sha256(p) for p in sorted(extras)}
    for rel, digest in extra_hashes.items():
        files.append(
            {
                "table": None,
                "path": rel,
                "bytes": (directory / rel).stat().st_size,
                "rows": None,
                "sha256": digest,
            }
        )
    overall = hashlib.sha256(
        json.dumps(
            {
                "tables": {k: v["content_hash"] for k, v in table_info.items()},
                "extras": extra_hashes,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    manifest = {
        **meta,
        "library_versions": library_versions(),
        "tables": table_info,
        "files": files,
        "content_hash": overall,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (directory / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest


def require_columns(table: pa.Table, schema: pa.Schema, name: str) -> None:
    """Raise :class:`ContractError` if ``table`` lacks columns of ``schema``."""
    missing = [n for n in schema.names if n not in table.schema.names]
    if missing:
        raise ContractError("table is missing contract columns", table=name, missing=missing)
