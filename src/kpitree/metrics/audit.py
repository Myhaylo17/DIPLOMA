"""PIT audit service: what history says against what today's versions would say about it.

The naive method applies the latest version to every past record (what a report built on the
current tables would do); KB §4.4 experiment E2 measures how far that distorts the past. A
profile declares three kinds of audit: a versioned rate, versioned cost rules and versioned
attribution of an entity to its segment (A-029, ADR-0020).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import duckdb

from kpitree.engine.audit import AuditComparison, compare
from kpitree.metrics.models import Catalog, VersionedAttributionAudit, VersionedCostAudit
from kpitree.metrics.sql import (
    Period,
    Query,
    audit_moves_query,
    audit_query,
    audit_timeline_query,
    check_coverage,
    coverage_query,
    grain_for,
)


@dataclass(frozen=True)
class ComponentTotals:
    """One cost component over the period: as stored (PIT) and at the current rule."""

    id: str
    label: str
    pit: float
    naive: float


@dataclass(frozen=True)
class Move:
    """Facts of one entity under keys it no longer has.

    Attributes:
        entity: Entity id (e.g. a vehicle).
        key: Key values the facts carry, in the order of ``keys``.
        current_key: Key values of the entity's last version.
        first_day: First fact date under ``key`` in the period.
        last_day: Last fact date under ``key`` in the period.
        records: Facts.
        quantity: Their quantity.
        value: Their value, which the naive method attributes to ``current_key``.
    """

    entity: str
    key: tuple[str, ...]
    current_key: tuple[str, ...]
    first_day: date
    last_day: date
    records: int
    quantity: Decimal
    value: Decimal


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
        components: Cost components (versioned cost audits only).
        moves: Entities that changed keys, largest value first (attribution audits only).
        moves_query: The query of ``moves``.
    """

    audit: str
    keys: tuple[str, ...]
    cells: tuple[tuple[date, ...] | tuple[object, ...], ...]
    quantity: tuple[Decimal, ...]
    unmatched_quantity: tuple[Decimal, ...]
    comparison: AuditComparison
    query: Query = field(repr=False)
    components: tuple[ComponentTotals, ...] = ()
    moves: tuple[Move, ...] = ()
    moves_query: Query | None = field(default=None, repr=False)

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
        RequestError: for an unknown audit or filter, or a period outside the data.
    """
    grain, table = grain_for(catalog, [period])
    first, last = con.execute(coverage_query(table).sql).fetchall()[0]
    check_coverage(grain, first, last, [period])
    query = audit_query(catalog, audit_id, period, filters or {})
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    a = catalog.profile.audit[audit_id]
    keys = tuple(a.keys)
    n = 1 + len(keys)
    zero = Decimal(0)
    components: tuple[ComponentTotals, ...] = ()
    if isinstance(a, VersionedCostAudit):
        # Columns n+4 onwards: the PIT and the naive cost of each component.
        def total(column: int) -> float:
            return float(sum((Decimal(r[column]) for r in rows if r[column] is not None), zero))

        components = tuple(
            ComponentTotals(c.id, c.label, total(n + 4 + 2 * i), total(n + 5 + 2 * i))
            for i, c in enumerate(a.components)
        )
    moves: tuple[Move, ...] = ()
    moves_query = None
    if isinstance(a, VersionedAttributionAudit):
        moves_query = audit_moves_query(catalog, audit_id, period, filters or {})
        k = len(keys)
        moves = tuple(
            Move(
                entity=str(r[0]),
                key=tuple(str(v) for v in r[1 : 1 + k]),
                current_key=tuple(str(v) for v in r[1 + k : 1 + 2 * k]),
                first_day=r[1 + 2 * k],
                last_day=r[2 + 2 * k],
                records=int(r[3 + 2 * k]),
                quantity=Decimal(r[4 + 2 * k]),
                value=Decimal(r[5 + 2 * k]),
            )
            for r in con.execute(moves_query.sql, dict(moves_query.params)).fetchall()
        )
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
        components=components,
        moves=moves,
        moves_query=moves_query,
    )


@dataclass(frozen=True)
class Rate:
    """One rate of a version, named as the profile names it."""

    id: str
    label: str
    unit: str
    value: Decimal


@dataclass(frozen=True)
class VersionRow:
    """One version of the audited table.

    Attributes:
        key: Key dimension values, in the order of ``keys``.
        version: Version number within the key.
        rates: Rates of the version (e.g. price per day).
        valid_from: First date the version is valid.
        valid_to: First date it is no longer valid (``9999-12-31`` while open).
        is_current: Whether it is the current version.
        bookings: Records the version priced in the period.
        quantity: Their quantity (e.g. billing days).
    """

    key: tuple[str, ...]
    version: int
    rates: tuple[Rate, ...]
    valid_from: date
    valid_to: date
    is_current: bool
    bookings: int
    quantity: Decimal


@dataclass(frozen=True)
class TimelineResult:
    """Versions of an audited table with what each priced; none for an attribution audit."""

    audit: str
    keys: tuple[str, ...]
    versions: tuple[VersionRow, ...]
    query: Query | None = field(default=None, repr=False)


def audit_timeline(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    audit_id: str,
    period: Period,
    filters: Mapping[str, Sequence[str]] | None = None,
) -> TimelineResult:
    """Version timeline of one audit (KB §6.4 page 5).

    Raises:
        RequestError: for an unknown audit or filter.
    """
    a = catalog.profile.audit.get(audit_id)
    if isinstance(a, VersionedAttributionAudit):
        return TimelineResult(audit=audit_id, keys=tuple(a.keys), versions=())
    query = audit_timeline_query(catalog, audit_id, period, filters or {})
    rows = con.execute(query.sql, dict(query.params)).fetchall()
    assert a is not None  # audit_timeline_query rejects unknown ids
    if isinstance(a, VersionedCostAudit):
        rates = [(term.id, term.label, term.unit) for term in a.terms]
    else:
        rates = [("rate", a.label, "money")]
    keys = tuple(a.keys)
    n, m = len(keys), len(rates)
    return TimelineResult(
        audit=audit_id,
        keys=keys,
        versions=tuple(
            VersionRow(
                key=tuple(str(v) for v in r[:n]),
                version=int(r[n]),
                rates=tuple(
                    Rate(rid, label, unit, Decimal(r[n + 1 + i]))
                    for i, (rid, label, unit) in enumerate(rates)
                ),
                valid_from=r[n + 1 + m],
                valid_to=r[n + 2 + m],
                is_current=bool(r[n + 3 + m]),
                bookings=int(r[n + 4 + m]),
                quantity=Decimal(r[n + 5 + m]),
            )
            for r in rows
        ),
        query=query,
    )
