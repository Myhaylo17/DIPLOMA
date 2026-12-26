"""Phase 5 gate evidence: latency of every API endpoint, measured over real HTTP.

Starts ``uvicorn kpitree.api.main:app`` as a separate process on a free localhost port against a
published analytic database, calls each endpoint once cold (the first call after start: opens the
file, fits the elasticity model, warms caches) and then N times warm, and reports the median,
95th percentile and maximum in milliseconds. Requests are sequential, on one keep-alive
connection, so the numbers are service time, not throughput. KB §5 targets: decomposition on
tier S < 500 ms, What-If simulation < 300 ms; ADR-0021: release diff < 500 ms; ADR-0022: surface
< 300 ms, backtest, concentration and blast radius < 500 ms (the targets are compared with the measurement and
never quoted as a result).

Run: ``uv run python experiments/api_latency.py [--db data/gold/analytic.duckdb] [--n 30]``.
Writes ``experiments/results/api_latency_<run id>.json`` and ``.md``. With ``--releases N`` the API
serves a temporary copy next to N invented older releases (one month of revenue altered), and the
files get the suffix ``_releases<N>``: Release Diff opens every archive once per request.
Every run is also kept in ``experiments/results/history/`` under its UTC time: the main files hold
the last run only, and a document that quotes an older one names the dated file.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from kpitree.common import db as kpitree_db
from kpitree.common.settings import Settings
from kpitree.etl.publish import archive_outgoing

OUT_DIR = Path(__file__).parent / "results"
HISTORY_DIR = OUT_DIR / "history"  # not read by /benchmarks, which lists the folder above
TARGETS_MS = {
    "decomposition": 500.0,
    "decomposition_bridge": 500.0,
    "release_diff": 500.0,
    "whatif_simulate": 300.0,
    "whatif_surface": 300.0,
    "whatif_backtest": 500.0,
    "decomposition_concentration": 500.0,
    "lineage_blast_radius": 500.0,
}
SCENARIOS: list[dict[str, Any]] = [
    {"levers": {}},
    {"levers": {"price": {"SUV": 0.08}}},
    {"levers": {"price": {"*": -0.05}, "fleet": {"BR01": 0.1}}},
    {"levers": {"demand": {"*": 0.2}}},
    {"levers": {"costs": {"*": 0.05}, "price": {"PREM": 0.1}}},
    {"levers": {"fleet": {"*": -0.1}, "demand": {"SUV": 0.15}}},
]

SURFACES: list[dict[str, Any]] = [
    {"x": {"lever": "price", "key": "ECON"}, "y": {"lever": "fleet", "key": "BR01"}},
    {
        "levers": {"costs": {"*": 0.05}},
        "x": {"lever": "price", "key": "*"},
        "y": {"lever": "demand", "key": "*"},
        "size": 21,
    },
]

GOALS: list[dict[str, Any]] = [
    {"lever": "price", "key": "ECON", "target_delta_pct": 0.005},
    {"lever": "demand", "key": "*", "target_delta_pct": 0.05, "levers": {"fleet": {"*": -0.1}}},
    {"lever": "fleet", "key": "BR01", "target_delta_pct": 0.9},
]


@dataclass
class Call:
    """One endpoint under test."""

    name: str
    method: str
    path: str
    params: dict[str, Any] | None = None
    bodies: list[dict[str, Any]] | None = None


def _with_releases(db: Path, directory: Path, count: int) -> Path:
    """A copy of ``db`` in ``directory`` with ``count`` altered releases archived next to it."""
    settings = Settings()
    live = directory / db.name
    shutil.copyfile(db, live)
    for i in range(count):
        con = kpitree_db.connect(live, settings=settings)
        try:
            con.execute(
                "UPDATE etl_meta SET value = $h WHERE key = 'content_hash'",
                {"h": f"{i + 1:064x}"[::-1]},
            )
            con.execute(
                "UPDATE gold_kpi_agg SET revenue = revenue + 1 "
                "WHERE period = (SELECT max(period) FROM gold_kpi_agg)"
            )
        finally:
            con.close()
        if (
            archive_outgoing(live, "f" * 64, monthly_table="gold_kpi_agg", settings=settings)
            is None
        ):
            raise RuntimeError("a release could not be archived")
    shutil.copyfile(db, live)
    return live


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start(db: Path, state: Path, port: int) -> subprocess.Popen[bytes]:
    env = {
        **os.environ,
        "KPITREE_ANALYTIC_DB": str(db),
        "KPITREE_APP_STATE_DB": str(state),
        "KPITREE_LOG_LEVEL": "WARNING",
    }
    cmd = [sys.executable, "-m", "uvicorn", "kpitree.api.main:app", "--host", "127.0.0.1"]
    cmd += ["--port", str(port), "--log-level", "warning"]
    return subprocess.Popen(cmd, env=env)


def _wait(client: httpx.Client, proc: subprocess.Popen[bytes]) -> None:
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("the API process exited during start")
        try:
            if client.get("/api/v1/health").status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise RuntimeError("the API did not start in 10 s")


def _calls(client: httpx.Client) -> list[Call]:
    span = client.get("/api/v1/meta/schema").json()["data_span"]
    last, end = span["last_month"], span["months_end"]
    y, m = int(last[:4]), int(last[5:7])
    prev = f"{y - (m == 1):04d}-{(m - 2) % 12 + 1:02d}-01"
    months = {"base_from": prev, "base_to": last, "period_from": last, "period_to": end}
    ten = f"{last[:8]}10"
    daily = {
        "base_from": prev[:8] + "03",
        "base_to": prev[:8] + "20",
        "period_from": last[:8] + "03",
        "period_to": ten,
    }
    dec = client.get("/api/v1/decomposition", params={**months, "metric_id": "profit"}).json()
    key = dec["steps"][0]["value"]["explain_key"]
    return [
        Call("health", "GET", "/api/v1/health"),
        Call("meta_schema", "GET", "/api/v1/meta/schema"),
        Call("overview", "GET", "/api/v1/overview", months),
        Call("decomposition", "GET", "/api/v1/decomposition", {**months, "metric_id": "profit"}),
        Call(
            "decomposition_daily_range",
            "GET",
            "/api/v1/decomposition",
            {**daily, "metric_id": "profit"},
        ),
        Call(
            "decomposition_compare",
            "GET",
            "/api/v1/decomposition/compare",
            {**months, "metric_id": "profit"},
        ),
        Call(
            "decomposition_bridge",
            "GET",
            "/api/v1/decomposition/bridge",
            {"period_from": span["first_month"], "period_to": end, "metric_id": "profit"},
        ),
        Call("whatif_simulate", "POST", "/api/v1/whatif/simulate", None, SCENARIOS),
        Call(
            "decomposition_concentration",
            "GET",
            "/api/v1/decomposition/concentration",
            {**months, "metric_id": "profit"},
        ),
        Call("whatif_surface", "POST", "/api/v1/whatif/surface", None, SURFACES),
        Call("whatif_goal_seek", "POST", "/api/v1/whatif/goal-seek", None, GOALS),
        Call("whatif_backtest", "GET", "/api/v1/whatif/backtest"),
        Call("scenarios_list", "GET", "/api/v1/whatif/scenarios"),
        Call("audit_pit", "GET", "/api/v1/audit/pit"),
        Call("release_diff", "GET", "/api/v1/audit/release-diff", {"metric_id": "profit"}),
        Call("quality_summary", "GET", "/api/v1/quality/summary"),
        Call("quality_quarantine", "GET", "/api/v1/quality/quarantine", {"limit": 50}),
        Call("lineage", "GET", "/api/v1/lineage"),
        Call(
            "lineage_blast_radius", "GET", "/api/v1/lineage/blast-radius", {"rules": ["R01", "R03"]}
        ),
        Call("lineage_explain", "GET", f"/api/v1/lineage/explain/{key}"),
        Call("benchmarks", "GET", "/api/v1/benchmarks"),
    ]


def _once(client: httpx.Client, call: Call, i: int) -> tuple[float, int]:
    start = time.perf_counter()
    if call.method == "POST":
        assert call.bodies
        r = client.post(call.path, json=call.bodies[i % len(call.bodies)])
    else:
        r = client.get(call.path, params=call.params)
    ms = (time.perf_counter() - start) * 1000
    if r.status_code != 200:
        raise RuntimeError(f"{call.name}: HTTP {r.status_code}: {r.text[:200]}")
    return ms, len(r.content)


def _stats(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return {"median": statistics.median(values), "p95": p95, "max": ordered[-1], "min": ordered[0]}


def measure(db: Path, n: int, releases: int = 0) -> dict[str, Any]:
    """Start the API on ``db`` (or a copy with ``releases`` archives) and time every endpoint."""
    port = _free_port()
    with tempfile.TemporaryDirectory() as tmp:
        served = _with_releases(db, Path(tmp), releases) if releases else db
        proc = _start(served, Path(tmp) / "state.sqlite", port)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60) as client:
                _wait(client, proc)
                health = client.get("/api/v1/health").json()
                rows = []
                for call in _calls_cold_first(client):
                    cold, size = _once(client, call, 0)
                    warm = [_once(client, call, i + 1)[0] for i in range(n)]
                    rows.append(
                        {
                            "name": call.name,
                            "method": call.method,
                            "path": call.path.split("/lineage/explain/")[0]
                            + ("/lineage/explain/{key}" if "explain" in call.path else ""),
                            "cold_ms": cold,
                            "warm_ms": _stats(warm),
                            "response_bytes": size,
                            "n": n,
                        }
                    )
        finally:
            proc.terminate()
            proc.wait(timeout=15)
    return {
        "run_id": health["data"].get("run_id"),
        "tier": health["data"].get("tier"),
        "data_label": health["data_label"],
        "archived_releases": releases,
        "endpoints": rows,
    }


def _calls_cold_first(client: httpx.Client) -> list[Call]:
    """Calls ordered so that the first What-If call is the one that fits the model."""
    calls = _calls(client)
    return sorted(calls, key=lambda c: c.name != "whatif_simulate")


def _markdown(res: dict[str, Any], env: dict[str, Any], n: int) -> str:
    lines = [
        f"# API latency: {res['run_id']} ({res['data_label']})",
        "",
        f"Tier {res['tier']}; {n} warm requests per endpoint after one cold request, sequential, one "
        f"keep-alive connection, real HTTP to uvicorn on localhost. Run at {env['run_at']} on "
        f"{env['platform']}, Python {env['python']}, {env['cpus']} CPUs. "
        f"Invented older releases next to the database: {res['archived_releases']}.",
        "",
        "| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | Target |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in res["endpoints"]:
        w = r["warm_ms"]
        target = TARGETS_MS.get(r["name"])
        verdict = (
            ""
            if target is None
            else f"< {target:.0f} ms: {'met' if w['p95'] < target else 'NOT met'} (p95)"
        )
        lines.append(
            f"| {r['name']} | {r['cold_ms']:.1f} | {w['median']:.1f} | {w['p95']:.1f} | "
            f"{w['max']:.1f} | {r['response_bytes']:,} | {verdict} |"
        )
    lines += [
        "",
        "Cold: first call after the process start (the What-If call also fits the elasticity model).",
        "",
    ]
    return "\n".join(lines)


def dated(stem: str, run_at: str) -> str:
    """File name of one run: ``<stem>_20261224T172014Z`` for an ISO time in UTC."""
    return f"{stem}_{datetime.fromisoformat(run_at).astimezone(UTC):%Y%m%dT%H%M%SZ}"


def main() -> int:
    """CLI entry point."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=Path("data/gold/analytic.duckdb"))
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--releases", type=int, default=0)
    args = ap.parse_args()
    res = measure(args.db, args.n, args.releases)
    env = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
    }
    OUT_DIR.mkdir(exist_ok=True)
    stem = f"api_latency_{res['run_id']}"
    if args.releases:
        stem += f"_releases{args.releases}"
    report = {
        "experiment": "API latency",
        "data": res["data_label"],
        **res,
        "environment": env,
        "run_at": env["run_at"],
        "n": args.n,
    }
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    md = _markdown(res, env, args.n)
    HISTORY_DIR.mkdir(exist_ok=True)
    for path in (OUT_DIR / stem, HISTORY_DIR / dated(stem, str(env["run_at"]))):
        path.with_name(f"{path.name}.json").write_text(text, encoding="utf-8", newline="\n")
        path.with_name(f"{path.name}.md").write_text(md, encoding="utf-8", newline="\n")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
