"""Archives an altered copy of a published database next to it, so that Release Diff has a pair.

Usage: ``uv run python tests/make_release_pair.py <copy of analytic.duckdb>``. Used for the recorded
web fixture and for a demonstration. The older release is invented: one late correction, one month
whose segments offset each other, and no last month. The published database itself is refused.
"""

from __future__ import annotations

import os
import shutil
import sys
from datetime import date
from pathlib import Path

from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.etl.publish import archive_outgoing

ROOT = Path(__file__).resolve().parent.parent
MONTHLY = "gold_kpi_agg"
OLDER_HASH = "0ade" * 16
MONTH_NS = 30 * 86_400 * 10**9


def make_pair(live: Path, settings: Settings) -> Path:
    """Archive an altered copy of ``live``; the bytes and the time of ``live`` stay as they were.

    Raises:
        ValueError: if ``live`` is inside the data directory of the repository.
    """
    live = live.resolve()
    if live.is_relative_to(ROOT / "data"):
        raise ValueError(f"work on a copy, not on {live}")
    work = live.with_name("pair") / live.name
    work.parent.mkdir(exist_ok=True)
    try:
        shutil.copyfile(live, work)
        con = db.connect(work, settings=settings)
        try:
            months: list[date] = [
                r[0]
                for r in con.execute(
                    f"SELECT DISTINCT period FROM {MONTHLY} ORDER BY 1 DESC LIMIT 4"
                ).fetchall()
            ]
            last, late, _, offset = months
            segments = con.execute(
                f"SELECT class_id, branch_id FROM {MONTHLY} WHERE period = $month "
                "AND revenue > 1000 ORDER BY 1, 2 LIMIT 2",
                {"month": offset},
            ).fetchall()
            changes = [(late, segments[0], "revenue * 0.97")]
            changes += [
                (offset, segments[0], "revenue + 1000"),
                (offset, segments[1], "revenue - 1000"),
            ]
            for month, (class_id, branch_id), value in changes:
                con.execute(
                    f"UPDATE {MONTHLY} SET revenue = {value} "
                    "WHERE period = $month AND class_id = $class_id AND branch_id = $branch_id",
                    {"month": month, "class_id": class_id, "branch_id": branch_id},
                )
            con.execute(f"DELETE FROM {MONTHLY} WHERE period = $month", {"month": last})
            con.execute(
                "UPDATE etl_meta SET value = $hash WHERE key = 'content_hash'", {"hash": OLDER_HASH}
            )
            con.execute("UPDATE etl_meta SET value = $day WHERE key = 'as_of'", {"day": str(last)})
        finally:
            con.close()
        earlier = live.stat().st_mtime_ns - MONTH_NS
        os.utime(work, ns=(earlier, earlier))
        archived = archive_outgoing(work, "0" * 64, monthly_table=MONTHLY, settings=settings)
        if archived is None:
            raise ValueError("the copy could not be archived; see the log")
        target = live.parent / "releases" / live.stem / archived.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(archived, target)
        return target
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


if __name__ == "__main__":
    print(make_pair(Path(sys.argv[1]), Settings()))
