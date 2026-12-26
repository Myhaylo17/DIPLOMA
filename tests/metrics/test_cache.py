"""The cache of results that depend on the published data only (ADR-0024).

Bounds, versions, threads, failures, and results equal to the uncached path.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from datetime import date

import duckdb
import numpy as np
import pytest

import kpitree.metrics.whatif as whatif
from kpitree.common.errors import EngineError, RequestError
from kpitree.metrics.backtest import resolve_horizon, run_backtest
from kpitree.metrics.blast import read_rules, rule_impacts
from kpitree.metrics.cache import VersionedCache
from kpitree.metrics.models import Catalog
from kpitree.metrics.whatif import FittedModel, ModelCache, fit_model

WAIT = 10.0  # seconds before a stuck thread fails the test instead of hanging it


class Counter:
    """Counts its calls and returns a new object each time."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> list[int]:
        self.calls += 1
        return [self.calls]


# ---- the generic cache ---------------------------------------------------------------------------


def test_a_key_is_computed_once() -> None:
    cache: VersionedCache[list[int]] = VersionedCache(4)
    compute = Counter()
    first = cache.get("p", "v1", "a", compute)
    assert cache.get("p", "v1", "a", compute) is first and compute.calls == 1
    assert cache.get("p", "v1", "b", compute) is not first and compute.calls == 2
    assert cache.get("other", "v1", "a", compute) is not first and compute.calls == 3


def test_the_least_recently_used_entry_leaves_first() -> None:
    cache: VersionedCache[list[int]] = VersionedCache(2)
    compute = Counter()
    for key in ("a", "b", "a", "c"):  # "a" is used again before "c" needs room
        cache.get("p", "v1", key, compute)
        assert len(cache) <= 2
    assert compute.calls == 3
    cache.get("p", "v1", "a", compute)
    assert compute.calls == 3
    cache.get("p", "v1", "b", compute)
    assert compute.calls == 4 and len(cache) == 2


def test_a_cache_needs_room() -> None:
    with pytest.raises(ValueError):
        VersionedCache[int](0)


def test_a_new_data_version_drops_the_old_one_of_the_same_profile() -> None:
    cache: VersionedCache[list[int]] = VersionedCache(10)
    compute = Counter()
    for profile in ("p", "q"):
        for key in ("a", "b"):
            cache.get(profile, "v1", key, compute)
    cache.get("p", "v2", "a", compute)
    assert len(cache) == 3 and compute.calls == 5  # q keeps both, p has the new one only
    cache.get("q", "v1", "b", compute)
    assert compute.calls == 5
    cache.get("p", "v1", "a", compute)
    assert compute.calls == 6


def test_a_failure_is_not_stored() -> None:
    cache: VersionedCache[int] = VersionedCache(4)

    def fail() -> int:
        raise EngineError("not identified")

    for _ in range(2):
        with pytest.raises(EngineError):
            cache.get("p", "v1", "a", fail)
    assert len(cache) == 0
    assert cache.get("p", "v1", "a", lambda: 7) == 7


def test_threads_that_ask_for_one_key_share_one_computation() -> None:
    cache: VersionedCache[object] = VersionedCache(4)
    calls = []
    start = threading.Barrier(8, timeout=WAIT)

    def compute() -> object:
        calls.append(1)
        threading.Event().wait(0.05)  # long enough for the others to arrive
        return object()

    def ask(_: int) -> object:
        start.wait()
        return cache.get("p", "v1", "a", compute)

    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(ask, range(8)))
    assert len(calls) == 1 and all(g is got[0] for g in got)


def test_a_slow_computation_does_not_block_other_keys() -> None:
    cache: VersionedCache[str] = VersionedCache(4)
    cache.get("p", "v1", "stored", lambda: "stored")
    started, release = threading.Event(), threading.Event()

    def slow() -> str:
        started.set()
        assert release.wait(WAIT)
        return "slow"

    with ThreadPoolExecutor(2) as pool:
        waiting = pool.submit(cache.get, "p", "v1", "slow", slow)
        assert started.wait(WAIT)
        # both finish while the slow one is still running
        other: Callable[[], str] = lambda: "other"  # noqa: E731
        assert pool.submit(cache.get, "p", "v1", "other", other).result(WAIT) == "other"
        assert pool.submit(cache.get, "p", "v1", "stored", other).result(WAIT) == "stored"
        assert not waiting.done()
        release.set()
        assert waiting.result(WAIT) == "slow"


def test_a_waiting_thread_computes_itself_after_a_failure() -> None:
    cache: VersionedCache[str] = VersionedCache(4)
    started, release = threading.Event(), threading.Event()

    def fail() -> str:
        started.set()
        assert release.wait(WAIT)
        raise EngineError("broken connection")

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(cache.get, "p", "v1", "a", fail)
        assert started.wait(WAIT)
        second = pool.submit(cache.get, "p", "v1", "a", lambda: "fine")
        release.set()
        with pytest.raises(EngineError):
            first.result(WAIT)
        assert second.result(WAIT) == "fine"
    assert cache.get("p", "v1", "a", lambda: "again") == "fine"


def test_many_threads_never_exceed_the_bound() -> None:
    cache: VersionedCache[int] = VersionedCache(3)

    def ask(i: int) -> bool:
        key = i % 7
        return cache.get("p", f"v{i // 100}", key, lambda: key) == key and len(cache) <= 3

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(ask, range(400)))


# ---- fitted models -------------------------------------------------------------------------------


@pytest.fixture
def fits(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, date | None]]:
    """``(time effects, until)`` of every fit the cache runs."""
    seen: list[tuple[str, date | None]] = []
    original = fit_model

    def counted(con, catalog, time_effects="period", *, until=None):  # type: ignore[no-untyped-def]
        seen.append((time_effects, until))
        return original(con, catalog, time_effects, until=until)

    monkeypatch.setattr(whatif, "fit_model", counted)
    return seen


def _same(a: FittedModel, b: FittedModel) -> None:
    assert (a.window, a.segments, a.query) == (b.window, b.segments, b.query)
    for f in fields(a.fit):
        x, y = getattr(a.fit, f.name), getattr(b.fit, f.name)
        if isinstance(x, np.ndarray):
            assert x.tobytes() == y.tobytes(), f.name
        else:
            assert x == y or (x != x and y != y), f.name


def test_everything_that_changes_a_fit_is_in_the_key(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, fits: list[tuple[str, date | None]]
) -> None:
    cache = ModelCache()
    cut = date(2023, 5, 1)
    for _ in range(2):
        _same(cache.get(gold, catalog, "v1"), fit_model(gold, catalog))
        _same(cache.get(gold, catalog, "v1", until=cut), fit_model(gold, catalog, until=cut))
        _same(
            cache.get(gold, catalog, "v1", "group_period"),
            fit_model(gold, catalog, "group_period"),
        )
    assert fits == [("period", None), ("period", cut), ("group_period", None)]
    cache.get(gold, catalog, "v2", until=cut)
    assert len(fits) == 4 and len(cache) == 1


def test_no_cut_is_the_same_fit_as_a_cut_at_the_end_of_the_data(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    horizon = resolve_horizon(gold, catalog, None)
    assert horizon is not None
    _same(fit_model(gold, catalog), fit_model(gold, catalog, until=horizon.end))


def test_the_model_cache_is_bounded(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, fits: list[tuple[str, date | None]]
) -> None:
    cache = ModelCache(capacity=2)
    for month in (4, 5, 6, 4):
        cache.get(gold, catalog, "v1", until=date(2023, month, 1))
        assert len(cache) <= 2
    assert len(fits) == 4  # the first cut had left


def test_a_failed_fit_is_tried_again(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, fits: list[tuple[str, date | None]]
) -> None:
    cache = ModelCache()
    for _ in range(2):
        with pytest.raises(RequestError, match="no complete month"):
            cache.get(gold, catalog, "v1", until=date(2020, 1, 1))
    assert len(fits) == 2 and len(cache) == 0


def test_callers_cannot_change_a_stored_fit(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    fit = ModelCache().get(gold, catalog, "v1").fit
    for f in fields(fit):
        value = getattr(fit, f.name)
        if isinstance(value, np.ndarray):
            with pytest.raises(ValueError, match="read-only"):
                value[0] = 0.0


def test_a_backtest_with_cached_models_equals_one_without(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog, fits: list[tuple[str, date | None]]
) -> None:
    cache = ModelCache()
    horizon = resolve_horizon(gold, catalog, None)
    plain = run_backtest(gold, catalog, horizon, {}, salt="s")
    for _ in range(2):
        cached = run_backtest(
            gold,
            catalog,
            horizon,
            {},
            salt="s",
            models=lambda until: cache.get(gold, catalog, "v1", until=until),
        )
        assert cached.detail is not None and plain.detail is not None
        for name in ("revenue", "profit", "levers", "elasticity", "groups", "seed", "queries"):
            assert getattr(cached.detail, name) == getattr(plain.detail, name), name
        assert cached.notices == plain.notices
    # the default horizon ends with the data: its hindsight fit is the simulator's model
    assert horizon is not None and fits == [("period", horizon.start), ("period", None)]


# ---- blast radius --------------------------------------------------------------------------------


def test_rules_from_a_cache_equal_the_rules_read(
    gold: duckdb.DuckDBPyConnection, catalog: Catalog
) -> None:
    stored = rule_impacts(gold, catalog)
    assert stored and read_rules(gold, catalog, lambda: stored) == read_rules(gold, catalog)
