"""Canonical, layout-independent content hashing of Arrow tables and Parquet files (ADR-0012).

Every column is hashed as byte streams (validity, then fixed-width values or string lengths and
UTF-8 payload; nulls zero-filled), so equal logical content in the same row order gives equal
hashes whatever the chunking, row groups or compression. Shared by generator and ETL.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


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
