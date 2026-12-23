"""Pandera (polars) schemas derived from the Arrow contracts in :mod:`kpitree.contracts`.

The contracts declare every column once; this module only translates them, so a column cannot
drift between the Arrow schema and its Pandera check (assumption A-006). Contract violations
(wrong type, null in a non-nullable column, unknown vocabulary) mean a malformed source file and
fail the whole batch; row-level defects are the job of the DQ rules, not of these schemas.
"""

from __future__ import annotations

import pandera.polars as pa_pl
import polars as pl
import pyarrow as pa

from kpitree.common.errors import ContractError
from kpitree.contracts import schemas
from kpitree.contracts.pipeline import BRONZE_BY_SOURCE, SILVER_BOOKINGS
from kpitree.contracts.schemas import TableSpec

# Closed vocabularies per column, checked wherever the column appears.
VOCABULARIES: dict[str, tuple[str, ...]] = {
    "status": schemas.STATUSES,
    "event_type": schemas.FLEET_EVENT_TYPES,
}


def polars_dtype(arrow_type: pa.DataType) -> pl.DataType:
    """Polars dtype of an Arrow contract type.

    Raises:
        ContractError: for a type the contracts do not use.
    """
    if pa.types.is_int64(arrow_type):
        return pl.Int64()
    if pa.types.is_int32(arrow_type):
        return pl.Int32()
    if pa.types.is_string(arrow_type):
        return pl.String()
    if pa.types.is_float64(arrow_type):
        return pl.Float64()
    if pa.types.is_boolean(arrow_type):
        return pl.Boolean()
    if pa.types.is_date32(arrow_type):
        return pl.Date()
    if pa.types.is_decimal(arrow_type):
        return pl.Decimal(arrow_type.precision, arrow_type.scale)
    if pa.types.is_timestamp(arrow_type):
        return pl.Datetime(arrow_type.unit, arrow_type.tz)
    raise ContractError("no polars mapping for contract type", type=str(arrow_type))


# Keyed with the schema: two pipelines may each have a table of the same name.
_CACHE: dict[tuple[str, str, str], pa_pl.DataFrameSchema] = {}


def pandera_schema(spec: TableSpec) -> pa_pl.DataFrameSchema:
    """Pandera schema of a table contract: dtype, nullability and vocabularies (cached)."""
    key = (spec.layer, spec.name, str(spec.schema))
    if key not in _CACHE:
        _CACHE[key] = _build(spec)
    return _CACHE[key]


def _build(spec: TableSpec) -> pa_pl.DataFrameSchema:
    columns: dict[str, pa_pl.Column] = {}
    for field in spec.schema:
        checks = []
        if field.name in VOCABULARIES:
            checks.append(pa_pl.Check.isin(list(VOCABULARIES[field.name])))
        columns[field.name] = pa_pl.Column(
            polars_dtype(field.type), checks=checks, nullable=field.nullable
        )
    return pa_pl.DataFrameSchema(columns, strict=True, name=f"{spec.layer}.{spec.name}")


def validate_batch(spec: TableSpec, batch: pa.RecordBatch | pa.Table, **context: object) -> None:
    """Validate one Arrow batch against the Pandera schema of ``spec``.

    Raises:
        ContractError: with the failing columns and checks, and ``context`` (batch, file).
    """
    frame = pl.from_arrow(batch)
    if not isinstance(frame, pl.DataFrame):  # pragma: no cover - from_arrow on a table
        raise ContractError("expected a table", table=spec.name)
    try:
        pandera_schema(spec).validate(frame, lazy=True)
    except (pa_pl.errors.SchemaError, pa_pl.errors.SchemaErrors) as exc:
        raise ContractError(
            "batch violates its contract", table=spec.name, error=str(exc)[:2000], **context
        ) from exc


RAW_CONTRACTS: dict[str, TableSpec] = {t.name: t for t in schemas.RAW_TABLES}
__all__ = [
    "BRONZE_BY_SOURCE",
    "RAW_CONTRACTS",
    "SILVER_BOOKINGS",
    "pandera_schema",
    "polars_dtype",
    "validate_batch",
]
