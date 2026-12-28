"""Per-request context: profile, read-only DuckDB connection and data version (ADR-0008/0014).

The analytic file is opened read-only for the duration of one request and closed afterwards;
nothing holds it between requests, so the ETL can replace it atomically (``os.replace`` fails on
Windows while a reader has the file open). Two versions are kept apart: ``file_version`` (time and
size) tells that the file was replaced while it was being opened; ``data_version`` names the
content, so publishing the same data again changes nothing for a reader.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Annotated, Any

import duckdb
from fastapi import Depends, Query, Request

from kpitree.api.errors import ApiError
from kpitree.api.scenarios import ScenarioStore
from kpitree.api.visitor import Visitor
from kpitree.api.workspaces import WorkspaceManager
from kpitree.auth.store import User
from kpitree.common import db
from kpitree.common.errors import ConfigError
from kpitree.common.releases import VERSION_LENGTH
from kpitree.common.settings import Settings
from kpitree.metrics.blast import RuleImpacts
from kpitree.metrics.cache import VersionedCache
from kpitree.metrics.meta import latest_complete_month
from kpitree.metrics.models import Catalog
from kpitree.metrics.sql import Period
from kpitree.metrics.whatif import FittedModel, ModelCache

log = logging.getLogger("kpitree.api")
_OPEN_ATTEMPTS = 3
IMPACT_CAPACITY = 8  # one entry per profile and data version


@dataclass
class AppState:
    """Process-wide, read-mostly state: settings, catalogs and results of the published data.

    Attributes:
        cache: Fitted What-If models.
        held_back: What each error rule holds back (the slow query of the blast radius).
        workspaces: Uploaded data sets; their ids are profile ids too (ADR-0026).
    """

    settings: Settings
    catalogs: dict[str, Catalog]
    scenarios: ScenarioStore
    cache: ModelCache = field(default_factory=ModelCache)
    held_back: VersionedCache[RuleImpacts] = field(
        default_factory=lambda: VersionedCache(IMPACT_CAPACITY)
    )
    workspaces: WorkspaceManager = field(init=False)

    def __post_init__(self) -> None:
        self.workspaces = WorkspaceManager(self.settings, self.forget)

    def forget(self, profile: str) -> None:
        """Drop the stored results of a profile whose data are deleted."""
        self.cache.drop(profile)
        self.held_back.drop(profile)


def load_catalogs(settings: Settings) -> dict[str, Catalog]:
    """Every profile of ``profiles_dir`` checked against the registry (fails at startup).

    Raises:
        ConfigError: if a profile is invalid, ids repeat, or the default profile is missing.
    """
    catalogs: dict[str, Catalog] = {}
    for path in sorted(settings.profiles_dir.glob("*.yaml")):
        catalog = Catalog.load(settings.registry_path, path)
        if catalog.profile.id in catalogs:
            raise ConfigError("duplicate profile id", profile=catalog.profile.id)
        catalogs[catalog.profile.id] = catalog
    if settings.profile not in catalogs:
        raise ConfigError("default profile not found", profile=settings.profile)
    return catalogs


def analytic_path(settings: Settings, profile_id: str) -> Path:
    """Database file of a profile (see :meth:`Settings.analytic_path`)."""
    return settings.analytic_path(profile_id)


def file_version(path: Path) -> str:
    """Time and size of the published file (changes whenever the ETL replaces it).

    Raises:
        ApiError: 503 ``data_unavailable`` if the file does not exist.
    """
    try:
        st = path.stat()
    except OSError as exc:
        raise ApiError(
            503,
            "data_unavailable",
            "The analytic database is not published yet. Run the ETL.",
            headers={"Retry-After": "5"},
        ) from exc
    return f"{st.st_mtime_ns:x}-{st.st_size:x}"


def open_readonly(settings: Settings, path: Path) -> duckdb.DuckDBPyConnection:
    """Open the file read-only, retrying briefly while it is being replaced.

    Raises:
        ApiError: 503 ``data_unavailable`` if it cannot be opened.
    """
    last: Exception | None = None
    for attempt in range(_OPEN_ATTEMPTS):
        try:
            file_version(path)
            return db.connect(path, read_only=True, settings=settings)
        except (duckdb.Error, ApiError) as exc:
            last = exc
            time.sleep(0.05 * (attempt + 1))
        except OSError as exc:  # the database file has its own check; this is the work directory
            log.error("cannot use the DuckDB work directory", extra={"error": str(exc)})
            raise ApiError(
                503,
                "data_unavailable",
                "The work directory of the database cannot be used. Check KPITREE_DUCKDB_TEMP_DIR.",
                headers={"Retry-After": "5"},
            ) from exc
    if isinstance(last, ApiError):
        raise last
    log.warning("cannot open the analytic database", extra={"error": str(last)})
    raise ApiError(
        503,
        "data_unavailable",
        "The analytic database cannot be opened right now. Retry shortly.",
        headers={"Retry-After": "1"},
    )


def content_hash(con: duckdb.DuckDBPyConnection) -> str | None:
    """Content hash that the ETL stored in the database, if it did."""
    try:
        row = db.fetch_one(con, "SELECT value FROM etl_meta WHERE key = 'content_hash'")
    except duckdb.CatalogException:
        return None
    return str(row[0]) if row else None


def data_version(digest: str | None, file: str) -> str:
    """Name of the published data: the start of its content hash, or else the file version."""
    return digest[:VERSION_LENGTH] if digest else file


@dataclass
class Ctx:
    """What an endpoint needs: its profile's catalog, a connection and the data version.

    Attributes:
        file_version: Time and size of the open file.
        content_hash: Full hash of the published content, if the database has one.
    """

    state: AppState
    catalog: Catalog
    con: duckdb.DuckDBPyConnection
    file_version: str
    content_hash: str | None

    @property
    def settings(self) -> Settings:
        """Application settings."""
        return self.state.settings

    @property
    def data_version(self) -> str:
        """Version of the published data (see :func:`data_version`)."""
        return data_version(self.content_hash, self.file_version)

    @property
    def seed_salt(self) -> str:
        """Content hash of the published data (stable across re-publishing the same data)."""
        return self.content_hash or self.file_version

    def is_current(self, version: str) -> bool:
        """Whether a stored result belongs to the published data. Results saved before versions
        named the content carry the file version; they stay valid while that file is live."""
        return version in (self.data_version, self.file_version)


def get_state(request: Request) -> AppState:
    """The application state."""
    state: AppState = request.app.state.kpitree
    return state


def profile_catalog(state: AppState, profile: str | None, visitor: User | None) -> Catalog:
    """Catalog of ``profile``: a built-in one (the default when omitted) or a workspace of the
    ``visitor``. Every way to the data goes through here.

    Raises:
        ApiError: 404 ``unknown_profile``, also for a deleted or unfinished workspace and for one
            of somebody else: the answer does not say that it exists.
    """
    pid = profile or state.settings.profile
    catalog = state.catalogs.get(pid) or state.workspaces.catalog(
        pid, visitor.id if visitor else None
    )
    if catalog is None:
        raise ApiError(404, "unknown_profile", "No such profile.", details={"profile": pid})
    return catalog


ProfileParam = Annotated[
    str | None, Query(description="Profile id; the default profile when omitted.")
]


@contextmanager
def open_ctx(state: AppState, profile: str | None, visitor: User | None) -> Iterator[Ctx]:
    """Open the profile's analytic database read-only; it is closed when the block ends."""
    catalog = profile_catalog(state, profile, visitor)
    path = analytic_path(state.settings, catalog.profile.id)
    # The version is read before the file is opened and checked again after: if the ETL replaced
    # the file in between, the connection may hold the old file under the new version.
    for attempt in range(_OPEN_ATTEMPTS):
        version = file_version(path)
        con = open_readonly(state.settings, path)
        if file_version(path) == version or attempt == _OPEN_ATTEMPTS - 1:
            break
        con.close()
    try:
        yield Ctx(state, catalog, con, version, content_hash(con))
    finally:
        con.close()


def get_ctx(
    state: Annotated[AppState, Depends(get_state)],
    visitor: Visitor,
    profile: ProfileParam = None,
) -> Iterator[Ctx]:
    """Dependency: one read-only connection for the duration of one request."""
    with open_ctx(state, profile, visitor) as ctx:
        yield ctx


CtxDep = Annotated[Ctx, Depends(get_ctx)]


def fitted_model(ctx: Ctx, until: date | None = None) -> FittedModel:
    """The elasticity fit of this data version (estimated on first use).

    ``until`` hides the months from that day on, as in ``fit_model``.

    Raises:
        ApiError: 422 ``capability_disabled`` for a profile without What-If.
    """
    if not ctx.catalog.profile.capabilities.whatif:
        raise ApiError(422, "capability_disabled", "This profile has no What-If.")
    return ctx.state.cache.get(ctx.con, ctx.catalog, ctx.data_version, until=until)


def parse_filters(text: str | None) -> dict[str, list[str]]:
    """``filters`` query parameter: a JSON object ``{"class": ["SUV"], ...}``.

    Raises:
        ApiError: 422 ``invalid_filters``.
    """
    if not text:
        return {}
    bad = ApiError(
        422, "invalid_filters", 'filters must be a JSON object such as {"class": ["SUV"]}.'
    )
    try:
        data: Any = json.loads(text)
    except (ValueError, RecursionError) as exc:  # RecursionError: nested too deeply
        raise bad from exc
    if not isinstance(data, dict):
        raise bad
    out: dict[str, list[str]] = {}
    for dim, values in data.items():
        if not isinstance(dim, str) or not isinstance(values, list) or not values:
            raise bad
        if not all(isinstance(v, str) and v for v in values):
            raise bad
        out[dim] = [str(v) for v in values]
    try:  # JSON can spell half of a surrogate pair, which no answer or database can hold
        json.dumps(out, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise bad from exc
    return out


FiltersParam = Annotated[
    str | None,
    Query(description='Filters as JSON, e.g. {"class": ["SUV"], "branch": ["BR01"]}.'),
]


@dataclass(frozen=True)
class PeriodPair:
    """Base (P0) and comparison (P1) periods of a request."""

    base: Period
    comparison: Period


def resolve_periods(
    ctx: Ctx,
    base_from: date | None,
    base_to: date | None,
    period_from: date | None,
    period_to: date | None,
) -> PeriodPair:
    """P0 = ``[base_from, base_to)``, P1 = ``[period_from, period_to)`` (half-open).

    Missing dates default to the last complete month (P1) and the month before it (P0); giving
    only part of a period is an error.

    Raises:
        ApiError: 422 ``invalid_period``.
    """
    given = [d is not None for d in (base_from, base_to, period_from, period_to)]
    if given[0] != given[1] or given[2] != given[3]:
        raise ApiError(
            422, "invalid_period", "Give both ends of a period (from and to), or neither."
        )
    if base_from and base_to and period_from and period_to:
        return PeriodPair(Period(base_from, base_to), Period(period_from, period_to))
    last = latest_complete_month(ctx.con, ctx.catalog)
    previous = date(last.year - (last.month == 1), (last.month - 2) % 12 + 1, 1)
    cmp_default = Period.month(last)
    base_default = Period.month(previous)
    return PeriodPair(
        Period(base_from, base_to) if base_from and base_to else base_default,
        Period(period_from, period_to) if period_from and period_to else cmp_default,
    )


def check_metric(catalog: Catalog, metric_id: str | None) -> str:
    """``metric_id`` or the profile default; 422 ``unknown_metric`` if it is not a metric."""
    mid = metric_id or catalog.profile.default_metric
    if mid not in catalog.profile.metrics:
        raise ApiError(
            422, "unknown_metric", "The profile has no such metric.", details={"metric": mid}
        )
    return mid


def filters_text(filters: Mapping[str, Sequence[str]]) -> str:
    """Stable text of a filter selection (for logs and notices)."""
    return json.dumps({k: sorted(set(v)) for k, v in sorted(filters.items())})
