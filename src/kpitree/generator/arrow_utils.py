"""Arrow helpers: exact decimal columns from integer cents, UTC timestamps, dates.

Money never passes through floats here: amounts are ``int64`` cents (or basis points) and are
packed straight into ``decimal128`` buffers.
"""

from __future__ import annotations

import numpy as np
import pyarrow as pa
from numpy.typing import NDArray

IntArray = NDArray[np.int64]


def decimal_from_int(
    values: IntArray, dtype: pa.DataType, valid: NDArray[np.bool_] | None = None
) -> pa.Array:
    """Pack scaled integers into a ``decimal128`` array (value = ``values / 10**scale``).

    Args:
        values: ``int64`` scaled integers (cents for scale 2, basis points for scale 4).
        dtype: A ``decimal128`` type; its scale defines the meaning of ``values``.
        valid: Optional validity mask (``False`` becomes null).
    """
    if not pa.types.is_decimal128(dtype):
        raise TypeError(f"decimal128 expected, got {dtype}")
    n = len(values)
    words = np.empty((n, 2), dtype="<i8")
    words[:, 0] = values
    words[:, 1] = np.where(values < 0, -1, 0)
    validity = None
    null_count = 0
    if valid is not None:
        validity = pa.py_buffer(np.packbits(valid, bitorder="little").tobytes())
        null_count = int(n - int(valid.sum()))
    return pa.Array.from_buffers(
        dtype, n, [validity, pa.py_buffer(words.tobytes())], null_count=null_count
    )


def int_from_decimal(arr: pa.Array | pa.ChunkedArray) -> IntArray:
    """Scaled integers of a ``decimal128`` array (nulls read as 0); values must fit ``int64``."""
    if isinstance(arr, pa.ChunkedArray):
        arr = arr.combine_chunks()
    n = len(arr)
    data = arr.buffers()[1]
    if data is None:
        return np.zeros(n, dtype=np.int64)
    raw = np.frombuffer(data, dtype="<i8")
    low = raw[2 * arr.offset : 2 * (arr.offset + n) : 2]
    return np.asarray(low, dtype=np.int64)


def timestamp_us(values: IntArray, valid: NDArray[np.bool_] | None = None) -> pa.Array:
    """``timestamp[us, UTC]`` array from UTC microseconds."""
    arr = pa.array(values, type=pa.int64()).cast(pa.timestamp("us", tz="UTC"))
    if valid is None:
        return arr
    return pa.array(np.where(valid, values, 0), type=pa.int64(), mask=~valid).cast(
        pa.timestamp("us", tz="UTC")
    )


def date32(days: IntArray) -> pa.Array:
    """``date32`` array from days since the Unix epoch."""
    return pa.array(days.astype(np.int32), type=pa.int32()).cast(pa.date32())


def strings_from_codes(codes: IntArray, names: tuple[str, ...]) -> pa.Array:
    """String array from integer codes (dictionary decoded, no Python loop over rows)."""
    return pa.array(list(names), type=pa.string()).take(codes.astype(np.int64))
