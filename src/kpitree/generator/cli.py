"""``kpitree-gen`` command line: generate, verify, describe, fluid, calibrate."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Annotated

import typer

from kpitree.common.errors import KpiTreeError
from kpitree.contracts.dictionary import render_dictionary
from kpitree.generator.config import Tier, load_config

app = typer.Typer(
    add_completion=False, no_args_is_help=True, help="Synthetic car-rental data generator."
)

TierOpt = Annotated[Tier, typer.Option("--tier", help="T tiny, S small, M medium, L large.")]
SeedOpt = Annotated[int, typer.Option("--seed", help="Run seed.")]
OutOpt = Annotated[Path, typer.Option("--out", help="Data root directory.")]


def _fail(exc: KpiTreeError) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(code=2)


@app.command()
def generate(
    tier: TierOpt,
    seed: SeedOpt,
    config: Annotated[
        Path | None, typer.Option("--config", help="YAML merged over the tier file.")
    ] = None,
    calibration: Annotated[Path | None, typer.Option("--calibration")] = None,
    out: OutOpt = Path("data"),
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing run.")] = False,
    check: Annotated[
        bool, typer.Option("--verify", help="Run checks V1-V11 afterwards; exit 1 on failure.")
    ] = False,
) -> None:
    """Generate raw extracts and the ground-truth bundle."""
    from kpitree.generator.run import generate as run_generate

    try:
        result = run_generate(
            tier, seed, config_path=config, calibration_path=calibration, out=out, force=force
        )
    except KpiTreeError as exc:
        raise _fail(exc) from exc
    s = result.summary
    typer.echo(f"run_id {result.run_id}")
    typer.echo(
        f"clean rows {s['clean_rows']} (completed {s['completed']}, cancelled {s['cancelled']}, "
        f"no_show {s['no_show']}); defect rows {s['defect_rows']}; "
        f"lost demand {s['lost_demand_total']}"
    )
    typer.echo(f"raw    {result.raw_dir}\ntruth  {result.truth_dir}\nseconds {s['seconds']}")
    typer.echo(f"content_hash raw {result.manifest_raw['content_hash']}")
    typer.echo(f"content_hash truth {result.manifest_truth['content_hash']}")
    if check:
        from kpitree.generator.verify import verify_run

        report = verify_run(result.run_id, out)
        typer.echo(report.render())
        raise typer.Exit(code=0 if report.ok else 1)


@app.command()
def verify(
    run_id: Annotated[str, typer.Option("--run-id", help="Run id, e.g. T-1-1a2b3c4d.")],
    data: OutOpt = Path("data"),
) -> None:
    """Run checks V1-V11; exit code 1 if any fails."""
    from kpitree.generator.verify import verify_run

    try:
        report = verify_run(run_id, data)
    except KpiTreeError as exc:
        raise _fail(exc) from exc
    typer.echo(report.render())
    raise typer.Exit(code=0 if report.ok else 1)


@app.command()
def describe(
    out: Annotated[Path, typer.Option("--out")] = Path("docs/data_dictionary.md"),
) -> None:
    """Write the data dictionary generated from the contracts."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_dictionary(), encoding="utf-8", newline="\n")
    typer.echo(f"wrote {out}")


@app.command()
def fluid(
    tier: TierOpt,
    seed: SeedOpt = 1,
    config: Annotated[Path | None, typer.Option("--config")] = None,
) -> None:
    """Print the noise-free expectation (expected values only, no files written)."""
    from kpitree.generator.fluid import solve_model

    try:
        cfg = load_config(tier, config)
        t0 = time.perf_counter()
        model = solve_model(cfg, seed)
    except KpiTreeError as exc:
        raise _fail(exc) from exc
    summary = {
        "tier": tier,
        "demand_scale": round(model.scale, 6),
        "expected_completed_bookings": round(model.completed_bookings),
        "target_bookings": cfg.target_bookings,
        "expected_utilisation": round(model.utilisation, 4),
        "target_utilisation": cfg.target_utilization,
        "p_cancel": round(model.dist.p_cancel, 4),
        "mean_rental_days": round(model.dist.mean_days, 3),
        "g6_price_factor": model.world.g6_factor,
        "notes": list(model.notes),
        "seconds": round(time.perf_counter() - t0, 3),
    }
    typer.echo(json.dumps(summary, indent=2))


@app.command()
def calibrate(
    munich: Annotated[
        Path | None, typer.Option("--munich", help="Munich trips Parquet file(s) or folder.")
    ] = None,
    hotel: Annotated[Path | None, typer.Option("--hotel", help="Hotel Booking CSV.")] = None,
    cornell: Annotated[Path | None, typer.Option("--cornell")] = None,
    out: Annotated[Path, typer.Option("--out")] = Path("data/calibration/calibration.json"),
) -> None:
    """Fit demand shapes from real files placed by the human; never downloads anything."""
    from kpitree.generator.calibration import calibrate as run_calibrate

    try:
        written = run_calibrate(munich=munich, hotel=hotel, cornell=cornell, out=out)
    except KpiTreeError as exc:
        raise _fail(exc) from exc
    for name, source in written.items():
        typer.echo(f"{name}: {source}")
    typer.echo(f"wrote {out}")


def main() -> None:
    """Entry point."""
    try:
        app()
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
