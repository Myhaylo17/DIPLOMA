"""Archive of the outgoing release before a publication (ADR-0021, decision C)."""

from __future__ import annotations

import logging
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from _support import FLAT_CSV, FLAT_PROFILE, PROFILES, make_settings
from kpitree.common import db
from kpitree.common.releases import (
    KEEP_RELEASES,
    archived_versions,
    release_path,
    releases_dir,
    version_of,
)
from kpitree.common.settings import Settings
from kpitree.etl import publish as publish_module
from kpitree.etl.config import EtlConfig
from kpitree.etl.flat import run_flat
from kpitree.etl.paths import RunPaths
from kpitree.etl.pipeline import run_etl
from kpitree.etl.publish import PublishError, archive_outgoing, prune_releases

HASH_A = "a1" * 32
HASH_B = "b2" * 32
SECOND = 1_000_000_000


def _settings(root: Path) -> Settings:
    return make_settings(root).model_copy(update={"profiles_dir": PROFILES})


def _live(settings: Settings, content_hash: str | None, *, mtime: int = 1_700_000_000) -> Path:
    """A small live file with a monthly table and ``etl_meta``, modified at ``mtime`` seconds."""
    live = settings.analytic_db
    live.parent.mkdir(parents=True, exist_ok=True)
    live.unlink(missing_ok=True)
    con = db.connect(live, settings=settings)
    try:
        con.execute(
            "CREATE TABLE gold_kpi_agg AS SELECT DATE '2025-01-01' AS period, 'SUV' AS class_id, "
            "CAST(12.50 AS DECIMAL(12, 2)) AS revenue"
        )
        con.execute("CREATE TABLE etl_meta (key VARCHAR, value VARCHAR)")
        con.execute("INSERT INTO etl_meta VALUES ('run_id', 'r1')")
        if content_hash is not None:
            con.execute("INSERT INTO etl_meta VALUES ('content_hash', $h)", {"h": content_hash})
        con.execute("CHECKPOINT")
    finally:
        con.close()
    os.utime(live, ns=(mtime * SECOND, mtime * SECOND))
    return live


def _archive(settings: Settings, new_hash: str | None) -> Path | None:
    return archive_outgoing(
        settings.analytic_db, new_hash, monthly_table="gold_kpi_agg", settings=settings
    )


def _rows(path: Path, settings: Settings, sql: str) -> list[tuple[Any, ...]]:
    con = db.connect(path, read_only=True, settings=settings)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


# ---- names -----------------------------------------------------------------------------------


def test_a_version_is_the_start_of_a_lower_case_hex_hash() -> None:
    assert version_of(HASH_A) == "a1a1a1a1a1a1a1a1"
    for bad in (None, "", "a1" * 7, "A1" * 32, "zz" * 32, "a1" * 32 + "\n"):
        assert version_of(bad) is None


@pytest.mark.parametrize(
    "version",
    ["../" + "a" * 13, "A" * 16, "a" * 15, "a" * 17, "a" * 15 + "\n", "a/" + "a" * 14, ""],
)
def test_a_path_is_never_made_from_anything_but_sixteen_hex_digits(
    tmp_path: Path, version: str
) -> None:
    with pytest.raises(ValueError, match="not a release version"):
        release_path(tmp_path / "analytic.duckdb", version)


def test_the_directory_of_a_profile_follows_its_file(tmp_path: Path) -> None:
    assert releases_dir(tmp_path / "gold" / "analytic.duckdb") == tmp_path / "gold" / "releases" / (
        "analytic"
    )
    other = Settings(analytic_db=tmp_path / "gold" / "analytic.duckdb").analytic_path("hotel")
    assert releases_dir(other).name == "analytic_hotel"


def test_the_listing_takes_archives_only(tmp_path: Path) -> None:
    live = tmp_path / "analytic.duckdb"
    assert archived_versions(live) == {}
    directory = releases_dir(live)
    directory.mkdir(parents=True)
    for name in ("a" * 16 + ".duckdb", "b" * 16 + ".duckdb", "c" * 16 + ".next.duckdb"):
        (directory / name).write_bytes(b"x")
    for name in ("A" * 16 + ".duckdb", "d" * 15 + ".duckdb", "notes.txt", "e" * 16 + ".duckdb.wal"):
        (directory / name).write_bytes(b"x")
    (directory / ("f" * 16 + ".duckdb")).mkdir()
    assert list(archived_versions(live)) == ["a" * 16, "b" * 16]


# ---- archive ---------------------------------------------------------------------------------


def test_nothing_is_archived_without_a_live_file_a_hash_or_a_change(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    assert _archive(settings, HASH_B) is None  # no live file
    _live(settings, HASH_A)
    assert _archive(settings, None) is None
    assert _archive(settings, "") is None
    assert _archive(settings, HASH_A) is None  # the same content
    _live(settings, None)
    assert _archive(settings, HASH_B) is None  # the outgoing file has no hash
    _live(settings, "NOT-HEX")
    assert _archive(settings, HASH_B) is None
    assert archived_versions(settings.analytic_db) == {}


def test_the_outgoing_release_is_written_with_its_time(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    live = _live(settings, HASH_A)
    path = _archive(settings, HASH_B)
    assert path == release_path(live, version_of(HASH_A) or "")
    assert path is not None and path.stat().st_mtime_ns == 1_700_000_000 * SECOND
    assert _rows(path, settings, "SELECT * FROM gold_kpi_agg") == _rows(
        live, settings, "SELECT * FROM gold_kpi_agg"
    )
    assert _rows(path, settings, "SELECT * FROM etl_meta ORDER BY key") == _rows(
        live, settings, "SELECT * FROM etl_meta ORDER BY key"
    )
    published = _rows(path, settings, "SELECT value FROM release_meta WHERE key = 'published_at'")
    assert datetime.fromisoformat(published[0][0]) == datetime.fromtimestamp(1_700_000_000, UTC)
    assert list(path.parent.iterdir()) == [path]


def test_the_same_version_is_overwritten(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _live(settings, HASH_A)
    first = _archive(settings, HASH_B)
    _live(settings, HASH_A, mtime=1_700_000_500)
    second = _archive(settings, "c3" * 32)
    assert first == second and list(archived_versions(settings.analytic_db)) == [version_of(HASH_A)]
    assert second is not None and second.stat().st_mtime_ns == 1_700_000_500 * SECOND


def test_no_handle_stays_on_the_live_file_or_the_archive(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    live = _live(settings, HASH_A)
    path = _archive(settings, HASH_B)
    assert path is not None
    replacement = tmp_path / "next.duckdb"
    shutil.copyfile(live, replacement)
    os.replace(replacement, live)  # fails on Windows while a connection holds the live file
    path.unlink()
    live.unlink()


def test_only_the_newest_archives_are_kept(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    live = settings.analytic_db
    for i in range(KEEP_RELEASES + 3):
        _live(settings, f"{i:016x}" + "0" * 48, mtime=1_700_000_000 + 100 * i)
        assert _archive(settings, HASH_B) is not None
    assert len(archived_versions(live)) == KEEP_RELEASES + 3  # archiving alone deletes nothing
    stray = releases_dir(live) / "notes.txt"
    stray.write_text("keep")
    _live(settings, f"{99:016x}" + "0" * 48, mtime=1_700_100_000)
    _archive(settings, HASH_B)
    prune_releases(live)
    kept = list(archived_versions(live))
    assert len(kept) == KEEP_RELEASES
    assert min(kept) == f"{4:016x}" and f"{3:016x}" not in kept and f"{99:016x}" in kept
    assert stray.read_text() == "keep"


def test_a_failure_is_logged_and_leaves_no_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings(tmp_path)
    _live(settings, HASH_A)

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(publish_module, "_write_release", broken)
    with caplog.at_level(logging.WARNING, logger=publish_module.LOG.name):
        assert _archive(settings, HASH_B) is None
    assert "could not archive" in caplog.text
    assert list(releases_dir(settings.analytic_db).iterdir()) == []


def test_a_live_file_that_cannot_be_read_does_not_stop_the_publication(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    live = settings.analytic_db
    live.parent.mkdir(parents=True)
    live.write_bytes(b"this is not a database" * 100)
    assert _archive(settings, HASH_B) is None
    assert archived_versions(live) == {}


# ---- both ETL paths --------------------------------------------------------------------------


def _corrected(path: Path) -> Path:
    """The fixture with one price corrected: a June booking of City Hotel, 110.00 to 120.00."""
    text = FLAT_CSV.read_text(encoding="utf-8")
    old = "City Hotel,0,10,2016,June,3,0,2,2,0,0,A,110.00"
    assert old in text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace(old, old.replace("110.00", "120.00")), encoding="utf-8")
    return path


def _tables(settings: Settings) -> dict[str, list[tuple[Any, ...]]]:
    path = settings.analytic_path(FLAT_PROFILE)
    return {
        name: _rows(path, settings, f"SELECT * FROM {name} ORDER BY ALL")
        for name in ("gold_kpi_agg", "gold_kpi_daily", "etl_meta")
    }


def test_a_corrected_row_makes_the_first_run_a_release(tmp_path: Path) -> None:
    settings = _settings(tmp_path / "live")
    first = run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    assert archived_versions(first.database) == {}
    before = _tables(settings)
    second = run_flat(
        FLAT_PROFILE, _corrected(tmp_path / "b" / "flat_bookings.csv"), settings=settings
    )
    assert second.content_hash != first.content_hash
    found = archived_versions(second.database)
    assert list(found) == [first.content_hash[:16]]
    archive = found[first.content_hash[:16]]
    assert (
        _rows(archive, settings, "SELECT * FROM gold_kpi_agg ORDER BY ALL")
        == before["gold_kpi_agg"]
    )
    assert _rows(archive, settings, "SELECT * FROM etl_meta ORDER BY key") == before["etl_meta"]
    assert releases_dir(second.database).name == f"analytic_{FLAT_PROFILE}"


def test_only_a_successful_publication_prunes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path / "live")
    first = run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    directory = releases_dir(first.database)
    directory.mkdir(parents=True)
    for i in range(KEEP_RELEASES):
        old = directory / f"{i:016x}.duckdb"
        old.write_bytes(b"x")
        os.utime(old, ns=(i * SECOND, i * SECOND))
    corrected = _corrected(tmp_path / "b" / "flat_bookings.csv")

    def held(*_args: object, **_kwargs: object) -> int:
        raise PublishError("the live file is held")

    with monkeypatch.context() as patch:
        patch.setattr("kpitree.etl.flat.publish", held)
        with pytest.raises(PublishError):
            run_flat(FLAT_PROFILE, corrected, settings=settings)
    assert f"{0:016x}" in archived_versions(first.database)
    run_flat(FLAT_PROFILE, corrected, settings=settings)
    kept = archived_versions(first.database)
    assert len(kept) == KEEP_RELEASES
    assert f"{0:016x}" not in kept and first.content_hash[:16] in kept


def test_the_archive_changes_neither_the_hash_nor_the_served_tables(tmp_path: Path) -> None:
    corrected = _corrected(tmp_path / "same" / "flat_bookings.csv")
    with_history = _settings(tmp_path / "with")
    run_flat(FLAT_PROFILE, FLAT_CSV, settings=with_history)
    after = run_flat(FLAT_PROFILE, corrected, settings=with_history)
    assert archived_versions(after.database)
    without = _settings(tmp_path / "without")
    alone = run_flat(FLAT_PROFILE, corrected, settings=without)
    assert archived_versions(alone.database) == {}
    assert after.content_hash == alone.content_hash
    assert _tables(with_history) == _tables(without)


def test_the_same_content_twice_is_one_release(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    corrected = _corrected(tmp_path / "b" / "flat_bookings.csv")
    run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    assert archived_versions(settings.analytic_path(FLAT_PROFILE)) == {}
    run_flat(FLAT_PROFILE, corrected, settings=settings)
    run_flat(FLAT_PROFILE, corrected, settings=settings)
    assert len(archived_versions(settings.analytic_path(FLAT_PROFILE))) == 1


def test_a_failing_archive_does_not_block_the_publication(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    first = run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    (first.database.parent / "releases").write_text("a file where the directory belongs")
    second = run_flat(
        FLAT_PROFILE, _corrected(tmp_path / "b" / "flat_bookings.csv"), settings=settings
    )
    served = _rows(
        second.database, settings, "SELECT value FROM etl_meta WHERE key = 'content_hash'"
    )
    assert served == [(second.content_hash,)] and second.content_hash != first.content_hash


def test_the_car_rental_pipeline_archives_what_it_replaces(
    fresh: tuple[RunPaths, Settings],
) -> None:
    paths, settings = fresh
    first = run_etl(paths, EtlConfig(), mode="full", settings=settings)
    live = settings.analytic_db
    assert archived_versions(live) == {}
    before = _rows(live, settings, "SELECT * FROM gold_kpi_agg ORDER BY ALL")
    stale = "c3" * 32
    con = db.connect(live, settings=settings)
    try:
        con.execute("UPDATE etl_meta SET value = $h WHERE key = 'content_hash'", {"h": stale})
        con.execute("CHECKPOINT")
    finally:
        con.close()
    second = run_etl(paths, EtlConfig(), mode="full", settings=settings)
    assert second.content_hash == first.content_hash
    found = archived_versions(live)
    assert list(found) == [version_of(stale)]
    archive = found[version_of(stale) or ""]
    assert _rows(archive, settings, "SELECT * FROM gold_kpi_agg ORDER BY ALL") == before
    assert _rows(archive, settings, "SELECT value FROM etl_meta WHERE key = 'content_hash'") == [
        (stale,)
    ]
    run_etl(paths, EtlConfig(), mode="full", settings=settings)
    assert list(archived_versions(live)) == [version_of(stale)]
