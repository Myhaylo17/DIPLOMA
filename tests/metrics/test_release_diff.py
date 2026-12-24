"""Release diff service: shared, new and dropped months, revised cells, effects and the residual
(ADR-0021, decision C), on tier T with an archived copy whose cells were altered and on the
hotel file published twice with one corrected row."""

from __future__ import annotations

import os
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from _releases import NEWER, OLD, World, altered, variant
from _support import FLAT_CSV, FLAT_PROFILE, PROFILES, REGISTRY, make_settings
from kpitree.common import db
from kpitree.common.errors import RequestError
from kpitree.common.releases import archived_versions, releases_dir
from kpitree.common.settings import Settings
from kpitree.engine.lmdi import RESIDUAL_RTOL
from kpitree.etl.flat import run_flat
from kpitree.metrics import releases as releases_module
from kpitree.metrics.bridge import shift_month
from kpitree.metrics.decomposition import DecompositionRequest, decompose
from kpitree.metrics.models import Catalog
from kpitree.metrics.releases import (
    ReleaseRequest,
    ReleaseResult,
    UnknownReleaseError,
    compare_releases,
)
from kpitree.metrics.sql import Period


def compare(world: World, catalog: Catalog, **request: Any) -> ReleaseResult:
    request.setdefault("metric", "profit")
    con = db.connect(world.live, read_only=True, settings=world.settings)
    try:
        return compare_releases(
            con,
            catalog,
            ReleaseRequest(**request),
            live_db=world.live,
            live_version=world.live_version,
            settings=world.settings,
        )
    finally:
        con.close()


def scale(res: ReleaseResult) -> float:
    assert res.diff is not None
    return float(sum(abs(c.base) + abs(c.comparison) for c in res.diff.cells))


# ---- statuses --------------------------------------------------------------------------------


def test_without_an_archive_there_is_one_release(world: World, catalog: Catalog) -> None:
    res = compare(world, catalog)
    assert res.status == "single_release" and res.diff is None and res.base_version is None
    assert res.message and [r.live for r in res.releases] == [True]
    assert res.releases[0].version == world.live_version and res.queries == ()


def test_an_archive_that_lacks_a_column_cannot_be_compared(world: World, catalog: Catalog) -> None:
    version = variant(world, OLD, [("ALTER TABLE gold_kpi_agg DROP COLUMN fixed_costs", {})])
    res = compare(world, catalog)
    assert res.status == "incompatible" and res.diff is None and res.base_version == version
    assert res.message is not None and "fixed_costs" in res.message
    assert len(res.releases) == 2


# ---- the altered pair ------------------------------------------------------------------------


def test_months_are_shared_new_or_dropped_by_coverage(world: World, catalog: Catalog) -> None:
    variant(world, OLD, altered(world))
    res = compare(world, catalog, metric="revenue")
    assert res.status == "compared" and res.diff is not None and res.message is None
    d = res.diff
    assert d.new_months == (world.months[0],)
    assert d.dropped_months == (shift_month(world.months[-1], 1),)
    assert [m.month for m in d.months] == world.months[1:]
    assert {m.month for m in d.months if m.revised} == set(world.months[1:4])


def test_a_month_is_revised_by_a_single_measure_the_metric_reads(
    world: World, catalog: Catalog
) -> None:
    variant(world, OLD, altered(world))
    revised = {
        m.metric: m.revised_months
        for m in compare(world, catalog, metric="revenue").diff.metrics  # type: ignore[union-attr]
    }
    # m1 moves revenue only, m4 variable costs only; m2 and m3 move every measure of a segment
    assert revised["revenue"] == 3  # m1, m2, m3
    assert revised["variable_costs"] == 3  # m2, m3, m4
    assert revised["fixed_costs"] == 2  # m2, m3
    assert revised["profit"] == 4  # m1 to m4


def test_offsetting_segments_make_a_revised_month_with_no_change(
    world: World, catalog: Catalog
) -> None:
    variant(world, OLD, altered(world))
    res = compare(world, catalog, metric="revenue", month=world.months[1])
    d = res.diff
    assert d is not None
    month = d.months[0]
    assert month.revised and month.change == Decimal(0) and d.change == Decimal(0)
    moved = sorted(c.change for c in d.cells if c.revised and c.change != 0)
    assert moved == [Decimal(-100), Decimal(100)]
    assert {c.month for c in d.cells} == {world.months[1]}
    assert abs(d.residual) <= RESIDUAL_RTOL * scale(res)
    assert any(v != 0 for v in d.effects.values())


def test_a_segment_under_another_key_exits_and_enters(world: World, catalog: Catalog) -> None:
    variant(world, OLD, altered(world))
    res = compare(world, catalog, metric="revenue", month=world.months[2])
    d = res.diff
    assert d is not None and d.change == Decimal(0)
    twins = [c for c in d.cells if c.revised]
    assert len(twins) == 2 and {c.segment[1] for c in twins} >= {"BRX"}
    exited = next(c for c in twins if c.segment[1] == "BRX")
    entered = next(c for c in twins if c.segment[1] != "BRX")
    assert exited.comparison == 0 and entered.base == 0 and entered.change == -exited.change
    assert abs(d.residual) <= RESIDUAL_RTOL * scale(res)
    assert set(d.by_dimension("branch")) >= {"BRX"}


def test_a_segment_that_only_the_live_release_holds_is_entry(
    world: World, catalog: Catalog
) -> None:
    variant(world, OLD, altered(world))
    res = compare(world, catalog, metric="revenue", month=world.months[3])
    d = res.diff
    assert d is not None
    entering = [c for c in d.cells if c.revised]
    assert len(entering) == 1 and entering[0].base == 0 and entering[0].change > 0
    assert d.entry_exit == pytest.approx(float(entering[0].change))
    assert abs(d.residual) <= RESIDUAL_RTOL * scale(res)


@pytest.mark.parametrize("metric", ["revenue", "variable_costs", "fixed_costs", "profit"])
def test_the_residual_holds_for_sum_and_product_metrics(
    world: World, catalog: Catalog, metric: str
) -> None:
    variant(world, OLD, altered(world))
    res = compare(world, catalog, metric=metric)
    d = res.diff
    assert d is not None
    assert d.change == sum((m.change for m in d.months), Decimal(0))
    assert d.base_value + d.change == d.comparison_value
    assert abs(d.residual) <= RESIDUAL_RTOL * max(scale(res), 1.0)
    assert d.change == next(m.change for m in d.metrics if m.metric == metric)
    for month in d.scope:
        one = compare(world, catalog, metric=metric, month=month)
        assert one.diff is not None
        assert abs(one.diff.residual) <= RESIDUAL_RTOL * max(scale(one), 1.0)


def test_unrevised_months_carry_no_change(world: World, catalog: Catalog) -> None:
    variant(world, OLD, altered(world))
    d = compare(world, catalog, metric="revenue").diff
    assert d is not None
    for m in d.months:
        if not m.revised:
            assert m.change == Decimal(0)
    assert d.revised_months == 3 and len(d.months) == len(world.months) - 1


def test_the_effects_of_a_month_are_those_of_the_decomposition_of_its_two_values(
    world: World, catalog: Catalog
) -> None:
    variant(world, OLD, altered(world))
    month = world.months[3]
    d = compare(world, catalog, metric="revenue", month=month).diff
    assert d is not None
    archive = next(iter(archived_versions(world.live).values()))
    con = db.connect(settings=world.settings)
    try:
        con.execute("ATTACH $archive AS archived (READ_ONLY)", {"archive": archive.as_posix()})
        con.execute("ATTACH $live AS pristine (READ_ONLY)", {"live": world.pristine.as_posix()})
        later = date(month.year + 20, month.month, 1)
        con.execute(
            "CREATE TABLE gold_kpi_agg AS SELECT * FROM archived.gold_kpi_agg WHERE period = $m",
            {"m": month},
        )
        con.execute(
            "INSERT INTO gold_kpi_agg SELECT * REPLACE ($later AS period) "
            "FROM pristine.gold_kpi_agg WHERE period = $m",
            {"later": later, "m": month},
        )
        pair = decompose(
            con,
            catalog,
            DecompositionRequest("revenue", Period.month(month), Period.month(later)),
        )
    finally:
        con.close()
    r = pair.result
    for j, f in enumerate(r.factors):
        assert d.effects[f] == pytest.approx(float(r.factor_totals[j]), abs=1e-6)
    assert d.entry_exit == pytest.approx(float(r.entry_exit.sum()), abs=1e-6)


def test_the_top_segments_are_the_largest_changes_without_the_zero_ones(
    world: World, catalog: Catalog
) -> None:
    variant(world, OLD, altered(world))
    d = compare(world, catalog, metric="profit").diff
    assert d is not None
    top = d.top_cells()
    sizes = [abs(c.change) for c in top]
    assert sizes == sorted(sizes, reverse=True) and all(s > 0 for s in sizes)
    assert len(top) <= 10 and all(c.revised for c in top)


def test_a_filter_with_no_rows_in_one_release_counts_as_zero_there(
    world: World, catalog: Catalog
) -> None:
    variant(world, OLD, altered(world))
    res = compare(world, catalog, metric="revenue", filters={"branch": ["BRX"]})
    d = res.diff
    assert d is not None and d.revised_months == 1
    month = next(m for m in d.months if m.revised)
    assert month.month == world.months[2] and month.comparison == 0 and month.base > 0
    assert len(d.months) == len(world.months) - 1  # months stay shared though they have no rows
    assert res.queries[0][1].params["f_branch"] == ["BRX"]


def test_the_same_content_under_a_new_version_revises_nothing(
    world: World, catalog: Catalog
) -> None:
    variant(world, OLD, [])
    res = compare(world, catalog, metric="profit")
    d = res.diff
    assert d is not None and d.revised_months == 0 and d.change == Decimal(0)
    assert {n.code for n in res.notices} == {"nothing_revised"}
    assert all(v == 0 for v in d.effects.values()) and d.entry_exit == 0 and d.cells
    assert d.by_dimension("class") == {} and d.top_cells() == ()


# ---- listing and choice of the base ----------------------------------------------------------


def test_the_default_base_is_the_newest_archive_and_the_list_is_newest_first(
    world: World, catalog: Catalog
) -> None:
    older = variant(world, OLD, altered(world), mtime=1_700_000_000)
    newer = variant(world, NEWER, [], mtime=1_700_500_000)
    res = compare(world, catalog)
    assert res.base_version == newer
    assert [r.version for r in res.releases] == [world.live_version, newer, older]
    assert [r.live for r in res.releases] == [True, False, False]
    assert res.releases[1].published_at is not None and res.live.published_at is not None
    assert res.releases[1].published_at < res.live.published_at
    again = compare(world, catalog, base_version=older)
    assert again.base_version == older and again.diff is not None and again.diff.revised_months > 0
    assert res.release(older).run_id is not None and res.release(older).as_of is not None


@pytest.mark.parametrize(
    "version", ["nope", "../../analytic", "A" * 16, "0" * 16, "../" + "a" * 13, ""]
)
def test_an_unknown_version_is_refused_without_touching_a_path(
    world: World, catalog: Catalog, version: str
) -> None:
    variant(world, OLD, [])
    before = sorted(p.name for p in releases_dir(world.live).iterdir())
    with pytest.raises(UnknownReleaseError):
        compare(world, catalog, base_version=version)
    assert sorted(p.name for p in releases_dir(world.live).iterdir()) == before


def test_the_live_version_is_not_a_base(world: World, catalog: Catalog) -> None:
    variant(world, OLD, [])
    with pytest.raises(UnknownReleaseError):
        compare(world, catalog, base_version=world.live_version)


def test_an_archive_that_is_not_what_its_name_says_is_left_out_with_a_notice(
    world: World, catalog: Catalog
) -> None:
    good = variant(world, OLD, altered(world))
    directory = releases_dir(world.live)
    (directory / ("9" * 16 + ".duckdb")).write_bytes(b"not a database" * 50)
    shutil.copyfile(directory / f"{good}.duckdb", directory / ("8" * 16 + ".duckdb"))
    res = compare(world, catalog)
    assert res.base_version == good and [r.version for r in res.releases][1:] == [good]
    unreadable = [n for n in res.notices if n.code == "release_unreadable"]
    assert sorted(str(n.context["version"]) for n in unreadable) == ["8" * 16, "9" * 16]
    with pytest.raises(UnknownReleaseError):
        compare(world, catalog, base_version="9" * 16)


def test_a_run_of_another_data_set_is_noted(world: World, catalog: Catalog) -> None:
    variant(world, OLD, [("UPDATE etl_meta SET value = 'T-other' WHERE key = 'run_id'", {})])
    res = compare(world, catalog)
    assert "different_run" in {n.code for n in res.notices}


# ---- requests --------------------------------------------------------------------------------


def test_a_month_must_be_the_first_and_shared(world: World, catalog: Catalog) -> None:
    variant(world, OLD, altered(world))
    with pytest.raises(RequestError, match="starts on the 1st"):
        compare(world, catalog, month=world.months[1].replace(day=15))
    with pytest.raises(RequestError, match="not in both"):
        compare(world, catalog, month=world.months[0])  # new in the live release
    with pytest.raises(RequestError, match="not in both"):
        compare(world, catalog, month=shift_month(world.months[-1], 1))  # dropped


def test_a_bad_filter_is_refused_also_without_an_archive(world: World, catalog: Catalog) -> None:
    with pytest.raises(RequestError):
        compare(world, catalog, filters={"nope": ["x"]})
    variant(world, OLD, [])
    with pytest.raises(RequestError):
        compare(world, catalog, filters={"class": []})
    with pytest.raises(RequestError):
        compare(world, catalog, filters={"nope": ["x"]})


def test_an_unknown_metric_is_refused(world: World, catalog: Catalog) -> None:
    variant(world, OLD, [])
    with pytest.raises(Exception, match="unknown metric"):
        compare(world, catalog, metric="nope")


def test_no_handle_stays_on_either_file(world: World, catalog: Catalog) -> None:
    version = variant(world, OLD, altered(world))
    compare(world, catalog)
    with pytest.raises(UnknownReleaseError):
        compare(world, catalog, base_version="x")
    with pytest.raises(RequestError):
        compare(world, catalog, month=world.months[0])
    spare = world.live.with_name("spare.duckdb")
    shutil.copyfile(world.pristine, spare)
    os.replace(spare, world.live)
    (releases_dir(world.live) / f"{version}.duckdb").unlink()


# ---- the hotel file, published twice ---------------------------------------------------------


def _hotel(tmp_path: Path) -> tuple[Settings, str, str]:
    settings = make_settings(tmp_path / "hotel").model_copy(update={"profiles_dir": PROFILES})
    first = run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    text = FLAT_CSV.read_text(encoding="utf-8")
    old = "City Hotel,0,10,2016,June,3,0,2,2,0,0,A,110.00"
    fixed = tmp_path / "b" / "flat_bookings.csv"
    fixed.parent.mkdir()
    fixed.write_text(text.replace(old, old.replace("110.00", "120.00")), encoding="utf-8")
    second = run_flat(FLAT_PROFILE, fixed, settings=settings)
    return settings, first.content_hash[:16], second.content_hash[:16]


def test_a_corrected_price_revises_only_its_month(tmp_path: Path) -> None:
    settings, old, new = _hotel(tmp_path)
    hotel = Catalog.load(REGISTRY, PROFILES / "hotel_bookings.yaml")
    live = settings.analytic_path(FLAT_PROFILE)
    con = db.connect(live, read_only=True, settings=settings)
    try:
        res = compare_releases(
            con,
            hotel,
            ReleaseRequest(metric="revenue"),
            live_db=live,
            live_version=new,
            settings=settings,
        )
    finally:
        con.close()
    assert res.status == "compared" and res.base_version == old and res.diff is not None
    d = res.diff
    assert [(m.month, m.revised) for m in d.months] == [
        (date(2016, 5, 1), False),
        (date(2016, 6, 1), True),
    ]
    assert d.new_months == () and d.dropped_months == ()
    # the booking has two nights: 2 x (120.00 - 110.00)
    assert d.change == Decimal(20)
    assert d.effects["price"] == pytest.approx(20.0, abs=1e-6)
    assert d.entry_exit == 0 and abs(d.residual) <= RESIDUAL_RTOL * scale(res)
    assert [n.code for n in res.notices] == ["different_run"]
    assert [c.change for c in d.top_cells()] == [Decimal(20)]
    assert {r.version for r in res.releases} == {old, new}


def test_the_archived_file_of_a_profile_lives_next_to_its_own_database(tmp_path: Path) -> None:
    settings, old, _ = _hotel(tmp_path)
    live = settings.analytic_path(FLAT_PROFILE)
    assert list(archived_versions(live)) == [old]
    assert archived_versions(settings.analytic_db) == {}


def test_only_unreadable_archives_are_not_called_no_archive(world: World, catalog: Catalog) -> None:
    directory = releases_dir(world.live)
    directory.mkdir(parents=True)
    (directory / ("9" * 16 + ".duckdb")).write_bytes(b"not a database")
    res = compare(world, catalog)
    assert res.status == "single_release" and [n.code for n in res.notices] == [
        "release_unreadable"
    ]
    assert res.message is not None and "can be read" in res.message


def test_an_archive_pruned_after_the_listing_is_unknown(
    world: World, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    variant(world, OLD, [])
    read = releases_module._read_archive

    def read_then_prune(path: Path, version: str, settings: Settings) -> Any:
        found = read(path, version, settings)
        path.unlink()
        return found

    monkeypatch.setattr(releases_module, "_read_archive", read_then_prune)
    with pytest.raises(UnknownReleaseError):
        compare(world, catalog)
