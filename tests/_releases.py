"""A live copy of the tier-T database and altered releases of it, for the release-diff tests."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from kpitree.common import db
from kpitree.common.releases import version_of
from kpitree.common.settings import Settings
from kpitree.etl.publish import archive_outgoing

Statement = tuple[str, dict[str, Any]]
OLD = "d4" * 32
NEWER = "e5" * 32
LATER = 1_800_000_000  # seconds; the archives get older times than the live copy


@dataclass(frozen=True)
class World:
    """A live copy of the tier-T database and the way to archive altered variants of it."""

    settings: Settings
    pristine: Path
    live_version: str
    months: list[date]
    segments: list[tuple[str, str]]

    @property
    def live(self) -> Path:
        return self.settings.analytic_db


def query(path: Path, settings: Settings, sql: str) -> list[tuple[Any, ...]]:
    con = db.connect(path, read_only=True, settings=settings)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def variant(
    world: World,
    digest: str,
    statements: list[Statement],
    *,
    mtime: int = 1_700_000_000,
) -> str:
    """Archive a copy of the data with ``statements`` applied and the hash ``digest`` as the
    release that the next publication replaced; the live file is the unaltered data again."""
    shutil.copyfile(world.pristine, world.live)
    con = db.connect(world.live, settings=world.settings)
    try:
        con.execute("UPDATE etl_meta SET value = $h WHERE key = 'content_hash'", {"h": digest})
        for sql, params in statements:
            con.execute(sql, params)
        con.execute("CHECKPOINT")
    finally:
        con.close()
    os.utime(world.live, ns=(mtime * 10**9, mtime * 10**9))
    archive = archive_outgoing(
        world.live, "00" * 32, monthly_table="gold_kpi_agg", settings=world.settings
    )
    assert archive is not None
    shutil.copyfile(world.pristine, world.live)
    return version_of(digest) or ""


def altered(world: World) -> list[Statement]:
    """Offsetting, entry and exit, a new and a dropped month, and a cost-only revision."""
    m, s = world.months, world.segments
    key = "period = $month AND class_id = $class AND branch_id = $branch"

    def at(month: date, seg: tuple[str, str]) -> dict[str, Any]:
        return {"month": month, "class": seg[0], "branch": seg[1]}

    return [
        # m1: two segments offset each other
        (f"UPDATE gold_kpi_agg SET revenue = revenue + 100 WHERE {key}", at(m[1], s[0])),
        (f"UPDATE gold_kpi_agg SET revenue = revenue - 100 WHERE {key}", at(m[1], s[1])),
        # m2: a segment under another key: it exits and its twin enters, net change 0
        (
            f"UPDATE gold_kpi_agg SET branch_id = 'BRX' WHERE {key}",
            at(m[2], s[2]),
        ),
        # m3: a segment only the live release holds (entry)
        (f"DELETE FROM gold_kpi_agg WHERE {key}", at(m[3], s[3])),
        # m4: costs only
        (
            f"UPDATE gold_kpi_agg SET variable_costs = variable_costs + 7 WHERE {key}",
            at(m[4], s[4]),
        ),
        # a month before the data of the archive, and one after the live data
        ("DELETE FROM gold_kpi_agg WHERE period = $month", {"month": m[0]}),
        (
            "INSERT INTO gold_kpi_agg SELECT * REPLACE ((period + INTERVAL 1 MONTH)::DATE AS "
            "period) FROM gold_kpi_agg WHERE period = $month",
            {"month": m[-1]},
        ),
    ]
