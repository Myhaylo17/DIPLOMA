"""Render the data dictionary (docs/data_dictionary.md) from the Arrow contracts."""

from __future__ import annotations

from kpitree.contracts.schemas import ALL_TABLES, SCHEMA_VERSION, TableSpec, schema_hash

HEADER = """# Data dictionary

Generated from `kpitree.contracts` by `kpitree-gen describe`; do not edit by hand.

Conventions: ids `int64`; codes `string`; money `decimal128(12,2)`; dates `date32`;
timestamps `timestamp[us, UTC]`. Business dates use `Europe/Kyiv`.
"""


def _type_name(spec: TableSpec, column: str) -> str:
    return str(spec.schema.field(column).type)


def render_table(spec: TableSpec) -> str:
    """Render one table as a Markdown section."""
    lines = [
        f"## `{spec.name}` ({spec.layer})",
        "",
        f"Grain: {spec.grain}. Natural key: {', '.join(f'`{k}`' for k in spec.key)}.",
        "",
        "| Column | Type | Nullable | Description |",
        "|---|---|---|---|",
    ]
    for field in spec.schema:
        lines.append(
            f"| `{field.name}` | `{_type_name(spec, field.name)}` | "
            f"{'yes' if field.nullable else 'no'} | {spec.columns[field.name]} |"
        )
    return "\n".join(lines)


def render_dictionary() -> str:
    """Return the full data dictionary as Markdown (deterministic, ends with a newline)."""
    parts = [
        HEADER.rstrip(),
        f"Schema version `{SCHEMA_VERSION}`, schema hash `{schema_hash()[:16]}`.",
    ]
    parts.extend(render_table(t) for t in ALL_TABLES)
    return "\n\n".join(parts) + "\n"
