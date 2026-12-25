"""E5: how do the ETL, the decomposition and the API scale from tier S over M to L? (KB §4.4)

One invocation measures one tier, in a data root of its own (``--root``), so the published demo is
never touched:

1. ``generate``: raw extracts and ground truth (deterministic, so tiers S and M are the runs the
   other experiments use), with the checks V1-V11 of the generator as a separate step;
2. ``etl``: full rebuild in one batch, raw -> bronze -> silver -> gold -> publish, ``--repeats``
   times; then ``verify`` against the ground truth;
3. ``decompose``: profit, last month against the month before, on the published database;
4. the API: every endpoint of ``api_latency`` over real HTTP, one cold request and then
   ``--rounds`` rounds of ``--per-round`` warm requests per endpoint. The memory of the API process
   is read after each round: a leak shows as growth that does not stop.

Each step of 1 to 3 runs in a process of its own, which reports its peak working set (RAM), its
peak committed memory and the largest size of DuckDB's temporary directory (spill to disk). The
DuckDB limits are set here and stored with the result; ``memory_limit`` covers DuckDB's buffers
only, so the process needs more.

KB targets: "good on S, acceptable on M, works on L with spill to disk"; decomposition on S
< 500 ms, simulation < 300 ms. The large real file the KB also names (Evo, 4.9 GB) is not part of
this script: its licence was never confirmed (KB §3.3).

Run, on an otherwise idle machine::

    uv run python experiments/e5_scale.py run --tier S --repeats 5
    uv run python experiments/e5_scale.py run --tier M --repeats 3
    uv run python experiments/e5_scale.py run --tier L
    uv run python experiments/e5_scale.py table

Results: ``e5_scale_<run id>`` per tier and ``e5_table`` over the last run of each tier, written by
:mod:`_store`.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from _store import OUT_DIR, provenance, source_line, store
from api_latency import TARGETS_MS, _calls_cold_first, _free_port, _once, _stats, _wait

MIB = 1024 * 1024
WINDOWS = sys.platform == "win32"
SAMPLE_SECONDS = 0.2
TIERS = ("S", "M", "L")


# ---- the machine ---------------------------------------------------------------------------


class _MemoryCounters(ctypes.Structure):
    """``PROCESS_MEMORY_COUNTERS_EX`` of the Windows API."""

    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        *(
            (name, ctypes.c_size_t)
            for name in (
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
                "PrivateUsage",
            )
        ),
    ]


def own_memory() -> dict[str, float]:
    """Memory of this process in MiB: working set (RAM) and committed memory, now and peak."""
    if WINDOWS:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        read = kernel.K32GetProcessMemoryInfo
        read.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MemoryCounters), ctypes.c_uint32]
        c = _MemoryCounters()
        c.cb = ctypes.sizeof(c)
        if not read(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return {
            "rss": c.WorkingSetSize / MIB,
            "peak_rss": c.PeakWorkingSetSize / MIB,
            "committed": c.PrivateUsage / MIB,
            "peak_committed": c.PeakPagefileUsage / MIB,
        }
    status = dict(
        line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if line
    )

    def kib(name: str) -> float:
        return int(status[name].split()[0]) / 1024

    return {
        "rss": kib("VmRSS"),
        "peak_rss": kib("VmHWM"),
        "committed": kib("VmData"),
        "peak_committed": kib("VmPeak"),
    }


def machine() -> dict[str, Any]:
    """RAM of the machine and how busy its CPUs are over two seconds before a measurement."""
    if not WINDOWS:
        return {}

    class Status(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("load", ctypes.c_uint32),
            *((f"v{i}", ctypes.c_uint64) for i in range(7)),
        ]

    kernel = ctypes.WinDLL("kernel32")
    s = Status()
    s.length = ctypes.sizeof(s)
    kernel.GlobalMemoryStatusEx(ctypes.byref(s))

    def times() -> tuple[int, int]:
        idle, system, user = (ctypes.c_uint64() for _ in range(3))
        kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user))
        return idle.value, system.value + user.value  # the system time includes the idle time

    idle0, all0 = times()
    time.sleep(2)
    idle1, all1 = times()
    return {
        "ram_total_mib": round(s.v0 / MIB),
        "ram_free_mib": round(s.v1 / MIB),
        "cpu_busy_before": round(1 - (idle1 - idle0) / (all1 - all0), 3),
    }


def size_of(path: Path) -> int:
    """Bytes below ``path``; files that vanish meanwhile count as nothing."""
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


# ---- steps, each in its own process --------------------------------------------------------


def _generate(tier: str, seed: int, root: Path) -> dict[str, Any]:
    from kpitree.generator.run import generate

    r = generate(tier, seed, out=root, force=True)  # type: ignore[arg-type]
    return {
        "run_id": r.run_id,
        "summary": {
            k: r.summary[k]
            for k in ("clean_rows", "completed", "cancelled", "no_show", "defect_rows", "seconds")
        },
        "content_hash_raw": r.manifest_raw["content_hash"],
        "content_hash_truth": r.manifest_truth["content_hash"],
    }


def _verify_raw(tier: str, seed: int, root: Path) -> dict[str, Any]:
    from kpitree.generator.verify import verify_run

    report = verify_run(_paths(tier, seed, root).run_id, root)
    return {"ok": report.ok, "report": report.render().splitlines()}


def _paths(tier: str, seed: int, root: Path) -> Any:
    from kpitree.common.settings import Settings
    from kpitree.etl.paths import resolve_run

    return resolve_run(root, Settings().analytic_db, tier=tier, seed=seed)


def _etl(tier: str, seed: int, root: Path) -> dict[str, Any]:
    from kpitree.etl.config import EtlConfig
    from kpitree.etl.pipeline import run_etl

    r = run_etl(_paths(tier, seed, root), EtlConfig(), mode="full")
    return {
        "content_hash": r.content_hash,
        "seconds_by_step": r.seconds,
        "rows": {k: v["rows"] for k, v in r.tables.items()},
        "rejected": sum(r.gate.values()),
        "gold_batches": r.gold_batches,
    }


def _verify(tier: str, seed: int, root: Path) -> dict[str, Any]:
    from kpitree.etl.verify import verify_etl

    return verify_etl(_paths(tier, seed, root)).as_json()


def _decompose(tier: str, seed: int, root: Path) -> dict[str, Any]:
    from kpitree.common import db
    from kpitree.common.settings import Settings
    from kpitree.metrics.decomposition import DecompositionRequest, decompose
    from kpitree.metrics.models import Catalog
    from kpitree.metrics.sql import Period
    from kpitree.metrics.whatif import add_months, months_available

    settings = Settings()
    catalog = Catalog.load(
        settings.registry_path, settings.profiles_dir / f"{settings.profile}.yaml"
    )
    con = db.connect(settings.analytic_db, read_only=True, settings=settings)
    try:
        last: date = add_months(months_available(con, catalog)[1], -1)
        request = DecompositionRequest(
            "profit", Period.month(add_months(last, -1)), Period.month(last), {}
        )
        ms = []
        for _ in range(31):
            start = time.perf_counter()
            result = decompose(con, catalog, request)
            ms.append((time.perf_counter() - start) * 1000)
    finally:
        con.close()
    return {
        "segments": len(result.segments),
        "relative_residual": result.result.relative_residual,
        "first_ms": ms[0],
        "warm_ms": _stats(ms[1:]),
    }


STEPS: dict[str, Callable[[str, int, Path], dict[str, Any]]] = {
    "generate": _generate,
    "verify_raw": _verify_raw,
    "etl": _etl,
    "verify": _verify,
    "decompose": _decompose,
}


def worker(step: str, tier: str, seed: int, root: Path, out: Path) -> None:
    """Run one step here and write its result, time, peak memory and spill to ``out``."""
    spill = Path(os.environ["KPITREE_DUCKDB_TEMP_DIR"])
    peak = 0
    done = threading.Event()

    def watch() -> None:
        nonlocal peak
        while not done.wait(SAMPLE_SECONDS):
            peak = max(peak, size_of(spill))

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    start = time.perf_counter()
    result = STEPS[step](tier, seed, root)
    seconds = time.perf_counter() - start
    done.set()
    thread.join()
    memory = own_memory()
    report = {
        "seconds": round(seconds, 3),
        "peak_rss_mib": round(memory["peak_rss"], 1),
        "peak_committed_mib": round(memory["peak_committed"], 1),
        "peak_spill_mib": round(peak / MIB, 1),
        **result,
    }
    out.write_text(json.dumps(report, default=str), encoding="utf-8")


def serve(port: int, out: Path) -> None:
    """The API as the user runs it, writing its own memory to ``out`` a few times per second."""
    import uvicorn

    def watch() -> None:
        while True:
            # The reader may have the file open; the next sample is close.
            with contextlib.suppress(OSError):
                out.write_text(json.dumps(own_memory()), encoding="utf-8")
            time.sleep(SAMPLE_SECONDS)

    threading.Thread(target=watch, daemon=True).start()
    uvicorn.run("kpitree.api.main:app", host="127.0.0.1", port=port, log_level="warning")


# ---- the parent ----------------------------------------------------------------------------


def environment(root: Path, tier: str, memory_limit: str, threads: int) -> dict[str, str]:
    """Environment of every child: its own database, state and temporary directory."""
    return {
        **os.environ,
        "KPITREE_DATA_DIR": str(root),
        "KPITREE_ANALYTIC_DB": str(root / "gold" / f"analytic_{tier}.duckdb"),
        "KPITREE_APP_STATE_DB": str(root / "state" / f"{tier}.sqlite"),
        "KPITREE_DUCKDB_TEMP_DIR": str(root / "spill" / tier),
        "KPITREE_DUCKDB_MEMORY_LIMIT": memory_limit,
        "KPITREE_DUCKDB_THREADS": str(threads),
        "KPITREE_LOG_LEVEL": "WARNING",
    }


def run_step(step: str, args: argparse.Namespace, env: dict[str, str]) -> dict[str, Any]:
    """Run one step in a child process.

    Raises:
        SystemExit: the child failed (its output is on the terminal).
    """
    out = args.root / "work" / f"{args.tier}_{step}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    cmd = [sys.executable, __file__, "worker", "--step", step, "--tier", args.tier]
    cmd += ["--seed", str(args.seed), "--root", str(args.root), "--out", str(out)]
    code = subprocess.run(cmd, env=env, check=False).returncode
    if code or not out.is_file():
        raise SystemExit(f"tier {args.tier}: step {step} failed with exit code {code}")
    report: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    print(
        f"{args.tier} {step}: {report['seconds']:.1f} s, peak RAM {report['peak_rss_mib']:,.0f} MiB, "
        f"spill {report['peak_spill_mib']:,.0f} MiB",
        flush=True,
    )
    return report


def growth(rounds: list[dict[str, float]], field: str) -> float:
    """Slope of the memory over the second half of the rounds, MiB per round (least squares)."""
    values = [r[field] for r in rounds][len(rounds) // 2 :]
    if len(values) < 2:
        return 0.0
    return statistics.linear_regression(range(len(values)), values).slope


def measure_api(args: argparse.Namespace, env: dict[str, str]) -> dict[str, Any]:
    """Latency of every endpoint and the memory of the API over the rounds."""
    port = _free_port()
    out = args.root / "work" / f"{args.tier}_api_memory.json"
    out.unlink(missing_ok=True)
    cmd = [sys.executable, __file__, "serve", "--port", str(port), "--out", str(out)]
    proc = subprocess.Popen(cmd, env=env)

    def memory() -> dict[str, float]:
        for _ in range(20):
            time.sleep(2 * SAMPLE_SECONDS)
            try:
                sample: dict[str, float] = json.loads(out.read_text(encoding="utf-8"))
                return sample
            except (OSError, ValueError):
                continue
        raise RuntimeError("the API does not report its memory")

    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=300) as client:
            _wait(client, proc)
            idle = memory()
            calls = _calls_cold_first(client)
            cold = {c.name: _once(client, c, 0) for c in calls}
            warm: dict[str, list[float]] = {c.name: [] for c in calls}
            rounds = []
            for r in range(args.rounds):
                for call in calls:
                    for i in range(args.per_round):
                        warm[call.name].append(_once(client, call, r * args.per_round + i + 1)[0])
                rounds.append(memory())
    finally:
        proc.terminate()
        proc.wait(timeout=30)
    return {
        "requests_per_endpoint": args.rounds * args.per_round,
        "endpoints": [
            {
                "name": c.name,
                "cold_ms": cold[c.name][0],
                "warm_ms": _stats(warm[c.name]),
                "response_bytes": cold[c.name][1],
                "target_ms": TARGETS_MS.get(c.name),
            }
            for c in calls
        ],
        "memory": {
            "idle_rss_mib": idle["rss"],
            "peak_rss_mib": rounds[-1]["peak_rss"],
            "rss_mib_after_round": [r["rss"] for r in rounds],
            "committed_mib_after_round": [r["committed"] for r in rounds],
            "requests_per_round": len(calls) * args.per_round,
            "rss_growth_mib_per_round": growth(rounds, "rss"),
            "committed_growth_mib_per_round": growth(rounds, "committed"),
        },
    }


def run_tier(args: argparse.Namespace) -> None:
    """All steps of one tier; stores the result."""
    args.root = args.root.resolve()
    env = environment(args.root, args.tier, args.memory_limit, args.threads)
    for name in ("KPITREE_ANALYTIC_DB", "KPITREE_APP_STATE_DB"):
        Path(env[name]).parent.mkdir(parents=True, exist_ok=True)
    Path(env["KPITREE_DUCKDB_TEMP_DIR"]).mkdir(parents=True, exist_ok=True)
    before = machine()
    generated = run_step("generate", args, env)
    raw_check = run_step("verify_raw", args, env)
    runs = [run_step("etl", args, env) for _ in range(args.repeats)]
    verified = run_step("verify", args, env)
    decomposition = run_step("decompose", args, env)
    api = measure_api(args, env)
    run_id = generated["run_id"]
    root = args.root
    etl = {
        "repeats": args.repeats,
        "median_seconds": statistics.median(r["seconds"] for r in runs),
        "peak_rss_mib": max(r["peak_rss_mib"] for r in runs),
        "peak_committed_mib": max(r["peak_committed_mib"] for r in runs),
        "peak_spill_mib": max(r["peak_spill_mib"] for r in runs),
        "same_content_hash": len({r["content_hash"] for r in runs}) == 1,
        "content_hash": runs[0]["content_hash"],
        "rows": runs[0]["rows"],
        "rejected": runs[0]["rejected"],
        "gold_batches": runs[0]["gold_batches"],
        "runs": [
            {k: r[k] for k in ("seconds", "peak_rss_mib", "peak_spill_mib", "seconds_by_step")}
            for r in runs
        ],
    }
    report = {
        "experiment": "E5",
        "data": "Synthetic (calibrated)",
        "run_id": run_id,
        "tier": args.tier,
        "raw_bookings": etl["rows"]["bronze.bronze_bookings"],
        "duckdb_limits": {"memory_limit": args.memory_limit, "threads": args.threads},
        "machine": before,
        "generate": generated,
        "verify_raw": raw_check,
        "etl": etl,
        "verify": verified,
        "bytes": {
            "raw": size_of(root / "raw" / run_id),
            "bronze": size_of(root / "bronze" / run_id),
            "silver": size_of(root / "silver" / run_id),
            "gold": Path(env["KPITREE_ANALYTIC_DB"]).stat().st_size,
        },
        "decompose": decomposition,
        "api": api,
        **provenance(),
    }
    text = markdown(report)
    print(text)
    print(f"-> {store(f'e5_scale_{run_id}', report, text)}")


# ---- reports -------------------------------------------------------------------------------


def _endpoint(r: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(e for e in r["api"]["endpoints"] if e["name"] == name)
    return found


def markdown(r: dict[str, Any]) -> str:
    """The report of one tier for a reader."""
    etl, m, limits = r["etl"], r["api"]["memory"], r["duckdb_limits"]
    lines = [
        f"# E5: scale, tier {r['tier']}, {r['run_id']} ({r['data']})",
        "",
        source_line(r),
        "",
        f"{r['environment']['platform']}, {r['environment']['cpus']} CPUs, "
        f"{r['machine'].get('ram_total_mib', 0):,} MiB RAM; CPU busy before the run "
        f"{r['machine'].get('cpu_busy_before', 0):.0%}. DuckDB: memory_limit "
        f"{limits['memory_limit']}, {limits['threads']} threads.",
        "",
        "| Step | Seconds | Peak RAM, MiB | Peak committed, MiB | Peak spill, MiB |",
        "|---|---|---|---|---|",
    ]
    for name in ("generate", "verify_raw"):
        s = r[name]
        lines.append(
            f"| {name} | {s['seconds']:,.1f} | {s['peak_rss_mib']:,.0f} "
            f"| {s['peak_committed_mib']:,.0f} | {s['peak_spill_mib']:,.0f} |"
        )
    lines.append(
        f"| etl (median of {etl['repeats']}; memory: largest) | {etl['median_seconds']:,.1f} "
        f"| {etl['peak_rss_mib']:,.0f} | {etl['peak_committed_mib']:,.0f} "
        f"| {etl['peak_spill_mib']:,.0f} |"
    )
    v = r["verify"]
    lines += [
        f"| verify | {v['seconds']:,.1f} | {v['peak_rss_mib']:,.0f} "
        f"| {v['peak_committed_mib']:,.0f} | {v['peak_spill_mib']:,.0f} |",
        "",
        "ETL seconds by step (first run): "
        + ", ".join(f"{k} {s:,.1f}" for k, s in etl["runs"][0]["seconds_by_step"].items())
        + f". Gold in {etl['gold_batches']} batches of vehicles.",
        f"Raw bookings {etl['rows']['bronze.bronze_bookings']:,}, rejected {etl['rejected']:,}, "
        f"silver {etl['rows']['silver.silver_bookings']:,}, gold cells "
        f"{etl['rows']['gold.gold_kpi_agg']:,}. Same content hash in all runs: "
        f"{etl['same_content_hash']} (`{etl['content_hash'][:16]}`).",
        "Size on disk, MiB: "
        + ", ".join(f"{k} {b / MIB:,.0f}" for k, b in r["bytes"].items())
        + ".",
        f"Checks of the raw data (V1-V11): {'pass' if r['verify_raw']['ok'] else 'FAIL'}. Checks "
        f"against the ground truth: {'pass' if v['ok'] else 'FAIL'}.",
        *(
            f"- {c['code']} {'pass' if c['passed'] else 'FAIL'}: {c['title']}: {c['detail']}"
            for c in v["checks"]
        ),
        "",
        f"Decomposition of profit in process ({r['decompose']['segments']} segments): median "
        f"{r['decompose']['warm_ms']['median']:.1f} ms, p95 {r['decompose']['warm_ms']['p95']:.1f} ms; "
        f"relative residual {r['decompose']['relative_residual']:.1e}.",
        "",
        f"## API, {r['api']['requests_per_endpoint']} warm requests per endpoint",
        "",
        "| Endpoint | Cold ms | p50 ms | p95 ms | Max ms | Target |",
        "|---|---|---|---|---|---|",
    ]
    for e in r["api"]["endpoints"]:
        w, target = e["warm_ms"], e["target_ms"]
        verdict = (
            ""
            if target is None
            else f"< {target:.0f} ms: {'met' if w['p95'] < target else 'NOT met'} (p95)"
        )
        lines.append(
            f"| {e['name']} | {e['cold_ms']:.1f} | {w['median']:.1f} | {w['p95']:.1f} "
            f"| {w['max']:.1f} | {verdict} |"
        )
    lines += [
        "",
        f"Memory of the API process: {m['idle_rss_mib']:,.0f} MiB idle, peak "
        f"{m['peak_rss_mib']:,.0f} MiB. After each round of {m['requests_per_round']} requests: "
        + ", ".join(f"{x:,.0f}" for x in m["rss_mib_after_round"])
        + f" MiB. Slope over the second half: {m['rss_growth_mib_per_round']:+.2f} MiB per round "
        f"(committed {m['committed_growth_mib_per_round']:+.2f}).",
    ]
    return "\n".join(lines)


def table() -> None:
    """The last run of each tier side by side."""
    reports = []
    for tier in TIERS:
        for path in sorted(OUT_DIR.glob(f"e5_scale_{tier}-*.json")):
            reports.append(json.loads(path.read_text(encoding="utf-8")))
    if not reports:
        raise SystemExit("no stored run of E5")
    names = ("decomposition", "decomposition_bridge", "whatif_simulate", "whatif_backtest")
    rows = []
    for r in reports:
        slowest = max(r["api"]["endpoints"], key=lambda e: e["warm_ms"]["p95"])
        missed = [
            e["name"]
            for e in r["api"]["endpoints"]
            if e["target_ms"] is not None and e["warm_ms"]["p95"] >= e["target_ms"]
        ]
        rows.append(
            {
                "tier": r["tier"],
                "run_id": r["run_id"],
                "run_at": r["run_at"],
                "raw_bookings": r["etl"]["rows"]["bronze.bronze_bookings"],
                "etl_seconds": r["etl"]["median_seconds"],
                "etl_peak_rss_mib": r["etl"]["peak_rss_mib"],
                "etl_peak_spill_mib": r["etl"]["peak_spill_mib"],
                "verified": r["verify"]["ok"] and r["verify_raw"]["ok"],
                "endpoints": {n: _endpoint(r, n)["warm_ms"] for n in names},
                "slowest_endpoint": {"name": slowest["name"], **slowest["warm_ms"]},
                "targets_missed": missed,
                "api_peak_rss_mib": r["api"]["memory"]["peak_rss_mib"],
                "api_rss_growth_mib_per_round": r["api"]["memory"]["rss_growth_mib_per_round"],
            }
        )
    report = {
        "experiment": "E5 table",
        "data": "Synthetic (calibrated)",
        "tiers": rows,
        **provenance(),
    }
    lines = [
        "# E5: tiers side by side (Synthetic, calibrated)",
        "",
        source_line(report),
        "",
        "API times are p50 / p95 in ms over real HTTP.",
        "",
        "| Tier | Raw bookings | ETL, s | ETL peak RAM, MiB | Spill, MiB | Verified | "
        + " | ".join(names)
        + " | Slowest endpoint | Targets missed | API peak RAM, MiB | Growth, MiB/round |",
        "|" + "---|" * (11 + len(names) - 1),
    ]
    for x in rows:
        times = " | ".join(
            f"{x['endpoints'][n]['median']:.0f} / {x['endpoints'][n]['p95']:.0f}" for n in names
        )
        s = x["slowest_endpoint"]
        lines.append(
            f"| {x['tier']} | {x['raw_bookings']:,} | {x['etl_seconds']:,.1f} "
            f"| {x['etl_peak_rss_mib']:,.0f} | {x['etl_peak_spill_mib']:,.0f} "
            f"| {'yes' if x['verified'] else 'NO'} | {times} "
            f"| {s['name']} {s['median']:.0f} / {s['p95']:.0f} "
            f"| {', '.join(x['targets_missed']) or 'none'} | {x['api_peak_rss_mib']:,.0f} "
            f"| {x['api_rss_growth_mib_per_round']:+.2f} |"
        )
    text = "\n".join(lines)
    print(text)
    print(f"-> {store('e5_table', report, text)}")


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="measure one tier")
    p.add_argument("--tier", choices=("T", *TIERS), required=True)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--root", type=Path, default=Path("data/bench"))
    p.add_argument("--repeats", type=int, default=1, help="ETL runs")
    p.add_argument("--rounds", type=int, default=10)
    p.add_argument("--per-round", type=int, default=10)
    p.add_argument("--memory-limit", default="4GB", help="DuckDB memory_limit")
    p.add_argument("--threads", type=int, default=4, help="DuckDB threads")
    p.set_defaults(run=run_tier)
    p = sub.add_parser("table", help="the last run of each tier side by side")
    p.set_defaults(run=lambda _: table())
    p = sub.add_parser("worker")  # internal: one step in its own process
    p.add_argument("--step", choices=sorted(STEPS), required=True)
    p.add_argument("--tier", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=lambda a: worker(a.step, a.tier, a.seed, a.root, a.out))
    p = sub.add_parser("serve")  # internal: the API with a memory log
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=lambda a: serve(a.port, a.out))
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
