"""``kpitree-etl``: run the pipeline for a generated run and verify it against ground truth."""

from __future__ import annotations

import json
import sys
import time
from datetime import date
from pathlib import Path
from typing import Annotated

import typer

from kpitree.common.db import BUSINESS_TZ, connect, fetch_one
from kpitree.common.errors import KpiTreeError
from kpitree.common.logging import configure_logging
from kpitree.common.settings import Settings
from kpitree.etl.bronze import raw_files
from kpitree.etl.config import load_config
from kpitree.etl.flat import result_summary, run_flat
from kpitree.etl.io import write_json
from kpitree.etl.paths import RunPaths, resolve_run
from kpitree.etl.pipeline import run_etl
from kpitree.etl.verify import verify_etl

app = typer.Typer(add_completion=False, no_args_is_help=True)


def _paths(run_id: str | None, tier: str | None, seed: int | None) -> RunPaths:
    settings = Settings()
    return resolve_run(settings.data_dir, settings.analytic_db, run_id=run_id, tier=tier, seed=seed)


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")


@app.command()
def run(
    run_id: Annotated[str | None, typer.Option(help="Run id, e.g. S-42-92bad0d5")] = None,
    tier: Annotated[str | None, typer.Option(help="Tier, with --seed instead of --run-id")] = None,
    seed: Annotated[int | None, typer.Option()] = None,
    mode: Annotated[str, typer.Option(help="incremental or full")] = "incremental",
    until: Annotated[
        str | None, typer.Option(help="Cutoff date YYYY-MM-DD (exclusive, local)")
    ] = None,
    step: Annotated[
        str | None,
        typer.Option(help="Replay the extract in batches: month, quarter or year"),
    ] = None,
    config: Annotated[Path | None, typer.Option(help="ETL config YAML")] = None,
    verify: Annotated[bool, typer.Option(help="Verify against ground truth afterwards")] = False,
) -> None:
    """Run the ETL (one batch, or one batch per step with --step) and publish analytic.duckdb."""
    configure_logging()
    try:
        paths = _paths(run_id, tier, seed)
        cfg = load_config(config)
        cutoffs: list[date | None] = [date.fromisoformat(until) if until else None]
        if step is not None:
            cutoffs = [*_replay_cutoffs(paths, step), None]
        for i, cutoff in enumerate(cutoffs):
            started = time.perf_counter()
            result = run_etl(paths, cfg, mode=mode if i == 0 else "incremental", cutoff=cutoff)
            _say(
                f"{result.run_id} {result.batch_id or '-'} {result.status} "
                f"cutoff={cutoff or 'none'} new_bookings={result.new_rows.get('bookings', 0)} "
                f"as_of={result.as_of} rejected={sum(result.gate.values())} "
                f"content_hash={result.content_hash[:16]} "
                f"{time.perf_counter() - started:.1f}s {json.dumps(result.seconds)}"
            )
        if verify:
            _verify(paths)
    except KpiTreeError as exc:
        _say(f"error: {exc}")
        raise typer.Exit(1) from exc


@app.command()
def flat(
    profile: Annotated[str, typer.Option(help="Profile with an ingest section")],
    source: Annotated[Path, typer.Option(help="CSV file of bookings")],
    config: Annotated[Path | None, typer.Option(help="ETL config YAML")] = None,
) -> None:
    """Load one flat booking file and publish the profile's database."""
    configure_logging()
    try:
        started = time.perf_counter()
        result = run_flat(profile, source, load_config(config))
        _say(json.dumps(result_summary(result), sort_keys=True))
        _say(f"published {result.database} in {time.perf_counter() - started:.1f}s")
    except KpiTreeError as exc:
        _say(f"error: {exc}")
        raise typer.Exit(1) from exc


def _replay_cutoffs(paths: RunPaths, step: str) -> list[date]:
    """Month starts that split the raw bookings extract into ``step``-sized batches."""
    months = {"month": 1, "quarter": 3, "year": 12}
    if step not in months:
        raise KpiTreeError("step must be month, quarter or year", step=step)
    con = connect()
    try:
        con.read_parquet(
            [f.as_posix() for f in raw_files(paths, "bookings")], hive_partitioning=False
        ).create_view("b")
        row = fetch_one(
            con,
            "SELECT CAST(timezone($tz, min(extract_ts)) AS DATE), "
            "CAST(timezone($tz, max(extract_ts)) AS DATE) FROM b",
            {"tz": BUSINESS_TZ},
        )
    finally:
        con.close()
    if row is None or row[0] is None:
        raise KpiTreeError("raw bookings are empty", run=paths.run_id)
    first, last = row
    out: list[date] = []
    y, m = first.year, first.month
    while True:
        m += months[step]
        y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
        cut = date(y, m, 1)
        if cut > last:
            return out
        out.append(cut)


def _verify(paths: RunPaths) -> None:
    report = verify_etl(paths)
    _say(report.render())
    write_json(paths.silver / "verify.json", report.as_json())
    if not report.ok:
        raise typer.Exit(1)


@app.command()
def verify(
    run_id: Annotated[str | None, typer.Option()] = None,
    tier: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int | None, typer.Option()] = None,
) -> None:
    """Compare the run's silver and gold with the ground truth."""
    configure_logging()
    try:
        _verify(_paths(run_id, tier, seed))
    except KpiTreeError as exc:
        _say(f"error: {exc}")
        raise typer.Exit(1) from exc


def main() -> None:
    """Console entry point."""
    app()


if __name__ == "__main__":
    main()
