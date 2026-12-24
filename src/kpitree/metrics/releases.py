"""Release diff: the live release against an archived one (ADR-0021, decision C).

Before a publication replaces ``analytic.duckdb`` the ETL keeps the monthly table and ``etl_meta``
of the outgoing file (:func:`kpitree.etl.publish.archive_outgoing`). ``compare_releases`` reads
the measures of every profile metric per month and segment from each release with one generated
query over the release's own coverage and sets them side by side.

A month is *shared*, *new* or *dropped* by the coverage of the two tables, never by filtered
rows; a shared month without rows for the filter counts as zero, so its change is entry/exit, as
in the bridge. A month is *revised* for a metric when, in at least one segment, a measure the
metric reads differs between the releases. The comparison is the exact ``Decimal`` of the query,
without a tolerance: a month whose segments offset each other is revised with change 0.00. A
revised month goes through the LMDI decomposition of the metric with P0 = the archived release and
P1 = the live one (mode ``entry_exit``); the effects add up over months. Values and changes come
from the decimals, ``residual = change - effects - entry/exit``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import duckdb

from kpitree.common import db
from kpitree.common.errors import RequestError
from kpitree.common.releases import archived_versions, release_path
from kpitree.common.settings import Settings
from kpitree.engine.composite import Component, combine
from kpitree.engine.factors import decompose_product
from kpitree.metrics.bridge import months_of, shift_month
from kpitree.metrics.decomposition import Notice, Segment, _align, _fetch
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period, Query, coverage_query, segment_series_query

TOP_SEGMENTS = 10
Status = Literal["single_release", "incompatible", "compared"]
_OLDEST = datetime.min.replace(tzinfo=UTC)


class UnknownReleaseError(RequestError):
    """The requested base version is not an archived release that can be read."""


@dataclass(frozen=True)
class Release:
    """A published version of the data."""

    version: str
    run_id: str | None
    as_of: date | None
    published_at: datetime | None
    live: bool

    @property
    def recency(self) -> tuple[datetime, bool, str]:
        """Sort key: newest first when reversed; the live release wins a tie."""
        return (self.published_at or _OLDEST, self.live, self.version)


@dataclass(frozen=True)
class ReleaseRequest:
    """What to compare: the metric, an archived version (the newest when ``None``), one month
    (all shared months when ``None``) and filters."""

    metric: str
    base_version: str | None = None
    month: date | None = None
    filters: Mapping[str, Sequence[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Cell:
    """The requested metric in one (month, segment), in both releases."""

    month: date
    segment: Segment
    base: Decimal
    comparison: Decimal
    revised: bool

    @property
    def change(self) -> Decimal:
        """Live value minus archived value."""
        return self.comparison - self.base


@dataclass(frozen=True)
class MetricChange:
    """One metric over all shared months."""

    metric: str
    revised_months: int
    change: Decimal


@dataclass(frozen=True)
class MonthChange:
    """One shared month of the requested metric."""

    month: date
    base: Decimal
    comparison: Decimal
    revised: bool

    @property
    def change(self) -> Decimal:
        """Live value minus archived value."""
        return self.comparison - self.base


@dataclass(frozen=True)
class ReleaseDiff:
    """The revision of the requested metric.

    Attributes:
        new_months: Months only the live release holds.
        dropped_months: Months only the archived release holds.
        metrics: Every metric of the profile over all shared months.
        months: Every shared month of the requested metric.
        scope: Months that the rest of the fields cover: the requested one, or all shared.
        dimensions: Segment dimension ids, the order of each segment tuple.
        cells: Every (month, segment) of the scope, sorted.
        factors: Factor ids of the metric.
        effects: Effect of each factor summed over the revised months of the scope.
        entry_exit: Entry/exit term summed over the same months.
    """

    new_months: tuple[date, ...]
    dropped_months: tuple[date, ...]
    metrics: tuple[MetricChange, ...]
    months: tuple[MonthChange, ...]
    scope: tuple[date, ...]
    dimensions: tuple[str, ...]
    cells: tuple[Cell, ...]
    factors: tuple[str, ...]
    effects: Mapping[str, float]
    entry_exit: float

    @property
    def revised_months(self) -> int:
        """Shared months that are revised for the requested metric."""
        return sum(m.revised for m in self.months)

    @property
    def base_value(self) -> Decimal:
        """Value of the metric in the archived release over the scope."""
        return sum((c.base for c in self.cells), Decimal(0))

    @property
    def comparison_value(self) -> Decimal:
        """Value of the metric in the live release over the scope."""
        return sum((c.comparison for c in self.cells), Decimal(0))

    @property
    def change(self) -> Decimal:
        """Live value minus archived value over the scope."""
        return self.comparison_value - self.base_value

    @property
    def residual(self) -> float:
        """Change minus the factor effects and the entry/exit term."""
        return float(self.change) - sum(self.effects.values()) - self.entry_exit

    def by_dimension(self, dimension: str) -> dict[str, tuple[Decimal, Decimal]]:
        """``value -> (base, comparison)`` of the values of one dimension that have at least one
        revised cell in the scope, sorted by value."""
        k = self.dimensions.index(dimension)
        totals: dict[str, tuple[Decimal, Decimal]] = {}
        revised: set[str] = set()
        for c in self.cells:
            base, comparison = totals.get(c.segment[k], (Decimal(0), Decimal(0)))
            totals[c.segment[k]] = (base + c.base, comparison + c.comparison)
            if c.revised:
                revised.add(c.segment[k])
        return {v: totals[v] for v in sorted(revised)}

    def top_cells(self) -> tuple[Cell, ...]:
        """The :data:`TOP_SEGMENTS` revised cells with the largest absolute change; cells
        without a change are left out."""
        moved = [c for c in self.cells if c.change != 0]
        moved.sort(key=lambda c: (-abs(c.change), c.month, c.segment))
        return tuple(moved[:TOP_SEGMENTS])


@dataclass(frozen=True)
class ReleaseResult:
    """Outcome of one comparison.

    Attributes:
        profile: Profile id.
        request: The request.
        table: Monthly table both releases are read from.
        status: ``compared``, ``single_release`` (nothing archived) or ``incompatible``.
        message: Why there is no comparison; ``None`` when ``compared``.
        releases: Live and readable archived releases, newest first.
        base_version: Resolved archived version (the default when none was requested).
        diff: Set only when ``compared``.
        notices: Remarks on the comparison.
        queries: ``(name, query)`` of both releases when ``compared``.
    """

    profile: str
    request: ReleaseRequest
    table: str
    status: Status
    message: str | None
    releases: tuple[Release, ...]
    base_version: str | None
    diff: ReleaseDiff | None
    notices: tuple[Notice, ...]
    queries: tuple[tuple[str, Query], ...]

    def release(self, version: str) -> Release:
        """The listed release ``version``."""
        return next(r for r in self.releases if r.version == version)

    @property
    def live(self) -> Release:
        """The live release."""
        return next(r for r in self.releases if r.live)


def _parse_date(text: object) -> date | None:
    try:
        return date.fromisoformat(str(text))
    except ValueError:
        return None


def _parse_time(text: object) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _meta(con: duckdb.DuckDBPyConnection, table: str) -> dict[str, str]:
    """``key -> value`` of ``etl_meta`` or ``release_meta`` (empty when the table is missing)."""
    try:
        rows = con.execute(f"SELECT key, value FROM {table}").fetchall()  # fixed names only
    except duckdb.CatalogException:
        return {}
    return {str(k): str(v) for k, v in rows}


def _release(
    meta: Mapping[str, str], version: str, published: datetime | None, live: bool
) -> Release:
    return Release(
        version=version,
        run_id=meta.get("run_id"),
        as_of=_parse_date(meta["as_of"]) if "as_of" in meta else None,
        published_at=published,
        live=live,
    )


def _read_archive(path: Path, version: str, settings: Settings) -> Release | None:
    """The release an archive holds, or ``None`` if it cannot be opened or its ``etl_meta`` hash
    does not start with its file name."""
    try:
        con = db.connect(path, read_only=True, settings=settings)
    except duckdb.Error:
        return None
    try:
        meta = _meta(con, "etl_meta")
        stored = _meta(con, "release_meta")
    except duckdb.Error:
        return None
    finally:
        con.close()
    if not meta.get("content_hash", "").startswith(version):
        return None
    published = _parse_time(stored["published_at"]) if "published_at" in stored else None
    return _release(meta, version, published, live=False)


def _all_measures(catalog: Catalog) -> list[str]:
    """Measures of every metric of the profile, in registry order."""
    needed = {m for mid in catalog.profile.metrics for m in catalog.measures_of(mid)}
    return [m for m in catalog.registry.measures if m in needed]


def _required_columns(catalog: Catalog, measures: Sequence[str]) -> list[str]:
    """Columns of the monthly table that a comparison reads (filters may use any dimension)."""
    p = catalog.profile
    columns = {p.source.monthly.time_column, *(d.column for d in p.dimensions.values())}
    columns |= {p.source.measures[m] for m in measures}
    return sorted(columns)


def _span(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> Period | None:
    """Whole months of the monthly table, or ``None`` when it is empty."""
    first, last = _fetch(con, coverage_query(catalog.profile.source.monthly))[0]
    if first is None or last is None:
        return None
    return Period(first, shift_month(last, 1))


def _by_month(rows: Sequence[tuple[Any, ...]]) -> dict[date, list[tuple[Any, ...]]]:
    out: dict[date, list[tuple[Any, ...]]] = {}
    for row in rows:
        out.setdefault(row[0], []).append(row[1:])
    return out


def _values(
    catalog: Catalog, metric: str, side: Mapping[str, list[Decimal]], n: int
) -> list[Decimal]:
    """Segment values of a metric: the signed sum of the measures of its components."""
    out = [Decimal(0)] * n
    for spec, sign in catalog.components(metric):
        out = [v + sign * x for v, x in zip(out, side[spec.measure], strict=True)]
    return out


def _factors(catalog: Catalog, metric: str) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(f.id for spec, _ in catalog.components(metric) for f in spec.factors)
    )


def _diff(
    catalog: Catalog,
    request: ReleaseRequest,
    measures: Sequence[str],
    base_rows: Mapping[date, list[tuple[Any, ...]]],
    live_rows: Mapping[date, list[tuple[Any, ...]]],
    base_months: Sequence[date],
    live_months: Sequence[date],
) -> ReleaseDiff:
    shared = sorted(set(base_months) & set(live_months))
    if request.month is not None and request.month not in shared:
        raise RequestError("the month is not in both releases", month=request.month)
    scope = tuple(shared if request.month is None else [request.month])
    n_dims = len(catalog.profile.segment_by)
    factors = _factors(catalog, request.metric)
    metrics = list(catalog.profile.metrics)
    revised_months = dict.fromkeys(metrics, 0)
    change = dict.fromkeys(metrics, Decimal(0))
    months: list[MonthChange] = []
    cells: list[Cell] = []
    effects = dict.fromkeys(factors, 0.0)
    entry_exit = 0.0
    for month in shared:
        rows = [(0, *r) for r in base_rows.get(month, [])]
        rows += [(1, *r) for r in live_rows.get(month, [])]
        segments, (m0, m1) = _align(rows, n_dims, measures)
        for mid in metrics:
            v0, v1 = (
                _values(catalog, mid, m0, len(segments)),
                _values(catalog, mid, m1, len(segments)),
            )
            read = catalog.measures_of(mid)
            revised = [any(m0[x][i] != m1[x][i] for x in read) for i in range(len(segments))]
            revised_months[mid] += any(revised)
            change[mid] += sum(v1, Decimal(0)) - sum(v0, Decimal(0))
            if mid != request.metric:
                continue
            months.append(
                MonthChange(month, sum(v0, Decimal(0)), sum(v1, Decimal(0)), any(revised))
            )
            if month not in scope:
                continue
            cells += [Cell(month, seg, v0[i], v1[i], revised[i]) for i, seg in enumerate(segments)]
            if not any(revised):
                continue
            result = combine(
                mid,
                [
                    Component(spec.metric, sign, decompose_product(spec, m0, m1, "entry_exit"))
                    for spec, sign in catalog.components(mid)
                ],
            )
            for j, f in enumerate(result.factors):
                effects[f] += float(result.factor_totals[j])
            entry_exit += float(result.entry_exit.sum())
    return ReleaseDiff(
        new_months=tuple(sorted(set(live_months) - set(base_months))),
        dropped_months=tuple(sorted(set(base_months) - set(live_months))),
        metrics=tuple(MetricChange(m, revised_months[m], change[m]) for m in metrics),
        months=tuple(months),
        scope=scope,
        dimensions=tuple(catalog.profile.segment_by),
        cells=tuple(cells),
        factors=factors,
        effects=effects,
        entry_exit=entry_exit,
    )


def compare_releases(
    con: duckdb.DuckDBPyConnection,
    catalog: Catalog,
    request: ReleaseRequest,
    *,
    live_db: Path,
    live_version: str,
    settings: Settings,
) -> ReleaseResult:
    """Compare the live release (``con``, read-only) with an archived one.

    The archived file is opened here, read-only, and closed before returning; every archive of the
    listing is opened once to read its identity. ``request.base_version`` is looked up in the
    directory listing and never turned into a path.

    Raises:
        UnknownReleaseError: if ``base_version`` is not a readable archived release.
        RequestError: for a month that is not the 1st or not in both releases, an unknown
            metric or a bad filter.
        EngineError: if the data do not satisfy the factor identities.
    """
    catalog.metric(request.metric)
    if request.month is not None:
        Period.month(request.month)
    table = catalog.profile.source.monthly
    measures = _all_measures(catalog)
    live_span = _span(con, catalog)
    live_query = (
        None
        if live_span is None
        else segment_series_query(catalog, measures, live_span, request.filters)
    )

    stat = live_db.stat()
    live = _release(
        _meta(con, "etl_meta"),
        live_version,
        datetime.fromtimestamp(stat.st_mtime_ns / 1e9, UTC),
        live=True,
    )
    archives, notices = [], []
    for version, path in archived_versions(live_db).items():
        if version == live_version:
            continue
        found = _read_archive(path, version, settings)
        if found is None:
            notices.append(
                Notice(
                    "release_unreadable",
                    "An archived release cannot be read and is left out.",
                    {"version": version},
                )
            )
        else:
            archives.append(found)
    releases = tuple(sorted([live, *archives], key=lambda r: r.recency, reverse=True))
    by_version = {r.version: r for r in archives}
    if request.base_version is not None and request.base_version not in by_version:
        raise UnknownReleaseError("no such archived release", version=request.base_version)
    base = (
        by_version[request.base_version]
        if request.base_version is not None
        else max(archives, key=lambda r: r.recency, default=None)
    )

    def result(
        status: Status,
        message: str | None,
        diff: ReleaseDiff | None = None,
        extra: Sequence[Notice] = (),
        queries: Sequence[tuple[str, Query]] = (),
    ) -> ReleaseResult:
        return ReleaseResult(
            profile=catalog.profile.id,
            request=request,
            table=table.table,
            status=status,
            message=message,
            releases=releases,
            base_version=None if base is None else base.version,
            diff=diff,
            notices=(*notices, *extra),
            queries=tuple(queries),
        )

    if base is None:
        return result(
            "single_release",
            "No archived release can be read; the notices name them."
            if notices
            else "No earlier release is archived. The next publication of different data adds one.",
        )
    try:  # a publication may have pruned the archive since it was listed
        base_con = db.connect(
            release_path(live_db, base.version), read_only=True, settings=settings
        )
    except duckdb.Error as exc:
        raise UnknownReleaseError(
            "the archived release is gone or unreadable", version=base.version
        ) from exc
    try:
        have = {
            str(r[0])
            for r in base_con.execute(
                "SELECT column_name FROM duckdb_columns() WHERE table_name = $table",
                {"table": table.table},
            ).fetchall()
        }
        missing = [c for c in _required_columns(catalog, measures) if c not in have]
        if missing:
            return result(
                "incompatible",
                f"The archived release lacks columns that the profile reads: {', '.join(missing)}.",
            )
        base_span = _span(base_con, catalog)
        base_query = (
            None
            if base_span is None
            else segment_series_query(catalog, measures, base_span, request.filters)
        )
        base_rows = [] if base_query is None else _fetch(base_con, base_query)
    finally:
        base_con.close()
    live_rows = [] if live_query is None else _fetch(con, live_query)
    base_months = [] if base_span is None else months_of(base_span)
    live_months = [] if live_span is None else months_of(live_span)
    diff = _diff(
        catalog,
        request,
        measures,
        _by_month(base_rows),
        _by_month(live_rows),
        base_months,
        live_months,
    )

    extra = []
    if base.run_id is not None and live.run_id is not None and base.run_id != live.run_id:
        extra.append(
            Notice(
                "different_run",
                "The releases come from different runs: a difference may be a correction of the "
                "source, or the runs may read different data sets.",
                {"base_run": base.run_id, "live_run": live.run_id},
            )
        )
    if not diff.months:
        extra.append(Notice("no_shared_months", "The two releases have no month in common."))
    elif diff.revised_months == 0:
        extra.append(
            Notice("nothing_revised", "No shared month differs for this metric and these filters.")
        )
    queries = []
    if base_query is not None:
        queries.append((f"base_release_{base.version}", base_query))
    if live_query is not None:
        queries.append((f"live_release_{live.version}", live_query))
    return result("compared", None, diff, extra, queries)
