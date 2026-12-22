"""PIT audit service: value ``quantity x rate`` at the PIT version and at the current version.

The naive method joins every fact to the latest version (what a report built on the current
tariff table would do); KB §4.4 experiment E2 measures how far that distorts the past.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import duckdb

from kpitree.engine.audit import AuditComparison, compare
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period, Query, audit_query


@dataclass(frozen=True)
class AuditResult:
    """PIT versus naive per month and key.

    Attributes:
        audit: Audit id from the profile.
        keys: Key dimension ids (order of each cell key after the month).
        cells: ``(month, key values...)`` per row.
        quantity: Quantity per cell (e.g. billing days).
        unmatched_quantity: Quantity whose key has no current version (no naive value).
        comparison: PIT and naive values per cell (naive 0 where unmatched).
        query: The executed query.
    """

    audit: str
    keys: tuple[str, ...]
    cells: tuple[tuple[date, ...] | tuple[object, ...], ...]
    quantity: tuple[Decimal, ...]
    unmatched_quantity: tuple[Decimal, ...]
    comparison: AuditComparison
    query: Query = field(repr=False)

    def by(self, key: str) -> dict[str, tuple[float, float]]:
        """``{key value: (pit, naive)}`` summed over months and the other keys."""
        k = self.keys.index(key) + 1
        out: dict[str, tuple[float, float]] = {}
        for i, cell in enumerate(self.cells):
            pit, naive = out.get(str(cell[k]), (0.0, 0.0))
            out[str(cell[k])] = (
                pit + float(self.comparison.pit[i]),
                naive + float(self.comparison.naive[i]),
            )
        return dict(sorted(out.items()))


def pit_audit(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    audit_id: str,
    period: Period,
    filters: Mapping[str, Sequence[str]] | None = None,
) -> AuditResult:
    """Run one PIT audit of the profile over ``period``.

    Raises:
        RequestError: for an unknown audit or filter.
    """
    query = audit_query(catalog, audit_id, period, filters or {})
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    keys = tuple(catalog.profile.audit[audit_id].keys)
    n = 1 + len(keys)
    zero = Decimal(0)
    return AuditResult(
        audit=audit_id,
        keys=keys,
        cells=tuple(tuple(r[:n]) for r in rows),
        quantity=tuple(Decimal(r[n]) for r in rows),
        unmatched_quantity=tuple(Decimal(r[n + 3]) for r in rows),
        comparison=compare(
            [Decimal(r[n + 1]) for r in rows],
            [Decimal(r[n + 2]) if r[n + 2] is not None else zero for r in rows],
        ),
        query=query,
    )
