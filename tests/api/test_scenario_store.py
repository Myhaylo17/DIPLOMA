"""The scenario repository: rename and delete are atomic and stay inside one profile (A-030)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest

from kpitree.api.scenarios import (
    DuplicateScenarioError,
    ScenarioStore,
    StoredScenario,
    TooManyScenariosError,
)

WORKERS = 8


@pytest.fixture
def store(tmp_path: Path) -> ScenarioStore:
    return ScenarioStore(tmp_path / "state" / "app_state.sqlite")


def _add(store: ScenarioStore, name: str, profile: str = "one", most: int = 100) -> StoredScenario:
    return store.add(
        name=name,
        profile=profile,
        data_version="v1",
        levers_json='{"price": {"*": 0.1}}',
        use_elasticity=True,
        filters_json="{}",
        results_json='{"b": 1,  "a": "Ціна"}',  # odd spacing: kept as it was written
        most=most,
    )


def _rows(store: ScenarioStore) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(store.path)) as con:
        return con.execute("SELECT rowid, * FROM scenarios ORDER BY rowid").fetchall()


def _at_once(calls: list[Callable[[], object]]) -> list[object]:
    """Results (or the raised exceptions) of calls that start together."""
    gate = Barrier(len(calls))

    def run(call: Callable[[], object]) -> object:
        gate.wait()
        try:
            return call()
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


def test_saves_at_once_do_not_pass_the_limit(store: ScenarioStore) -> None:
    calls = [lambda n=n: _add(store, str(n), most=3) for n in range(WORKERS)]
    results = _at_once(calls)
    assert sum(isinstance(r, StoredScenario) for r in results) == 3 == len(_rows(store))
    assert sum(isinstance(r, TooManyScenariosError) for r in results) == WORKERS - 3


def test_rename_changes_the_name_and_nothing_else(store: ScenarioStore) -> None:
    first, second = _add(store, "A"), _add(store, "B")
    before = _rows(store)
    renamed = store.rename("one", first.scenario_id, "Z")
    assert renamed == replace(first, name="Z")
    assert store.list("one") == [renamed, second]  # the order stays
    after = _rows(store)
    name = 2  # rowid, scenario_id, name, ...
    assert after[0][name] == "Z" and after[1] == before[1]
    assert after[0][:name] + after[0][name + 1 :] == before[0][:name] + before[0][name + 1 :]


def test_rename_to_a_taken_name_changes_nothing(store: ScenarioStore) -> None:
    first, _ = _add(store, "A"), _add(store, "B")
    before = _rows(store)
    with pytest.raises(DuplicateScenarioError):
        store.rename("one", first.scenario_id, "B")
    assert _rows(store) == before


def test_rename_to_its_own_name_succeeds(store: ScenarioStore) -> None:
    first = _add(store, "A")
    assert store.rename("one", first.scenario_id, "A") == first


def test_a_name_is_unique_within_one_profile_only(store: ScenarioStore) -> None:
    mine, _ = _add(store, "A"), _add(store, "B", profile="two")
    renamed = store.rename("one", mine.scenario_id, "B")
    assert renamed is not None and renamed.name == "B"


def test_delete_removes_one_scenario_and_frees_its_name(store: ScenarioStore) -> None:
    first, second = _add(store, "A"), _add(store, "B")
    assert store.delete("one", first.scenario_id) is True
    assert store.list("one") == [second]
    assert store.delete("one", first.scenario_id) is False
    assert _add(store, "A").scenario_id != first.scenario_id


def test_an_unknown_id_or_another_profile_is_not_found(store: ScenarioStore) -> None:
    mine = _add(store, "A")
    before = _rows(store)
    for profile, scenario_id in (
        ("two", mine.scenario_id),
        ("one", "nope"),
        ("one", "' OR 1=1 --"),
        ("one", "%"),
    ):
        assert store.rename(profile, scenario_id, "Z") is None
        assert store.delete(profile, scenario_id) is False
    assert _rows(store) == before


def test_deletes_at_once_remove_the_scenario_once(store: ScenarioStore) -> None:
    mine = _add(store, "A")
    done = _at_once([lambda: store.delete("one", mine.scenario_id)] * WORKERS)
    assert sorted(done, key=str) == [False] * (WORKERS - 1) + [True]


def test_renames_at_once_to_one_name_give_it_to_one_scenario(store: ScenarioStore) -> None:
    ids = [_add(store, f"S{i}").scenario_id for i in range(WORKERS)]
    done = _at_once([lambda i=i: store.rename("one", i, "Z") for i in ids])  # type: ignore[misc]
    assert sum(isinstance(d, StoredScenario) for d in done) == 1
    assert sum(isinstance(d, DuplicateScenarioError) for d in done) == WORKERS - 1
    assert [s.name for s in store.list("one")].count("Z") == 1
